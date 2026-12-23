from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import allow_read, hash_key, new_api_key, require_admin
from ..db import get_db
from ..models import Project
from ..schemas import ProjectBudgetsIn, ProjectCreated, ProjectIn, ProjectOut

router = APIRouter(prefix="/v1/projects", tags=["projects"])


def get_project(db: Session, slug: str) -> Project:
    project = db.scalar(select(Project).where(Project.slug == slug))
    if project is None:
        raise HTTPException(404, f"Project '{slug}' not found.")
    return project


@router.get("", response_model=list[ProjectOut], dependencies=[Depends(allow_read)])
def list_projects(db: Session = Depends(get_db)):
    return db.scalars(select(Project).order_by(Project.created_at)).all()


@router.post("", response_model=ProjectCreated, status_code=201, dependencies=[Depends(require_admin)])
def create_project(body: ProjectIn, db: Session = Depends(get_db)):
    if db.scalar(select(Project).where(Project.slug == body.slug)):
        raise HTTPException(409, f"Project '{body.slug}' already exists.")
    key = new_api_key()
    project = Project(slug=body.slug, name=body.name, description=body.description, api_key_hash=hash_key(key))
    db.add(project)
    db.commit()
    return ProjectCreated(**ProjectOut.model_validate(project).model_dump(), api_key=key)


@router.post("/{slug}/rotate-key", response_model=ProjectCreated, dependencies=[Depends(require_admin)])
def rotate_key(slug: str, db: Session = Depends(get_db)):
    project = get_project(db, slug)
    key = new_api_key()
    project.api_key_hash = hash_key(key)
    db.commit()
    return ProjectCreated(**ProjectOut.model_validate(project).model_dump(), api_key=key)


@router.patch("/{slug}/budgets", response_model=ProjectOut, dependencies=[Depends(require_admin)])
def update_budgets(slug: str, body: ProjectBudgetsIn, db: Session = Depends(get_db)):
    project = get_project(db, slug)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(project, field, value)
    db.commit()
    return project
