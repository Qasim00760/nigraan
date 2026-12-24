from sqlalchemy.engine import make_url


def test_password_placeholder_is_filled_and_encoded(monkeypatch):
    from app.db import _database_url

    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres.ref:[YOUR-PASSWORD]@pooler.example.com:6543/postgres")
    monkeypatch.setenv("DATABASE_PASSWORD", "p@ss/w#rd:%1")
    url = make_url(_database_url())
    assert url.password == "p@ss/w#rd:%1"
    assert url.host == "pooler.example.com" and url.port == 6543
    assert url.drivername == "postgresql+psycopg"
