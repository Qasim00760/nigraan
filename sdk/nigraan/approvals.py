"""Human approval before risky actions.

    from nigraan import ApprovalDenied

    @ng.guarded("send_email", risk="high", reason="Email goes to a new lead")
    def send_email(to, subject, body): ...

    # or inline
    if ng.require_approval("delete_rows", payload={"table": "leads", "count": 40}):
        delete_rows()

The agent waits (polling) until someone approves or rejects the request on the dashboard. No answer
before the timeout counts as a rejection, so an unattended agent never takes the risky step by default.
"""

from __future__ import annotations

import functools
import time
from typing import Any, Callable

import httpx

from .tracer import Nigraan, _text


class ApprovalDenied(Exception):
    def __init__(self, action: str, status: str, note: str = ""):
        self.action, self.status, self.note = action, status, note
        super().__init__(f"Action '{action}' was not approved ({status}){': ' + note if note else ''}")


def require_approval(ng: Nigraan, action: str, payload: dict | None = None, *, risk: str = "high",
                     reason: str = "", timeout: int = 900, poll_every: float = 2.0,
                     on_pending: Callable[[dict], None] | None = None) -> bool:
    """Ask for approval and wait. Returns True only when a person approved it."""
    if not ng.enabled:
        # Without a server nobody can approve, so the safe answer is no.
        return False
    run = ng.current_run()
    with ng.span(f"approval: {action}", kind="approval", input=payload or {}) as span:
        span.set(risk=risk, reason=reason)
        try:
            r = ng.request("POST", "/v1/approvals", json={
                "action": action, "risk": risk, "reason": reason, "payload": payload or {},
                "run_id": run.id if run else None, "timeout_seconds": timeout,
            })
            r.raise_for_status()
        except httpx.HTTPError as err:
            span.fail(f"could not ask for approval: {err}")
            return False
        request = r.json()
        span.set(approval_id=request["id"])
        if on_pending:
            on_pending(request)
        deadline = time.time() + timeout + 5
        status = "pending"
        note = ""
        while time.time() < deadline:
            time.sleep(poll_every)
            try:
                s = ng.request("GET", f"/v1/approvals/{request['id']}/status")
                if s.status_code == 200:
                    data = s.json()
                    status, note = data["status"], data.get("note", "")
                    if status != "pending":
                        break
            except httpx.HTTPError:
                continue  # keep waiting; a network blip is not a decision
        else:
            status = "expired"
        span.output = _text({"status": status, "note": note})
        span.set(decision=status)
        if status != "approved":
            span.status = "error" if status == "expired" else "ok"
        return status == "approved"


def guarded(ng: Nigraan, action: str, *, risk: str = "high", reason: str = "", timeout: int = 900,
            payload_from: Callable[..., dict] | None = None) -> Callable:
    """Decorator: the wrapped function runs only after approval, otherwise ApprovalDenied is raised."""

    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            payload: dict[str, Any] = payload_from(*args, **kwargs) if payload_from else {
                "args": [_text(a)[:500] for a in args], **{k: _text(v)[:500] for k, v in kwargs.items()}
            }
            if not require_approval(ng, action, payload, risk=risk, reason=reason, timeout=timeout):
                raise ApprovalDenied(action, "rejected or expired")
            return fn(*args, **kwargs)

        return inner

    return wrap


def _attach() -> None:
    Nigraan.require_approval = lambda self, action, payload=None, **kw: require_approval(self, action, payload, **kw)
    Nigraan.guarded = lambda self, action, **kw: guarded(self, action, **kw)


_attach()
