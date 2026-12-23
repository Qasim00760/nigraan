from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..auth import allow_read, project_from_key
from ..db import get_db
from ..models import EvalRun, Project, Run, Span
from ..schemas import RunBatchIn, RunDetail, RunIn, RunSummary, clip
from ..timeutil import aware, ms_between, percentile
from .projects import get_project

router = APIRouter(tags=["runs"])


def _store_run(db: Session, project: Project, body: RunIn) -> bool:
    if db.get(Run, body.id) is not None:
        return False  # idempotent: the SDK may retry a send
    spans = []
    for s in body.spans:
        spans.append(
            Span(
                id=s.id,
                parent_id=s.parent_id,
                name=s.name,
                kind=s.kind,
                status=s.status,
                model=s.model,
                input=clip(s.input),
                output=clip(s.output),
                error=clip(s.error),
                started_at=s.started_at,
                ended_at=s.ended_at,
                latency_ms=ms_between(s.started_at, s.ended_at),
                tokens_in=s.tokens_in,
                tokens_out=s.tokens_out,
                cost_usd=s.cost_usd,
                attributes=s.attributes,
            )
        )
    has_error_span = any(s.status == "error" for s in body.spans)
    run = Run(
        id=body.id,
        project_id=project.id,
        name=body.name,
        status="error" if body.status == "error" else body.status,
        input=clip(body.input),
        output=clip(body.output),
        error=clip(body.error),
        started_at=body.started_at,
        ended_at=body.ended_at,
        latency_ms=ms_between(body.started_at, body.ended_at),
        tokens_in=sum(s.tokens_in for s in body.spans),
        tokens_out=sum(s.tokens_out for s in body.spans),
        cost_usd=round(sum(s.cost_usd for s in body.spans), 8),
        environment=body.environment,
        tags=body.tags,
        attributes={**body.attributes, "had_span_error": has_error_span},
        spans=spans,
    )
    db.add(run)
    return True


@router.post("/v1/runs", status_code=202)
def ingest_runs(body: RunBatchIn, project: Project = Depends(project_from_key), db: Session = Depends(get_db)):
    stored = [r.id for r in body.runs if _store_run(db, project, r)]
    db.commit()
    return {"accepted": len(stored), "duplicates": len(body.runs) - len(stored)}


@router.get("/v1/projects/{slug}/runs", response_model=list[RunSummary], dependencies=[Depends(allow_read)])
def list_runs(
    slug: str,
    status: str | None = Query(default=None, pattern="^(ok|error)$"),
    name: str | None = None,
    environment: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    project = get_project(db, slug)
    q = select(Run).where(Run.project_id == project.id)
    if status:
        q = q.where(Run.status == status)
    if name:
        q = q.where(Run.name == name)
    if environment:
        q = q.where(Run.environment == environment)
    q = q.order_by(Run.started_at.desc()).limit(limit).offset(offset)
    return db.scalars(q).all()


@router.get("/v1/runs/{run_id}", response_model=RunDetail, dependencies=[Depends(allow_read)])
def get_run(run_id: str, db: Session = Depends(get_db)):
    run = db.scalar(select(Run).where(Run.id == run_id).options(selectinload(Run.spans)))
    if run is None:
        raise HTTPException(404, "Run not found.")
    return run


@router.get("/v1/projects/{slug}/stats", dependencies=[Depends(allow_read)])
def project_stats(
    slug: str,
    days: int = Query(default=7, ge=1, le=90),
    environment: str | None = None,
    db: Session = Depends(get_db),
):
    project = get_project(db, slug)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    q = select(Run).where(Run.project_id == project.id, Run.started_at >= since)
    if environment:
        q = q.where(Run.environment == environment)
    runs = db.scalars(q).all()

    latencies = [r.latency_ms for r in runs]
    errors = [r for r in runs if r.status == "error"]
    total_cost = sum(r.cost_usd for r in runs)
    n = len(runs)

    daily: dict[str, dict] = defaultdict(lambda: {"runs": 0, "errors": 0, "cost_usd": 0.0, "latencies": []})
    for r in runs:
        day = aware(r.started_at).date().isoformat()
        d = daily[day]
        d["runs"] += 1
        d["errors"] += r.status == "error"
        d["cost_usd"] += r.cost_usd
        d["latencies"].append(r.latency_ms)
    series = []
    for i in range(days - 1, -1, -1):
        day = (datetime.now(timezone.utc) - timedelta(days=i)).date().isoformat()
        d = daily.get(day, {"runs": 0, "errors": 0, "cost_usd": 0.0, "latencies": []})
        series.append(
            {
                "date": day,
                "runs": d["runs"],
                "errors": d["errors"],
                "cost_usd": round(d["cost_usd"], 6),
                "p95_latency_ms": round(percentile(d["latencies"], 95)),
            }
        )

    run_ids = [r.id for r in runs]
    by_model: list[dict] = []
    by_tool: list[dict] = []
    if run_ids:
        model_rows = db.execute(
            select(
                Span.model,
                func.count(),
                func.sum(Span.tokens_in),
                func.sum(Span.tokens_out),
                func.sum(Span.cost_usd),
                func.avg(Span.latency_ms),
            )
            .where(Span.run_id.in_(run_ids), Span.kind == "llm")
            .group_by(Span.model)
        ).all()
        by_model = [
            {
                "model": m or "unknown",
                "calls": c,
                "tokens_in": int(ti or 0),
                "tokens_out": int(to or 0),
                "cost_usd": round(cost or 0, 6),
                "avg_latency_ms": round(lat or 0),
            }
            for m, c, ti, to, cost, lat in model_rows
        ]
        tool_rows = db.execute(
            select(Span.name, Span.kind, Span.status, Span.latency_ms).where(
                Span.run_id.in_(run_ids), Span.kind.in_(["tool", "retrieval"])
            )
        ).all()
        grouped: dict[str, list] = defaultdict(list)
        for name, kind, status, lat in tool_rows:
            grouped[name].append((kind, status, lat))
        by_tool = sorted(
            (
                {
                    "name": name,
                    "kind": items[0][0],
                    "calls": len(items),
                    "errors": sum(1 for _, s, _ in items if s == "error"),
                    "p95_latency_ms": round(percentile([lat for _, _, lat in items], 95)),
                }
                for name, items in grouped.items()
            ),
            key=lambda x: -x["calls"],
        )

    top_errors = [
        {"error": e[:200], "count": c}
        for e, c in Counter((r.error or "unknown error").splitlines()[0] for r in errors).most_common(5)
    ]

    latest_eval = db.scalar(
        select(EvalRun).where(EvalRun.project_id == project.id).order_by(EvalRun.created_at.desc()).limit(1)
    )

    error_rate = len(errors) / n if n else 0.0
    p95 = percentile(latencies, 95)
    cost_per_run = total_cost / n if n else 0.0
    alerts = []
    if n and error_rate > project.max_error_rate:
        alerts.append(
            {"metric": "error_rate", "value": round(error_rate, 4), "limit": project.max_error_rate,
             "message": f"Error rate {error_rate:.1%} is above the {project.max_error_rate:.0%} budget."}
        )
    if n and p95 > project.max_p95_latency_ms:
        alerts.append(
            {"metric": "p95_latency_ms", "value": round(p95), "limit": project.max_p95_latency_ms,
             "message": f"p95 latency {p95 / 1000:.1f}s is above the {project.max_p95_latency_ms / 1000:.0f}s budget."}
        )
    if n and cost_per_run > project.max_cost_per_run_usd:
        alerts.append(
            {"metric": "cost_per_run_usd", "value": round(cost_per_run, 6), "limit": project.max_cost_per_run_usd,
             "message": f"Cost per run ${cost_per_run:.4f} is above the ${project.max_cost_per_run_usd} budget."}
        )
    if latest_eval and latest_eval.pass_rate < project.min_eval_pass_rate:
        alerts.append(
            {"metric": "eval_pass_rate", "value": latest_eval.pass_rate, "limit": project.min_eval_pass_rate,
             "message": f"Latest eval pass rate {latest_eval.pass_rate:.0%} is below the {project.min_eval_pass_rate:.0%} target."}
        )

    return {
        "project": {"slug": project.slug, "name": project.name, "description": project.description},
        "window_days": days,
        "runs": n,
        "errors": len(errors),
        "error_rate": round(error_rate, 4),
        "p50_latency_ms": round(percentile(latencies, 50)),
        "p95_latency_ms": round(p95),
        "total_cost_usd": round(total_cost, 6),
        "cost_per_run_usd": round(cost_per_run, 6),
        "tokens_in": sum(r.tokens_in for r in runs),
        "tokens_out": sum(r.tokens_out for r in runs),
        "series": series,
        "by_model": by_model,
        "by_tool": by_tool,
        "top_errors": top_errors,
        "latest_eval": None
        if latest_eval is None
        else {
            "id": latest_eval.id,
            "suite": latest_eval.suite,
            "pass_rate": latest_eval.pass_rate,
            "total": latest_eval.total,
            "gate_passed": latest_eval.gate_passed,
            "created_at": aware(latest_eval.created_at),
        },
        "budgets": {
            "max_cost_per_run_usd": project.max_cost_per_run_usd,
            "max_error_rate": project.max_error_rate,
            "max_p95_latency_ms": project.max_p95_latency_ms,
            "min_eval_pass_rate": project.min_eval_pass_rate,
        },
        "alerts": alerts,
    }
