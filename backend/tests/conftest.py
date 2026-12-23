import os
import sys
from pathlib import Path

import pytest

DB_FILE = Path(__file__).parent / "test.db"
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", f"sqlite:///{DB_FILE}")
os.environ["ADMIN_TOKEN"] = "test-admin"
os.environ.setdefault("PUBLIC_READ", "true")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

ADMIN = {"X-Admin-Token": "test-admin"}


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def project(client):
    r = client.post("/v1/projects", json={"slug": "demo-agent", "name": "Demo agent"}, headers=ADMIN)
    assert r.status_code == 201, r.text
    data = r.json()
    return {"slug": data["slug"], "headers": {"Authorization": f"Bearer {data['api_key']}"}}
