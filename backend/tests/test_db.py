import pytest
from sqlalchemy.engine import make_url


def test_password_placeholder_is_filled_and_encoded(monkeypatch):
    from app.db import _database_url

    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres.ref:[YOUR-PASSWORD]@pooler.example.com:6543/postgres")
    monkeypatch.setenv("DATABASE_PASSWORD", "p@ss/w#rd:%1")
    url = make_url(_database_url())
    assert url.password == "p@ss/w#rd:%1"
    assert url.host == "pooler.example.com" and url.port == 6543
    assert url.drivername == "postgresql+psycopg"


@pytest.mark.parametrize("raw", [
    'DATABASE_URL="postgresql://u:pw@h.example.com:6543/postgres"',
    "'postgresql://u:pw@h.example.com:6543/postgres' ",
    "psql postgresql://u:pw@h.example.com:6543/postgres",
    'DATABASE_URL="postgresql://u:pw@h.example.com:6543/postgres?pgbouncer=true"',
    '# pooled\nDATABASE_URL="postgresql://u:pw@h.example.com:6543/postgres?pgbouncer=true"\n\n'
    '# direct\nDIRECT_URL="postgresql://u:pw@h.example.com:5432/postgres"',
])
def test_copy_paste_slips_are_fixed(monkeypatch, raw):
    from app.db import _database_url

    monkeypatch.delenv("DATABASE_PASSWORD", raising=False)
    monkeypatch.setenv("DATABASE_URL", raw)
    assert _database_url() == "postgresql+psycopg://u:pw@h.example.com:6543/postgres"


@pytest.mark.parametrize("raw,hint", [
    ("", "empty"),
    ("https://s3cret.supabase.co", "web address"),
    ("s3cret-password", "no '://'"),
    ("postgresql://", "not in the form"),
])
def test_bad_url_is_explained_without_leaking_it(monkeypatch, raw, hint):
    from app.db import _database_url

    monkeypatch.delenv("DATABASE_PASSWORD", raising=False)
    monkeypatch.setenv("DATABASE_URL", raw)
    with pytest.raises(RuntimeError) as err:
        _database_url()
    assert hint in str(err.value) and "s3cret" not in str(err.value)


def test_real_driver_options_are_kept(monkeypatch):
    from app.db import _database_url

    monkeypatch.delenv("DATABASE_PASSWORD", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:pw@h.example.com:6543/postgres?pgbouncer=true&sslmode=require")
    assert _database_url().endswith("/postgres?sslmode=require")
