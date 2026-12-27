from collections.abc import Iterator
from datetime import UTC, datetime

from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    """Naive UTC timestamp. All datetimes are stored naive-UTC so SQLite and Postgres behave alike."""
    return datetime.now(UTC).replace(tzinfo=None)


def normalize_url(url: str) -> str:
    """Hosts such as Neon hand out postgres:// URLs; point them at the psycopg 3 driver we install."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def engine_kwargs(database_url: str) -> dict:
    kwargs: dict = {}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if database_url in ("sqlite://", "sqlite:///:memory:"):
            # In-memory DB must share one connection across threads (tests).
            kwargs["poolclass"] = StaticPool
    else:
        # Serverless Postgres drops idle connections; check them before use.
        kwargs["pool_pre_ping"] = True
        # Fail instead of hanging when the DB is unreachable; leaves room for a wake from suspend.
        kwargs["connect_args"] = {"connect_timeout": 10}
    return kwargs


def make_engine(database_url: str) -> Engine:
    database_url = normalize_url(database_url)
    return create_engine(database_url, **engine_kwargs(database_url))


def make_sessionmaker(database_url: str) -> sessionmaker[Session]:
    engine = make_engine(database_url)
    # Import models so they register on Base.metadata before create_all.
    from app import models  # noqa: F401

    # SQLite (local dev and tests) creates tables directly. Postgres is changed only by Alembic
    # migrations, applied by app/migrate.py before each deploy.
    if engine.dialect.name == "sqlite":
        Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessionmaker() as db:
        yield db
