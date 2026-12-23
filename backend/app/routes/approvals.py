from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import allow_read, project_from_key, require_admin
from ..db import get_db
from ..models import Approval, Project
from ..schemas import ApprovalDecision, ApprovalIn, ApprovalOut
from ..timeutil import aware
from .projects import get_project

router = APIRouter(tags=["approvals"])


def _refresh(db: Session, approval: Approval) -> Approval:
    """A pending request past its deadline is expired, which the SDK treats as a rejection."""
    if approval.status == "pending" and aware(approval.expires_at) <= datetime.now(timezone.utc):
        approval.status = "expired"
        approval.decided_at = datetime.now(timezone.utc)
        db.commit()
    return approval


@router.post("/v1/approvals", response_model=ApprovalOut, status_code=201)
def request_approval(body: ApprovalIn, project: Project = Depends(project_from_key), db: Session = Depends(get_db)):
    approval = Approval(
        project_id=project.id,
        run_id=body.run_id,
        action=body.action,
        risk=body.risk,
        reason=body.reason,
        payload=body.payload,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=body.timeout_seconds),
    )
    db.add(approval)
    db.commit()
    return approval


@router.get("/v1/approvals/{approval_id}/status", response_model=ApprovalOut)
def approval_status(approval_id: str, project: Project = Depends(project_from_key), db: Session = Depends(get_db)):
    approval = db.get(Approval, approval_id)
    if approval is None or approval.project_id != project.id:
        raise HTTPException(404, "Approval not found.")
    return _refresh(db, approval)


@router.get("/v1/projects/{slug}/approvals", response_model=list[ApprovalOut], dependencies=[Depends(allow_read)])
def list_approvals(slug: str, status: str | None = Query(default=None, pattern="^(pending|approved|rejected|expired)$"),
                   limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    project = get_project(db, slug)
    rows = db.scalars(
        select(Approval).where(Approval.project_id == project.id).order_by(Approval.created_at.desc()).limit(limit)
    ).all()
    rows = [_refresh(db, a) for a in rows]
    return [a for a in rows if status is None or a.status == status]


@router.post("/v1/approvals/{approval_id}/decision", response_model=ApprovalOut, dependencies=[Depends(require_admin)])
def decide(approval_id: str, body: ApprovalDecision, db: Session = Depends(get_db)):
    approval = db.get(Approval, approval_id)
    if approval is None:
        raise HTTPException(404, "Approval not found.")
    _refresh(db, approval)
    if approval.status != "pending":
        raise HTTPException(409, f"This request is already {approval.status}.")
    approval.status = body.decision
    approval.note = body.note
    approval.decided_at = datetime.now(timezone.utc)
    db.commit()
    return approval
