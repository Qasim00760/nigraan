import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .auth import KEY_PREFIX, hash_key
from .db import SessionLocal, create_tables
from .models import Project
from .routes import approvals, evals, projects, runs


def seed_project_from_env() -> None:
    """Create (or re-key) one project from env vars, so a fresh deploy needs no admin API call.

    SEED_PROJECT_SLUG, SEED_PROJECT_NAME and SEED_PROJECT_KEY (must start with "ngr_").
    """
    slug = os.getenv("SEED_PROJECT_SLUG", "").strip()
    key = os.getenv("SEED_PROJECT_KEY", "").strip()
    if not slug or not key:
        return
    if not key.startswith(KEY_PREFIX) or len(key) < 24:
        raise RuntimeError("SEED_PROJECT_KEY must start with 'ngr_' and be at least 24 characters long.")
    with SessionLocal() as db:
        project = db.scalar(select(Project).where(Project.slug == slug))
        if project is None:
            db.add(Project(slug=slug, name=os.getenv("SEED_PROJECT_NAME", slug),
                           description=os.getenv("SEED_PROJECT_DESCRIPTION", ""), api_key_hash=hash_key(key)))
        else:
            project.api_key_hash = hash_key(key)
            project.name = os.getenv("SEED_PROJECT_NAME", project.name)
            project.description = os.getenv("SEED_PROJECT_DESCRIPTION", project.description)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  # another copy of the API created the project at the same moment


@asynccontextmanager
async def lifespan(_: FastAPI):
    create_tables()
    seed_project_from_env()
    yield


app = FastAPI(
    title="Nigraan API",
    description="Tracing, evaluation and human approval for AI agents.",
    version="1.0.0",
    lifespan=lifespan,
)

origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Token"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(projects.router)
app.include_router(runs.router)
app.include_router(evals.router)
app.include_router(approvals.router)
