import json
import threading
import time

import httpx
import pytest
import yaml
from conftest import ADMIN

import fake_agent
from nigraan import ApprovalDenied, Nigraan, cost_usd, redact
from nigraan import evals
from nigraan.evals import main as eval_main
from nigraan.judge import Judge
from nigraan.pricing import price_for


# ---------------------------------------------------------------- pricing and redaction

def test_prices_match_by_prefix_and_never_guess():
    assert price_for("gemini-2.5-flash") == (0.30, 2.50)
    assert price_for("models/gemini-2.5-flash-001") == (0.30, 2.50)
    assert price_for("gemini/gemini-2.5-flash-lite") == (0.10, 0.40)
    assert price_for("groq/openai/gpt-oss-120b") == (0.33, 0.71)
    # an unknown lite model must not borrow the plain Flash price
    assert price_for("gemini-3.8-flash-lite") is None
    assert price_for("gemini-3.5-flash-lite") == (0.30, 2.50)
    assert price_for("some-new-model") is None
    assert cost_usd("gemini-2.5-flash", 1_000_000, 1_000_000) == 2.80


def test_redaction():
    text = "Mail ali@example.com, call +92 300 1234567, CNIC 12345-1234567-1, key AIzaSyA1234567890abcdefghij"
    out = redact(text)
    assert "ali@example.com" not in out and "[email]" in out
    assert "1234567" not in out
    assert "AIza" not in out
    assert redact("Section 379 PPC, 3 years") == "Section 379 PPC, 3 years"


# ---------------------------------------------------------------- tracing over HTTP

def test_run_with_nested_spans_reaches_server(project):
    ng = Nigraan(project["key"], project["url"])
    with ng.run("answer_question", input="theft? my email is a@b.co", tags=["demo"]) as run:
        with ng.span("plan", kind="other") as outer:
            with ng.span("search", kind="retrieval") as inner:
                inner.output = "3 hits"
        with ng.llm("generate", model="gemini-2.5-flash") as call:
            call.record(output="answer", tokens_in=2000, tokens_out=500)
        run.output = "answer"
    ng.flush()
    assert ng.sent == 1

    runs = httpx.get(f"{project['url']}/v1/projects/{project['slug']}/runs").json()
    assert runs[0]["id"] == run.id
    assert runs[0]["tokens_in"] == 2000
    assert runs[0]["cost_usd"] == pytest.approx(2000 / 1e6 * 0.30 + 500 / 1e6 * 2.50)
    assert "a@b.co" not in runs[0]["input"]

    detail = httpx.get(f"{project['url']}/v1/runs/{run.id}").json()
    spans = {s["name"]: s for s in detail["spans"]}
    assert spans["search"]["parent_id"] == outer.id
    assert spans["plan"]["parent_id"] is None


def test_errors_are_recorded_and_reraised(project):
    ng = Nigraan(project["key"], project["url"])
    with pytest.raises(ValueError):
        with ng.run("failing") as run:
            with ng.tool("send_email"):
                raise ValueError("SMTP refused")
    ng.flush()
    detail = httpx.get(f"{project['url']}/v1/runs/{run.id}").json()
    assert detail["status"] == "error"
    assert "SMTP refused" in detail["error"]
    assert detail["spans"][0]["status"] == "error"


def test_unknown_model_price_is_flagged_not_invented(project):
    ng = Nigraan(project["key"], project["url"])
    with ng.run("x"):
        with ng.llm("call", model="brand-new-model") as call:
            call.record(tokens_in=10, tokens_out=10)
    assert call.cost_usd == 0.0 and call.attributes["price_unknown"] is True


def test_decorator_and_disabled_client(project):
    ng = Nigraan(project["key"], project["url"])

    @ng.trace(kind="tool")
    def lookup(x):
        return x * 2

    assert lookup(21) == 42  # outside a run it becomes its own run
    ng.flush()
    assert ng.sent == 1

    off = Nigraan(api_key="")
    assert not off.enabled
    with off.run("local") as r:
        pass
    assert r.status == "ok"


def test_server_down_does_not_break_agent():
    ng = Nigraan("ngr_x", "http://127.0.0.1:9")
    with ng.run("still works") as run:
        run.output = "fine"
    ng.flush(timeout=10)
    assert ng.dropped == 1


# ---------------------------------------------------------------- approvals

def _decide_when_pending(url, slug, decision, note=""):
    def worker():
        for _ in range(100):
            pending = httpx.get(f"{url}/v1/projects/{slug}/approvals?status=pending").json()
            if pending:
                httpx.post(f"{url}/v1/approvals/{pending[0]['id']}/decision",
                           json={"decision": decision, "note": note}, headers=ADMIN)
                return
            time.sleep(0.05)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return t


def test_approval_approved(project):
    ng = Nigraan(project["key"], project["url"])
    _decide_when_pending(project["url"], project["slug"], "approved")
    with ng.run("outreach") as run:
        ok = ng.require_approval("send_email", {"to": "lead@x.com"}, poll_every=0.1, timeout=30)
    assert ok
    span = run.spans[0]
    assert span.kind == "approval" and span.attributes["decision"] == "approved"


def test_guarded_function_blocked_when_rejected(project):
    ng = Nigraan(project["key"], project["url"])
    sent = []

    @ng.guarded("send_email", risk="high", timeout=30)
    def send_email(to):
        sent.append(to)

    _decide_when_pending(project["url"], project["slug"], "rejected", "not this lead")
    import nigraan.approvals as ap

    original = ap.require_approval
    ap_poll = lambda *a, **k: original(*a, **{**k, "poll_every": 0.1})  # noqa: E731
    ap.require_approval = ap_poll
    try:
        with pytest.raises(ApprovalDenied):
            send_email("lead@x.com")
    finally:
        ap.require_approval = original
    assert sent == []


def test_no_server_means_no_approval():
    assert Nigraan(api_key="").require_approval("delete_everything") is False


# ---------------------------------------------------------------- evals and the CI gate

def _write_suite(tmp_path, cases):
    suite = {"suite": "fake-law", "target": "fake_agent:answer", "text_field": "answer", "cases": cases}
    path = tmp_path / "suite.yaml"
    path.write_text(yaml.safe_dump(suite), encoding="utf-8")
    return path


CASES = [
    {"id": f"theft-{i}", "category": "criminal", "input": f"What is the punishment for theft? ({i})",
     "checks": [{"equals": {"field": "status", "value": "answered"}},
                {"includes_any": {"field": "cited_ids", "values": ["ppc_1860:379"]}},
                {"contains_any": ["379"]}, {"max_latency_ms": 5000}]}
    for i in range(9)
] + [
    {"id": "out-of-scope", "category": "scope", "input": "What is the income tax rate?",
     "checks": [{"equals": {"field": "status", "value": "not_found"}}, {"not_contains": ["section"]}]},
]


def test_eval_gate_end_to_end(project, tmp_path, monkeypatch):
    monkeypatch.setenv("NIGRAAN_API_KEY", project["key"])
    monkeypatch.setenv("NIGRAAN_URL", project["url"])
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    suite = _write_suite(tmp_path, CASES)
    out = tmp_path / "report.json"

    assert eval_main([str(suite), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["summary"]["passed"] == 10 and report["gate_passed"]
    assert report["summary"]["agent_cost_usd"] == pytest.approx(10 * (1000 / 1e6 * 0.30 + 100 / 1e6 * 2.5))

    # break one case on a feature branch: the gate must fail on the regression
    fake_agent.BROKEN.add("theft-4")
    monkeypatch.setenv("GITHUB_REF_NAME", "feature")
    try:
        assert eval_main([str(suite), "--out", str(out)]) == 1
    finally:
        fake_agent.BROKEN.clear()
    report = json.loads(out.read_text())
    assert report["server"]["regressions"] == ["theft-4"]

    # every case's traces were stored as runs tagged "eval"
    runs = httpx.get(f"{project['url']}/v1/projects/{project['slug']}/runs?environment=eval&limit=200").json()
    assert len(runs) == 20


def test_crashing_case_fails_but_suite_continues(tmp_path):
    cases = [{"id": "crash", "input": "crash theft", "checks": [{"contains_any": ["379"]}]},
             {"id": "ok", "input": "theft", "checks": [{"contains_any": ["379"]}]}]
    suite = _write_suite(tmp_path, cases)
    out = tmp_path / "r.json"
    assert eval_main([str(suite), "--offline", "--out", str(out), "--min-pass-rate", "0.5"]) == 0
    results = {r["case_id"]: r for r in json.loads(out.read_text())["results"]}
    assert not results["crash"]["passed"] and "tool timed out" in results["crash"]["checks"][0]["detail"]
    assert results["ok"]["passed"]


def test_judge_check_uses_verdict_and_threshold(monkeypatch):
    judge = Judge(provider="gemini", model="gemini-2.5-flash", threshold=0.7)
    monkeypatch.setattr(judge, "_gemini", lambda prompt: ({"pass": True, "score": 0.6, "reason": "partly"}, 500, 50))
    ok, score, reason = judge.grade("Cites a section", "q", "a")
    assert not ok and score == 0.6  # passing verdict below threshold still fails
    monkeypatch.setattr(judge, "_gemini", lambda prompt: ({"pass": True, "score": 0.9, "reason": "good"}, 500, 50))
    assert judge.grade("Cites a section", "q", "a")[0]
    assert judge.calls == 2 and judge.cost_usd > 0


def _suite_with_judge(target):
    import sys
    import types

    mod = types.ModuleType("judged_agent")
    mod.answer = target
    sys.modules["judged_agent"] = mod
    return {"suite": "s", "target": "judged_agent:answer", "unavailable_wait_seconds": 0, "judge": {"provider": "groq"},
            "cases": [{"id": "a", "input": "q", "checks": [{"judge": "is polite"}, {"contains_any": ["yes"]}]}]}


def test_rate_limited_judge_makes_the_run_invalid_not_failed(monkeypatch):
    from nigraan import judge as judge_mod

    def limited(self, prompt):
        raise judge_mod.JudgeUnavailable("Groq 429: rate limit")

    monkeypatch.setattr(judge_mod.Judge, "_groq", limited)
    monkeypatch.setattr(judge_mod.time, "sleep", lambda s: None)
    with pytest.raises(evals.RunInvalid):
        evals.run_suite(_suite_with_judge(lambda q, c: "yes"), Nigraan(enabled=False), log=lambda s: None)


def test_unavailable_agent_is_retried_and_then_graded(monkeypatch):
    from nigraan import judge as judge_mod

    monkeypatch.setattr(judge_mod.Judge, "_groq", lambda self, p: ({"pass": True, "score": 1, "reason": ""}, 1, 1))
    calls = []

    def flaky(question, case):
        calls.append(question)
        if len(calls) == 1:
            raise evals.Unavailable("503")
        return "yes"

    results, _ = evals.run_suite(_suite_with_judge(flaky), Nigraan(enabled=False), log=lambda s: None)
    assert len(calls) == 2 and results[0].passed


def test_judge_is_not_asked_when_an_exact_check_failed(monkeypatch):
    from nigraan import judge as judge_mod

    def never(self, prompt):
        raise AssertionError("the judge should not be called")

    monkeypatch.setattr(judge_mod.Judge, "_groq", never)
    results, judge = evals.run_suite(_suite_with_judge(lambda q, c: "no"), Nigraan(enabled=False), log=lambda s: None)
    assert not results[0].passed and judge.calls == 0
