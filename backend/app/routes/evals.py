from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..auth import allow_read, project_from_key
from ..db import get_db
from ..models import EvalResult, EvalRun, Project
from ..schemas import EvalRunDetail, EvalRunIn, EvalRunSummary, clip
from .projects import get_project

router = APIRouter(tags=["evals"])

BASELINE_BRANCHES = ("main", "master")


def _baseline(db: Session, project: Project, suite: str) -> EvalRun | None:
    """Latest run of the same suite on the default branch; falls back to the latest run of the suite."""
    base_q = (
        select(EvalRun)
        .where(EvalRun.project_id == project.id, EvalRun.suite == suite)
        .options(selectinload(EvalRun.results))
        .order_by(EvalRun.created_at.desc())
    )
    on_main = db.scalar(base_q.where(EvalRun.branch.in_(BASELINE_BRANCHES)).limit(1))
    return on_main or db.scalar(base_q.limit(1))


@router.post("/v1/eval-runs", response_model=EvalRunSummary, status_code=201)
def submit_eval_run(body: EvalRunIn, project: Project = Depends(project_from_key), db: Session = Depends(get_db)):
    case_ids = [r.case_id for r in body.results]
    if len(case_ids) != len(set(case_ids)):
        raise HTTPException(422, "Each case_id may appear only once per eval run.")

    baseline = _baseline(db, project, body.suite)
    total = len(body.results)
    passed = sum(r.passed for r in body.results)
    pass_rate = passed / total

    regressions: list[str] = []
    fixed: list[str] = []
    if baseline is not None:
        before = {r.case_id: r.passed for r in baseline.results}
        for r in body.results:
            if r.case_id in before:
                if before[r.case_id] and not r.passed:
                    regressions.append(r.case_id)
                elif not before[r.case_id] and r.passed:
                    fixed.append(r.case_id)

    reasons: list[str] = []
    if pass_rate < project.min_eval_pass_rate:
        reasons.append(f"Pass rate {pass_rate:.1%} is below the {project.min_eval_pass_rate:.0%} target.")
    if regressions:
        reasons.append(f"{len(regressions)} case(s) passed before and fail now: {', '.join(sorted(regressions)[:10])}.")

    eval_run = EvalRun(
        project_id=project.id,
        suite=body.suite,
        git_sha=body.git_sha[:40],
        branch=body.branch,
        trigger=body.trigger,
        total=total,
        passed=passed,
        pass_rate=round(pass_rate, 4),
        avg_score=round(sum(r.score for r in body.results) / total, 4),
        avg_latency_ms=round(sum(r.latency_ms for r in body.results) / total),
        total_cost_usd=round(sum(r.cost_usd for r in body.results), 6),
        baseline_id=baseline.id if baseline else None,
        regressions=sorted(regressions),
        fixed=sorted(fixed),
        gate_passed=not reasons,
        gate_reasons=reasons,
        results=[
            EvalResult(
                case_id=r.case_id,
                category=r.category,
                input=clip(r.input),
                output=clip(r.output),
                passed=r.passed,
                score=r.score,
                checks=[c.model_dump() for c in r.checks],
                latency_ms=r.latency_ms,
                cost_usd=r.cost_usd,
                run_id=r.run_id,
            )
            for r in body.results
        ],
    )
    db.add(eval_run)
    db.commit()
    return eval_run


@router.get("/v1/projects/{slug}/eval-runs", response_model=list[EvalRunSummary], dependencies=[Depends(allow_read)])
def list_eval_runs(slug: str, suite: str | None = None, limit: int = Query(default=30, ge=1, le=100),
                   db: Session = Depends(get_db)):
    project = get_project(db, slug)
    q = select(EvalRun).where(EvalRun.project_id == project.id)
    if suite:
        q = q.where(EvalRun.suite == suite)
    return db.scalars(q.order_by(EvalRun.created_at.desc()).limit(limit)).all()


@router.get("/v1/eval-runs/{eval_run_id}", response_model=EvalRunDetail, dependencies=[Depends(allow_read)])
def get_eval_run(eval_run_id: str, db: Session = Depends(get_db)):
    eval_run = db.scalar(
        select(EvalRun).where(EvalRun.id == eval_run_id).options(selectinload(EvalRun.results))
    )
    if eval_run is None:
        raise HTTPException(404, "Eval run not found.")
    return eval_run
