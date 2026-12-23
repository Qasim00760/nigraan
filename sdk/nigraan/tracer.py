"""Tracing: record each agent run with its LLM, tool and retrieval steps, then send it to Nigraan.

    from nigraan import Nigraan
    ng = Nigraan()                      # reads NIGRAAN_API_KEY and NIGRAAN_URL

    with ng.run("answer_question", input=question) as run:
        with ng.span("search_laws", kind="retrieval") as s:
            hits = search(question)
            s.output = f"{len(hits)} sections"
        with ng.llm("generate_answer", model="gemini-2.5-flash") as call:
            reply = model.generate(...)
            call.record(output=reply.text, tokens_in=..., tokens_out=...)
        run.output = reply.text

Sending happens on a background thread and never raises inside the agent: if Nigraan is down,
the agent keeps working and the run is dropped after a few retries.
"""

from __future__ import annotations

import atexit
import contextvars
import functools
import json
import logging
import os
import queue
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from .pricing import cost_usd
from .redact import redact

log = logging.getLogger("nigraan")

_current_run: contextvars.ContextVar["RunHandle | None"] = contextvars.ContextVar("nigraan_run", default=None)
_current_span: contextvars.ContextVar["SpanHandle | None"] = contextvars.ContextVar("nigraan_span", default=None)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return str(value)


class SpanHandle:
    def __init__(self, tracer: "Nigraan", name: str, kind: str, model: str = "", input: Any = None):
        self.tracer = tracer
        self.id = str(uuid.uuid4())
        self.name = name
        self.kind = kind
        self.model = model
        self.input = _text(input)
        self.output = ""
        self.error = ""
        self.status = "ok"
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost_usd = 0.0
        self.attributes: dict[str, Any] = {}
        self.parent_id: str | None = None
        self.started_at = _now()
        self.ended_at: datetime | None = None

    def record(self, output: Any = None, tokens_in: int | None = None, tokens_out: int | None = None,
               model: str | None = None, cost: float | None = None, **attributes: Any) -> None:
        """Record an LLM call's result. Cost is worked out from the price table unless given."""
        if output is not None:
            self.output = _text(output)
        if model:
            self.model = model
        if tokens_in is not None:
            self.tokens_in = int(tokens_in)
        if tokens_out is not None:
            self.tokens_out = int(tokens_out)
        if cost is not None:
            self.cost_usd = float(cost)
        elif self.model and (self.tokens_in or self.tokens_out):
            priced = cost_usd(self.model, self.tokens_in, self.tokens_out)
            if priced is None:
                self.attributes["price_unknown"] = True
                self.cost_usd = 0.0
            else:
                self.cost_usd = priced
        self.attributes.update(attributes)

    def set(self, **attributes: Any) -> None:
        self.attributes.update(attributes)

    def fail(self, error: BaseException | str) -> None:
        self.status = "error"
        self.error = error if isinstance(error, str) else "".join(
            traceback.format_exception_only(type(error), error)
        ).strip()

    def to_dict(self, clean: Callable[[str], str]) -> dict:
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "name": self.name[:200],
            "kind": self.kind,
            "status": self.status,
            "model": self.model,
            "input": clean(_text(self.input)),
            "output": clean(_text(self.output)),
            "error": clean(_text(self.error)),
            "started_at": self.started_at.isoformat(),
            "ended_at": (self.ended_at or _now()).isoformat(),
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": self.cost_usd,
            "attributes": self.attributes,
        }


class RunHandle:
    def __init__(self, tracer: "Nigraan", name: str, input: Any, tags: list[str] | None,
                 environment: str, attributes: dict | None):
        self.tracer = tracer
        self.id = str(uuid.uuid4())
        self.name = name
        self.input = _text(input)
        self.output = ""
        self.error = ""
        self.status = "ok"
        self.tags = list(tags or [])
        self.environment = environment
        self.attributes = dict(attributes or {})
        self.spans: list[SpanHandle] = []
        self.started_at = _now()
        self.ended_at: datetime | None = None
        self._lock = threading.Lock()

    def add_span(self, span: SpanHandle) -> None:
        with self._lock:
            self.spans.append(span)

    def set(self, **attributes: Any) -> None:
        self.attributes.update(attributes)

    def fail(self, error: BaseException | str) -> None:
        self.status = "error"
        self.error = error if isinstance(error, str) else "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        ).strip()

    @property
    def cost_usd(self) -> float:
        return round(sum(s.cost_usd for s in self.spans), 8)

    @property
    def tokens(self) -> tuple[int, int]:
        return sum(s.tokens_in for s in self.spans), sum(s.tokens_out for s in self.spans)

    def to_dict(self, clean: Callable[[str], str]) -> dict:
        return {
            "id": self.id,
            "name": self.name[:200],
            "status": self.status,
            "input": clean(_text(self.input)),
            "output": clean(_text(self.output)),
            "error": clean(_text(self.error)),
            "started_at": self.started_at.isoformat(),
            "ended_at": (self.ended_at or _now()).isoformat(),
            "environment": self.environment,
            "tags": self.tags,
            "attributes": self.attributes,
            "spans": [s.to_dict(clean) for s in self.spans[:500]],
        }


class _Scope:
    """Context manager shared by run() and span(); also works as a decorator target."""

    def __init__(self, enter: Callable[[], Any], exit_: Callable[[Any, BaseException | None], None]):
        self._enter = enter
        self._exit = exit_
        self._handle = None

    def __enter__(self):
        self._handle = self._enter()
        return self._handle

    def __exit__(self, exc_type, exc, tb):
        self._exit(self._handle, exc)
        return False


class Nigraan:
    def __init__(self, api_key: str | None = None, base_url: str | None = None, *,
                 environment: str | None = None, redact_pii: bool = True, enabled: bool | None = None,
                 timeout: float = 10.0):
        self.api_key = api_key or os.getenv("NIGRAAN_API_KEY", "")
        self.base_url = (base_url or os.getenv("NIGRAAN_URL", "http://localhost:8000")).rstrip("/")
        self.environment = environment or os.getenv("NIGRAAN_ENV", "production")
        self.redact_pii = redact_pii
        self.enabled = bool(self.api_key) if enabled is None else enabled
        self.timeout = timeout
        self._queue: "queue.Queue[dict]" = queue.Queue(maxsize=1000)
        self._worker: threading.Thread | None = None
        self.sent = 0
        self.dropped = 0
        if not self.enabled:
            log.info("Nigraan is off (no NIGRAAN_API_KEY); runs are traced locally but not sent.")

    # ------------------------------------------------------------------ http

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _clean(self, text: str) -> str:
        return redact(text) if self.redact_pii else text

    def request(self, method: str, path: str, **kwargs) -> httpx.Response:
        with httpx.Client(timeout=self.timeout) as client:
            return client.request(method, self.base_url + path, headers=self._headers(), **kwargs)

    def _send_loop(self) -> None:
        while True:
            payload = self._queue.get()
            try:
                for attempt in range(3):
                    try:
                        r = self.request("POST", "/v1/runs", json={"runs": [payload]})
                        if r.status_code < 500:
                            if r.status_code >= 400:
                                log.warning("Nigraan rejected a run: %s %s", r.status_code, r.text[:200])
                                self.dropped += 1
                            else:
                                self.sent += 1
                            break
                    except httpx.HTTPError as err:
                        log.debug("Nigraan send failed (%s), retrying", err)
                    time.sleep(0.5 * 2 ** attempt)
                else:
                    self.dropped += 1
            finally:
                self._queue.task_done()

    def _enqueue(self, payload: dict) -> None:
        if not self.enabled:
            return
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._send_loop, name="nigraan-sender", daemon=True)
            self._worker.start()
            atexit.register(self.flush)
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            self.dropped += 1

    def flush(self, timeout: float = 15.0) -> None:
        """Wait until queued runs are sent (call before a short script exits)."""
        deadline = time.time() + timeout
        while self._queue.unfinished_tasks and time.time() < deadline:
            time.sleep(0.05)

    # ------------------------------------------------------------------ runs and spans

    def run(self, name: str, input: Any = None, tags: list[str] | None = None,
            environment: str | None = None, **attributes: Any) -> _Scope:
        def enter():
            handle = RunHandle(self, name, input, tags, environment or self.environment, attributes)
            handle._token = _current_run.set(handle)
            return handle

        def exit_(handle: RunHandle, exc: BaseException | None):
            if exc is not None:
                handle.fail(exc)
            handle.ended_at = _now()
            _current_run.reset(handle._token)
            self._enqueue(handle.to_dict(self._clean))

        return _Scope(enter, exit_)

    def span(self, name: str, kind: str = "other", input: Any = None, model: str = "", **attributes: Any) -> _Scope:
        def enter():
            handle = SpanHandle(self, name, kind, model=model, input=input)
            handle.attributes.update(attributes)
            parent = _current_span.get()
            handle.parent_id = parent.id if parent else None
            run = _current_run.get()
            if run is not None:
                run.add_span(handle)
            handle._token = _current_span.set(handle)
            return handle

        def exit_(handle: SpanHandle, exc: BaseException | None):
            if exc is not None:
                handle.fail(exc)
            handle.ended_at = _now()
            _current_span.reset(handle._token)

        return _Scope(enter, exit_)

    def llm(self, name: str, model: str = "", input: Any = None, **attributes: Any) -> _Scope:
        return self.span(name, kind="llm", model=model, input=input, **attributes)

    def tool(self, name: str, input: Any = None, **attributes: Any) -> _Scope:
        return self.span(name, kind="tool", input=input, **attributes)

    def trace(self, name: str | None = None, kind: str = "tool") -> Callable:
        """Decorator: trace a function as a span (or as a run when called outside one)."""

        def wrap(fn: Callable) -> Callable:
            label = name or fn.__name__

            @functools.wraps(fn)
            def inner(*args, **kwargs):
                shown = {"args": [_text(a)[:500] for a in args], "kwargs": {k: _text(v)[:500] for k, v in kwargs.items()}}
                if _current_run.get() is None:
                    with self.run(label, input=shown) as run:
                        result = fn(*args, **kwargs)
                        run.output = _text(result)
                        return result
                with self.span(label, kind=kind, input=shown) as span:
                    result = fn(*args, **kwargs)
                    span.output = _text(result)
                    return result

            return inner

        return wrap

    @staticmethod
    def current_run() -> RunHandle | None:
        return _current_run.get()

    @staticmethod
    def current_span() -> SpanHandle | None:
        return _current_span.get()
