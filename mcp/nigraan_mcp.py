"""Nigraan MCP server: lets Claude, Cursor or any MCP client ask how your agents are doing.

Read-only by design. It can report runs, failures, costs, eval results and the approval queue,
but it cannot approve anything: an AI approving its own risky actions would defeat the point.

Run (stdio):
    NIGRAAN_URL=https://your-api NIGRAAN_ADMIN_TOKEN=... python mcp/nigraan_mcp.py

Claude Desktop config:
    "nigraan": {"command": "python", "args": ["/path/to/mcp/nigraan_mcp.py"],
                "env": {"NIGRAAN_URL": "https://your-api"}}
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


class Api:
    def __init__(self, base_url: str | None = None, admin_token: str | None = None, transport=None):
        self.base_url = (base_url or os.getenv("NIGRAAN_URL", "http://localhost:8000")).rstrip("/")
        token = admin_token if admin_token is not None else os.getenv("NIGRAAN_ADMIN_TOKEN", "")
        self.headers = {"X-Admin-Token": token} if token else {}
        self.transport = transport

    def get(self, path: str, **params) -> Any:
        with httpx.Client(timeout=20, transport=self.transport) as c:
            r = c.get(self.base_url + path, headers=self.headers,
                      params={k: v for k, v in params.items() if v is not None})
        if r.status_code == 404:
            raise ValueError(r.json().get("detail", "not found"))
        r.raise_for_status()
        return r.json()


def _ms(ms: int) -> str:
    return f"{ms / 1000:.1f}s" if ms >= 1000 else f"{ms}ms"


def list_projects(api: Api) -> str:
    rows = api.get("/v1/projects")
    if not rows:
        return "No projects yet."
    return "\n".join(f"- {p['slug']}: {p['name']}" + (f" ({p['description']})" if p["description"] else "") for p in rows)


def project_health(api: Api, project: str, days: int = 7) -> str:
    s = api.get(f"/v1/projects/{project}/stats", days=days)
    lines = [
        f"{s['project']['name']} over the last {days} day(s):",
        f"- runs: {s['runs']}, errors: {s['errors']} ({s['error_rate']:.1%})",
        f"- latency p50 {_ms(s['p50_latency_ms'])}, p95 {_ms(s['p95_latency_ms'])}",
        f"- cost ${s['total_cost_usd']:.4f} total, ${s['cost_per_run_usd']:.5f} per run "
        f"({s['tokens_in']:,} tokens in, {s['tokens_out']:,} out)",
    ]
    if s["latest_eval"]:
        e = s["latest_eval"]
        lines.append(f"- latest eval '{e['suite']}': {e['pass_rate']:.1%} of {e['total']} cases, "
                     f"gate {'passed' if e['gate_passed'] else 'FAILED'}")
    for m in s["by_model"]:
        lines.append(f"- model {m['model']}: {m['calls']} calls, ${m['cost_usd']:.4f}, avg {_ms(m['avg_latency_ms'])}")
    if s["top_errors"]:
        lines.append("Top errors:")
        lines += [f"  - {e['count']}x {e['error']}" for e in s["top_errors"]]
    lines.append("Alerts: " + ("none" if not s["alerts"] else "; ".join(a["message"] for a in s["alerts"])))
    return "\n".join(lines)


def recent_failures(api: Api, project: str, limit: int = 10) -> str:
    runs = api.get(f"/v1/projects/{project}/runs", status="error", limit=limit)
    if not runs:
        return "No failed runs."
    return "\n".join(
        f"- {r['started_at'][:19]} {r['name']} [{r['id']}] after {_ms(r['latency_ms'])}: "
        f"{(r['error'] or 'no message').splitlines()[0][:200]}"
        for r in runs
    )


def get_run(api: Api, run_id: str) -> str:
    r = api.get(f"/v1/runs/{run_id}")
    lines = [
        f"Run {r['name']} [{r['status']}] {r['started_at'][:19]}, {_ms(r['latency_ms'])}, "
        f"${r['cost_usd']:.5f}, {r['tokens_in']}+{r['tokens_out']} tokens",
        f"Input: {r['input'][:500]}",
        f"Output: {r['output'][:800]}",
    ]
    if r["error"]:
        lines.append(f"Error: {r['error'][:800]}")
    lines.append("Steps:")
    depth: dict[str | None, int] = {None: 0}
    for s in r["spans"]:
        d = depth.get(s["parent_id"], 0) + (1 if s["parent_id"] else 0)
        depth[s["id"]] = d
        extra = f" {s['model']} {s['tokens_in']}+{s['tokens_out']} tok ${s['cost_usd']:.5f}" if s["kind"] == "llm" else ""
        err = f" ERROR: {s['error'][:150]}" if s["status"] == "error" else ""
        lines.append(f"{'  ' * (d + 1)}- [{s['kind']}] {s['name']} {_ms(s['latency_ms'])}{extra}{err}")
    return "\n".join(lines)


def eval_report(api: Api, project: str, suite: str | None = None) -> str:
    runs = api.get(f"/v1/projects/{project}/eval-runs", suite=suite, limit=5)
    if not runs:
        return "No eval runs yet."
    latest = api.get(f"/v1/eval-runs/{runs[0]['id']}")
    lines = [
        f"Latest eval '{latest['suite']}' on {latest['branch'] or 'unknown branch'} "
        f"({latest['git_sha'][:7] or 'no sha'}): {latest['passed']}/{latest['total']} passed "
        f"({latest['pass_rate']:.1%}), gate {'passed' if latest['gate_passed'] else 'FAILED'}",
    ]
    lines += [f"- {r}" for r in latest["gate_reasons"]]
    if latest["regressions"]:
        lines.append("Regressions: " + ", ".join(latest["regressions"]))
    failed = [r for r in latest["results"] if not r["passed"]]
    if failed:
        lines.append("Failed cases:")
        for r in failed[:15]:
            why = "; ".join(f"{c['name']}: {c['detail']}" for c in r["checks"] if not c["passed"])
            lines.append(f"  - {r['case_id']}: {why[:250]}")
    if len(runs) > 1:
        lines.append("History: " + ", ".join(f"{r['created_at'][:10]} {r['pass_rate']:.0%}" for r in runs))
    return "\n".join(lines)


def pending_approvals(api: Api, project: str) -> str:
    rows = api.get(f"/v1/projects/{project}/approvals", status="pending")
    if not rows:
        return "Nothing is waiting for approval."
    return "\n".join(
        f"- [{a['risk']}] {a['action']} ({a['id']}), asked {a['created_at'][:19]}, expires {a['expires_at'][:19]}: "
        f"{a['reason'] or 'no reason given'}; payload {str(a['payload'])[:200]}"
        for a in rows
    ) + "\nApprove or reject these on the Nigraan dashboard."


def build_server(api: Api | None = None) -> MCPServer:
    api = api or Api()
    server = MCPServer(
        "nigraan",
        instructions="Read-only view of AI agent health: runs, failures, cost, eval results and pending approvals.",
    )

    @server.tool(description="List the agents (projects) Nigraan monitors.", annotations=READ_ONLY)
    def nigraan_projects() -> str:
        return list_projects(api)

    @server.tool(description="Runs, error rate, latency, cost, latest eval and alerts for one agent.", annotations=READ_ONLY)
    def nigraan_health(project: str, days: int = 7) -> str:
        return project_health(api, project, days)

    @server.tool(description="The most recent failed runs of an agent with their error messages.", annotations=READ_ONLY)
    def nigraan_failures(project: str, limit: int = 10) -> str:
        return recent_failures(api, project, limit)

    @server.tool(description="Step-by-step trace of one run: LLM calls, tools, tokens, cost and errors.", annotations=READ_ONLY)
    def nigraan_run(run_id: str) -> str:
        return get_run(api, run_id)

    @server.tool(description="Latest eval result for an agent: pass rate, regressions and why cases failed.", annotations=READ_ONLY)
    def nigraan_evals(project: str, suite: str | None = None) -> str:
        return eval_report(api, project, suite)

    @server.tool(description="Risky actions waiting for a human decision. Decisions are made on the dashboard.", annotations=READ_ONLY)
    def nigraan_pending_approvals(project: str) -> str:
        return pending_approvals(api, project)

    return server


if __name__ == "__main__":
    build_server().run()
