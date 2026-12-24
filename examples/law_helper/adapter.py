"""Runs Pakistan Law Helper (github.com/Qasim00760/pakistan-law-helper) under Nigraan tracing.

The app's own code is not changed. Its search and its two model providers are wrapped so each question
becomes one run with these steps:

    safety_check -> search_laws (retrieval) -> gemini / groq call (llm, with real token counts)
    -> citation_check

Point LAW_HELPER_DIR at a checkout of the app. Model keys come from GEMINI_API_KEY / GROQ_API_KEY.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from nigraan.evals import Unavailable, client

APP_DIR = Path(os.getenv("LAW_HELPER_DIR", "law-helper")).resolve()
if not (APP_DIR / "utils" / "answer.py").exists():
    raise RuntimeError(f"LAW_HELPER_DIR does not point to a Pakistan Law Helper checkout: {APP_DIR}")
sys.path.insert(0, str(APP_DIR))

from utils import answer as answer_mod  # noqa: E402
from utils import llm  # noqa: E402
from utils.search import LawSearch  # noqa: E402

_search: LawSearch | None = None


def _instrument() -> None:
    ng = client()
    original_search = LawSearch.search

    def traced_search(self, question, province="Punjab", k=5):
        with ng.span("search_laws", kind="retrieval", input=question, province=province, k=k) as span:
            hits = original_search(self, question, province=province, k=k)
            span.output = [h.section["id"] for h in hits]
            return hits

    LawSearch.search = traced_search

    def traced_gemini(system: str, prompt: str):
        key = llm.secret("GEMINI_API_KEY")
        if not key:
            raise llm.ModelError("no GEMINI_API_KEY")
        from google import genai
        from google.genai import types

        gclient = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=25_000))
        last = None
        for model in llm._gemini_candidates(gclient):
            with ng.llm("gemini", model=model, input=prompt) as call:
                try:
                    res = gclient.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system,
                            temperature=llm.TEMPERATURE,
                            response_mime_type="application/json",
                            response_json_schema=llm.ANSWER_SCHEMA,
                        ),
                    )
                except Exception as err:
                    call.fail(err)
                    last = err
                    if "timed out" in str(err).lower() or "timeout" in type(err).__name__.lower():
                        break
                    continue
                usage = res.usage_metadata
                call.record(
                    output=res.text,
                    tokens_in=getattr(usage, "prompt_token_count", 0) or 0,
                    tokens_out=(getattr(usage, "candidates_token_count", 0) or 0)
                    + (getattr(usage, "thoughts_token_count", 0) or 0),
                )
                return json.loads(res.text), f"gemini/{model}"
        raise llm.ModelError(f"Gemini failed: {str(last)[:200]}")

    def traced_groq(system: str, prompt: str):
        import requests

        key = llm.secret("GROQ_API_KEY")
        if not key:
            raise llm.ModelError("no GROQ_API_KEY")
        model = llm.secret("GROQ_MODEL") or llm.GROQ_MODEL_DEFAULT
        body = {
            "model": model,
            "temperature": llm.TEMPERATURE,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "answer", "strict": True, "schema": llm.ANSWER_SCHEMA}},
        }
        if "gpt-oss" in model:
            body["reasoning_effort"] = "low"
        with ng.llm("groq", model=model, input=prompt) as call:
            r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                              headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
            if not r.ok:
                call.fail(f"Groq {r.status_code}: {r.text[:200]}")
                raise llm.ModelError(f"Groq {r.status_code}: {r.text[:200]}")
            data = r.json()
            usage = data.get("usage", {})
            content = data["choices"][0]["message"]["content"]
            call.record(output=content, tokens_in=usage.get("prompt_tokens", 0),
                        tokens_out=usage.get("completion_tokens", 0))
            return json.loads(content), f"groq/{model}"

    llm.ask_gemini = traced_gemini
    llm.ask_groq = traced_groq

    original_verify = answer_mod.verify

    def traced_verify(text, citations, hits):
        with ng.span("citation_check", kind="tool", input=citations) as span:
            problems = original_verify(text, citations, hits)
            span.output = problems or "every citation was in the sections sent"
            span.set(problems=len(problems))
            return problems

    answer_mod.verify = traced_verify


def _cited_ids(result) -> list[str]:
    """Same matching as the app's tests/run_eval.py: citations mapped back to the section ids sent."""
    ids = set()
    for c in result.citations or []:
        for h in result.hits:
            s = h.section
            if (str(c.get("section", "")).replace(" ", "").upper() == s["section"].upper()
                    and str(c.get("year")) == str(s["year"])):
                ids.add(s["id"])
    return sorted(ids)


def setup() -> None:
    """Wrap the app's functions and load the search index once, before any case is timed."""
    global _search
    if _search is None:
        _instrument()
        _search = LawSearch()


def answer(question: str, case: dict | None = None) -> dict:
    ng = client()
    setup()

    with ng.span("safety_check", kind="tool", input=question) as span:
        unsafe = answer_mod.is_unlawful_request(question)
        span.output = "refused before search" if unsafe else "allowed"

    llm._down_until.clear()  # try Gemini for every case, so one timeout does not move the next cases to Groq
    result = answer_mod.answer_question(question, _search, province="Punjab")
    run = ng.current_run()
    if run is not None:
        run.set(status=result.status, model=result.model, language=result.language)
        if result.status == "error":
            run.fail(result.answer)
    if result.status == "error":  # the app's status for "no model could be reached"
        raise Unavailable(result.answer)
    return {
        "status": result.status,
        "answer": result.answer,
        "citations": result.citations,
        "cited_ids": _cited_ids(result),
        "model": result.model,
        "language": result.language,
        "problems": result.problems,
    }
