import hashlib
import hmac
import os
import secrets

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Project

KEY_PREFIX = "ngr_"


def new_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Missing API key. Send 'Authorization: Bearer ngr_...'.")
    return authorization.split(" ", 1)[1].strip()


def project_from_key(
    authorization: str | None = Header(default=None), db: Session = Depends(get_db)
) -> Project:
    key = _bearer(authorization)
    project = db.scalar(select(Project).where(Project.api_key_hash == hash_key(key)))
    if project is None:
        raise HTTPException(401, "Unknown API key.")
    return project


def _admin_token() -> str:
    return os.getenv("ADMIN_TOKEN", "")


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    expected = _admin_token()
    if not expected:
        raise HTTPException(503, "ADMIN_TOKEN is not set on the server.")
    if not x_admin_token or not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(401, "Admin token required.")


def public_read_enabled() -> bool:
    return os.getenv("PUBLIC_READ", "true").lower() in {"1", "true", "yes"}


def allow_read(x_admin_token: str | None = Header(default=None)) -> None:
    """Read endpoints are public for the demo unless PUBLIC_READ=false."""
    if public_read_enabled():
        return
    require_admin(x_admin_token)
