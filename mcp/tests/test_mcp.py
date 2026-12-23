"""Run the MCP tools against the real API (in-process) and through the MCP protocol."""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = Path(__file__).parent / "mcp_test.db"
if DB.exists():
    DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"
os.environ["ADMIN_TOKEN"] = "mcp-admin"
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "mcp")]

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
import nigraan_mcp as m  # noqa: E402


@pytest.fixture(scope="module")
def api():
    with TestClient(app) as tc:
        key = tc.post("/v1/projects", json={"slug": "law-helper", "name": "Law Helper"},
                      headers={"X-Admin-Token": "mcp-admin"}).json()["api_key"]
        h = {"Authorization": f"Bearer {key}"}
        now = datetime.now(timezone.utc)
        runs = []
        for i in range(4):
            rid = str(uuid.uuid4())
            runs.append({"id": rid, "name": "answer", "status": "error" if i == 0 else "ok",
                         "error": "TimeoutError: model busy" if i == 0 else "",
                         "started_at": (now - timedelta(minutes=i)).isoformat(),
                         "ended_at": (now - timedelta(minutes=i) + timedelta(seconds=2)).isoformat(),
                         "spans": [{"id": str(uuid.uuid4()), "name": "gen", "kind": "llm", "model": "gemini-2.5-flash",
                                    "started_at": now.isoformat(), "ended_at": now.isoformat(),
                                    "tokens_in": 100, "tokens_out": 20, "cost_usd": 0.0001}]})
        tc.post("/v1/runs", json={"runs": runs}, headers=h)
        tc.post("/v1/eval-runs", json={"suite": "law", "branch": "main", "results": [
            {"case_id": "a", "passed": True, "score": 1}, {"case_id": "b", "passed": False, "score": 0,
             "checks": [{"name": "cites section", "passed": False, "detail": "no citation"}]}]}, headers=h)
        tc.post("/v1/approvals", json={"action": "send_email", "reason": "new lead"}, headers=h)
        yield m.Api("http://testserver", "mcp-admin", transport=_Asgi(tc)), runs[0]["id"]


class _Asgi(httpx.BaseTransport):
    """Route the MCP module's httpx calls into the FastAPI TestClient."""
    def __init__(self, tc):
        self.tc = tc

    def handle_request(self, request):
        r = self.tc.request(request.method, str(request.url), headers=dict(request.headers))
        return httpx.Response(r.status_code, headers=r.headers, content=r.content)


def test_tools_text(api):
    a, failed_id = api
    assert "law-helper" in m.list_projects(a)
    health = m.project_health(a, "law-helper")
    assert "runs: 4, errors: 1 (25.0%)" in health and "Alerts:" in health
    assert "TimeoutError" in m.recent_failures(a, "law-helper")
    assert "[llm] gen" in m.get_run(a, failed_id)
    ev = m.eval_report(a, "law-helper")
    assert "1/2 passed" in ev and "b: cites section: no citation" in ev
    assert "send_email" in m.pending_approvals(a, "law-helper")
    with pytest.raises(ValueError):
        m.get_run(a, "missing")


def test_protocol_lists_read_only_tools(api):
    a, _ = api
    server = m.build_server(a)
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {"nigraan_projects", "nigraan_health", "nigraan_failures", "nigraan_run",
                     "nigraan_evals", "nigraan_pending_approvals"}
    assert all(t.annotations.read_only_hint for t in tools)
    assert not any("approve" in n or "decide" in n for n in names)
