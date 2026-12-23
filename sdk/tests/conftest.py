"""Start the real Nigraan API on a local port so the SDK is tested end to end over HTTP."""

import os
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
DB = Path(__file__).parent / "sdk_test.db"
if DB.exists():
    DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"
os.environ["ADMIN_TOKEN"] = "sdk-admin"
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "sdk"))
sys.path.insert(0, str(Path(__file__).parent))

import uvicorn  # noqa: E402

from app.main import app  # noqa: E402

ADMIN = {"X-Admin-Token": "sdk-admin"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server_url():
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(url + "/health").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    yield url
    server.should_exit = True


_counter = iter(range(10_000))


@pytest.fixture()
def project(server_url):
    slug = f"sdk-test-{next(_counter)}"
    r = httpx.post(server_url + "/v1/projects", json={"slug": slug, "name": slug}, headers=ADMIN)
    assert r.status_code == 201, r.text
    return {"slug": slug, "key": r.json()["api_key"], "url": server_url}
