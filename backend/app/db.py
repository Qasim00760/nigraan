import os
import re
from urllib.parse import quote

from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool


# Query options from Supabase's Prisma snippet that the Postgres driver does not know.
_PRISMA_OPTIONS = {"pgbouncer", "connection_limit", "pool_timeout", "schema"}


def _clean(url: str) -> str:
    """Undo common copy-paste slips: NAME=, psql, quotes, extra lines and Prisma-only options."""
    found = re.search(r"postgres(?:ql)?(?:\+psycopg)?://[^\s\"']+", url)
    if not found:
        return url.strip().strip("\"'").strip()
    base, _, query = found.group(0).partition("?")
    kept = [p for p in query.split("&") if p and p.split("=")[0] not in _PRISMA_OPTIONS]
    return base + ("?" + "&".join(kept) if kept else "")


def _explain(url: str) -> str:
    """Say what is wrong with DATABASE_URL without ever printing any part of its value."""
    if not url:
        return "it is empty"
    if url.startswith(("http://", "https://")):
        return "it is a web address; copy the connection string from Supabase > Connect > Transaction pooler"
    if "://" not in url:
        return "it has no '://'; it must start with postgresql://"
    if any(c.isspace() for c in url):
        return "it contains a space or line break"
    return "it is not in the form postgresql://user:password@host:port/database"


def _database_url() -> str:
    url = _clean(os.getenv("DATABASE_URL", "sqlite:///./nigraan.db"))
    # Supabase's copied URI holds a placeholder; the raw password can stay in its own variable.
    password = os.getenv("DATABASE_PASSWORD", "")
    if password:
        url = url.replace("[YOUR-PASSWORD]", quote(password, safe=""))
    # Supabase and Heroku style URLs use "postgres://" or "postgresql://".
    # SQLAlchemy needs the driver name to pick psycopg 3.
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError):
        parsed = None
    if parsed is None or not (parsed.drivername.startswith("sqlite") or parsed.drivername == "postgresql+psycopg"
                              and parsed.host):
        raise RuntimeError(f"DATABASE_URL is not usable: {_explain(url)}.") from None
    return url


DATABASE_URL = _database_url()

if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
else:
    # Serverless functions start and stop often, so connections are not pooled here; the database's
    # own pooler (Supabase port 6543) does that. It runs in transaction mode, which cannot keep
    # prepared statements, so psycopg must not create them.
    engine = create_engine(
        DATABASE_URL,
        poolclass=NullPool,
        pool_pre_ping=True,
        connect_args={"prepare_threshold": None, "connect_timeout": 10},
    )

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# Optional Postgres schema, so Nigraan can share a database with another app without
# touching that app's tables. SQLite has no schemas, so it is ignored there.
DB_SCHEMA = None if DATABASE_URL.startswith("sqlite") else (os.getenv("DB_SCHEMA", "").strip() or None)
if DB_SCHEMA and not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", DB_SCHEMA):
    raise RuntimeError("DB_SCHEMA may contain only lowercase letters, digits and underscores.")


class Base(DeclarativeBase):
    metadata = MetaData(schema=DB_SCHEMA)


def create_tables() -> None:
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            # Several serverless copies can cold start at once. The lock lets one create the
            # tables while the others wait; it is released when this transaction ends.
            conn.execute(text("SELECT pg_advisory_xact_lock(724205118)"))
            if DB_SCHEMA:
                conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{DB_SCHEMA}"'))
        Base.metadata.create_all(conn)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
