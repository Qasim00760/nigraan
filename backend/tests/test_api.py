import uuid
from datetime import datetime, timedelta, timezone

from conftest import ADMIN


def _run(status="ok", cost=0.001, latency_ms=1200, error="", name="answer_question"):
    start = datetime.now(timezone.utc) - timedelta(minutes=5)
    end = start + timedelta(milliseconds=latency_ms)
    run_id = str(uuid.uuid4())
    llm_id = str(uuid.uuid4())
    return {
        "id": run_id,
        "name": name,
        "status": status,
        "input": "What is the punishment for theft?",
        "output": "" if status == "error" else "Section 379 ...",
        "error": error,
        "started_at": start.isoformat(),
        "ended_at": end.isoformat(),
        "spans": [
            {
                "id": str(uuid.uuid4()),
                "name": "search_laws",
                "kind": "retrieval",
                "started_at": start.isoformat(),
                "ended_at": (start + timedelta(milliseconds=200)).isoformat(),
            },
            {
                "id": llm_id,
                "name": "generate_answer",
                "kind": "llm",
                "model": "gemini-3.5-flash-lite",
                "status": status,
                "started_at": (start + timedelta(milliseconds=200)).isoformat(),
                "ended_at": end.isoformat(),
                "tokens_in": 1500,
                "tokens_out": 300,
                "cost_usd": cost,
            },
        ],
    }


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_project_creation_needs_admin(client):
    r = client.post("/v1/projects", json={"slug": "x-agent", "name": "X"})
    assert r.status_code == 401
    r = client.post("/v1/projects", json={"slug": "x-agent", "name": "X"}, headers={"X-Admin-Token": "wrong"})
    assert r.status_code == 401


def test_api_key_is_shown_once_and_stored_hashed(client, project):
    from app.db import SessionLocal
    from app.models import Project

    key = project["headers"]["Authorization"].split()[1]
    with SessionLocal() as db:
        stored = db.query(Project).one()
        assert key not in stored.api_key_hash
        assert len(stored.api_key_hash) == 64
    assert "api_key" not in client.get("/v1/projects").json()[0]


def test_ingest_requires_valid_key(client, project):
    body = {"runs": [_run()]}
    assert client.post("/v1/runs", json=body).status_code == 401
    assert client.post("/v1/runs", json=body, headers={"Authorization": "Bearer ngr_bad"}).status_code == 401


def test_ingest_and_read_back(client, project):
    run = _run(latency_ms=1800)
    r = client.post("/v1/runs", json={"runs": [run]}, headers=project["headers"])
    assert r.json() == {"accepted": 1, "duplicates": 0}

    # resending the same run is ignored, so SDK retries are safe
    r = client.post("/v1/runs", json={"runs": [run]}, headers=project["headers"])
    assert r.json() == {"accepted": 0, "duplicates": 1}

    listed = client.get(f"/v1/projects/{project['slug']}/runs").json()
    assert len(listed) == 1 and listed[0]["latency_ms"] == 1800
    assert listed[0]["tokens_in"] == 1500 and listed[0]["cost_usd"] == 0.001

    detail = client.get(f"/v1/runs/{run['id']}").json()
    assert [s["kind"] for s in detail["spans"]] == ["retrieval", "llm"]
    assert detail["spans"][0]["latency_ms"] == 200


def test_stats_and_alerts(client, project):
    runs = [_run(latency_ms=1000 + i * 100) for i in range(8)]
    runs += [_run(status="error", error="TimeoutError: Gemini did not answer\ntraceback", latency_ms=30000) for _ in range(2)]
    client.post("/v1/runs", json={"runs": runs}, headers=project["headers"])

    s = client.get(f"/v1/projects/{project['slug']}/stats?days=7").json()
    assert s["runs"] == 10 and s["errors"] == 2
    assert s["error_rate"] == 0.2
    assert s["top_errors"][0] == {"error": "TimeoutError: Gemini did not answer", "count": 2}
    assert s["by_model"][0]["calls"] == 10
    assert s["by_tool"][0]["name"] == "search_laws"
    metrics = {a["metric"] for a in s["alerts"]}
    assert {"error_rate", "p95_latency_ms"} <= metrics
    assert len(s["series"]) == 7 and sum(d["runs"] for d in s["series"]) == 10


def test_filters(client, project):
    client.post("/v1/runs", json={"runs": [_run(), _run(status="error", error="boom")]}, headers=project["headers"])
    errs = client.get(f"/v1/projects/{project['slug']}/runs?status=error").json()
    assert len(errs) == 1 and errs[0]["error"] == "boom"


def _eval(case_results, branch="main", suite="law-helper"):
    return {
        "suite": suite,
        "branch": branch,
        "git_sha": "abc123",
        "trigger": "ci",
        "results": [
            {"case_id": cid, "passed": ok, "score": 1.0 if ok else 0.0, "latency_ms": 900, "cost_usd": 0.0004}
            for cid, ok in case_results.items()
        ],
    }


def test_eval_gate_flags_regressions(client, project):
    h = project["headers"]
    first = client.post("/v1/eval-runs", json=_eval({f"c{i}": True for i in range(10)}), headers=h).json()
    assert first["gate_passed"] and first["baseline_id"] is None and first["pass_rate"] == 1.0

    results = {f"c{i}": True for i in range(10)}
    results["c3"] = False
    second = client.post("/v1/eval-runs", json=_eval(results, branch="feature-x"), headers=h).json()
    assert second["baseline_id"] == first["id"]
    assert second["regressions"] == ["c3"]
    assert not second["gate_passed"]
    assert "c3" in second["gate_reasons"][0]

    detail = client.get(f"/v1/eval-runs/{second['id']}").json()
    assert len(detail["results"]) == 10


def test_eval_gate_pass_rate_and_fixed_cases(client, project):
    h = project["headers"]
    low = {f"c{i}": i < 5 for i in range(10)}
    r = client.post("/v1/eval-runs", json=_eval(low), headers=h).json()
    assert not r["gate_passed"] and "below" in r["gate_reasons"][0]

    better = {f"c{i}": True for i in range(10)}
    r2 = client.post("/v1/eval-runs", json=_eval(better), headers=h).json()
    assert r2["gate_passed"] and r2["fixed"] == [f"c{i}" for i in range(5, 10)]


def test_duplicate_case_ids_rejected(client, project):
    body = _eval({"a": True})
    body["results"].append(body["results"][0])
    assert client.post("/v1/eval-runs", json=body, headers=project["headers"]).status_code == 422


def test_approval_flow(client, project):
    h = project["headers"]
    a = client.post(
        "/v1/approvals",
        json={"action": "send_email", "risk": "high", "reason": "Outreach to a new lead", "payload": {"to": "x@y.com"}},
        headers=h,
    ).json()
    assert a["status"] == "pending"

    pending = client.get(f"/v1/projects/{project['slug']}/approvals?status=pending").json()
    assert [p["id"] for p in pending] == [a["id"]]

    # deciding needs the admin token, not the project key
    assert client.post(f"/v1/approvals/{a['id']}/decision", json={"decision": "approved"}, headers=h).status_code == 401
    d = client.post(f"/v1/approvals/{a['id']}/decision", json={"decision": "rejected", "note": "wrong lead"}, headers=ADMIN)
    assert d.json()["status"] == "rejected"

    s = client.get(f"/v1/approvals/{a['id']}/status", headers=h).json()
    assert s["status"] == "rejected" and s["note"] == "wrong lead"

    again = client.post(f"/v1/approvals/{a['id']}/decision", json={"decision": "approved"}, headers=ADMIN)
    assert again.status_code == 409


def test_approval_expires(client, project):
    from app.db import SessionLocal
    from app.models import Approval

    h = project["headers"]
    a = client.post("/v1/approvals", json={"action": "delete_rows", "timeout_seconds": 10}, headers=h).json()
    with SessionLocal() as db:
        row = db.get(Approval, a["id"])
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert client.get(f"/v1/approvals/{a['id']}/status", headers=h).json()["status"] == "expired"
    assert client.post(f"/v1/approvals/{a['id']}/decision", json={"decision": "approved"}, headers=ADMIN).status_code == 409


def test_other_project_cannot_read_approval_status(client, project):
    other = client.post("/v1/projects", json={"slug": "other-agent", "name": "Other"}, headers=ADMIN).json()
    a = client.post("/v1/approvals", json={"action": "pay"}, headers=project["headers"]).json()
    r = client.get(f"/v1/approvals/{a['id']}/status", headers={"Authorization": f"Bearer {other['api_key']}"})
    assert r.status_code == 404


def test_private_mode_hides_reads(client, project, monkeypatch):
    monkeypatch.setenv("PUBLIC_READ", "false")
    assert client.get("/v1/projects").status_code == 401
    assert client.get("/v1/projects", headers=ADMIN).status_code == 200


def test_budget_update(client, project):
    r = client.patch(f"/v1/projects/{project['slug']}/budgets", json={"max_error_rate": 0.5}, headers=ADMIN)
    assert r.json()["max_error_rate"] == 0.5


def test_timestamps_carry_utc_offset(client, project):
    client.post("/v1/runs", json={"runs": [_run()]}, headers=project["headers"])
    r = client.get(f"/v1/projects/{project['slug']}/runs").json()[0]
    assert r["started_at"].endswith("Z") or r["started_at"].endswith("+00:00")
    a = client.post("/v1/approvals", json={"action": "x"}, headers=project["headers"]).json()
    assert a["expires_at"].endswith("Z") or a["expires_at"].endswith("+00:00")


def test_seed_project_from_env(client, monkeypatch):
    from app.main import seed_project_from_env

    key = "ngr_" + "x" * 30
    monkeypatch.setenv("SEED_PROJECT_SLUG", "law-helper")
    monkeypatch.setenv("SEED_PROJECT_NAME", "Pakistan Law Helper")
    monkeypatch.setenv("SEED_PROJECT_KEY", key)
    seed_project_from_env()
    seed_project_from_env()  # running twice is harmless
    projects = client.get("/v1/projects").json()
    assert [p["slug"] for p in projects] == ["law-helper"]
    r = client.post("/v1/approvals", json={"action": "x"}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 201

    monkeypatch.setenv("SEED_PROJECT_KEY", "too-short")
    import pytest
    with pytest.raises(RuntimeError):
        seed_project_from_env()
