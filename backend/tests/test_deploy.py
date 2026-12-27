import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.db import engine_kwargs, make_engine, normalize_url
from app.main import create_app
from app.migrate import alembic_config, migrate


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgres://u:p@h/db?sslmode=require", "postgresql+psycopg://u:p@h/db?sslmode=require"),
        ("postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("sqlite://", "sqlite://"),
    ],
)
def test_normalize_url(given, expected):
    assert normalize_url(given) == expected


def test_postgres_connections_time_out():
    assert engine_kwargs("postgresql+psycopg://u:p@h/db")["connect_args"]["connect_timeout"] > 0


def test_serves_web_app_without_shadowing_api(settings, tmp_path):
    (tmp_path / "index.html").write_text("<title>Zone 2 Club</title>")
    app = create_app(settings.model_copy(update={"web_dist": str(tmp_path)}))
    with TestClient(app) as client:
        assert "Zone 2 Club" in client.get("/?start=m1").text
        assert client.get("/api/health").json() == {"ok": True}


def test_only_hashed_assets_are_cached(settings, tmp_path):
    (tmp_path / "index.html").write_text("<title>Zone 2 Club</title>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-abc123.js").write_text("1")
    app = create_app(settings.model_copy(update={"web_dist": str(tmp_path)}))
    with TestClient(app) as client:
        page = client.get("/")
        assert page.headers["cache-control"] == "no-cache"
        assert page.headers["x-robots-tag"] == "noindex"
        cached = client.get("/", headers={"If-None-Match": page.headers["etag"]})
        assert cached.status_code == 304 and cached.headers["cache-control"] == "no-cache"
        assert "immutable" in client.get("/assets/index-abc123.js").headers["cache-control"]
        assert client.get("/assets/gone.js").status_code == 404


def test_migrations_match_models(tmp_path):
    """Migrating from nothing must build exactly the schema in app/models.py; otherwise add a migration."""
    url = f"sqlite:///{tmp_path / 'm.db'}"
    migrate(url)
    migrate(url)  # running it again on the next deploy is a no-op
    command.check(alembic_config(url))
    command.downgrade(alembic_config(url), "base")


def test_single_migration_head():
    assert len(ScriptDirectory.from_config(alembic_config("sqlite://")).get_heads()) == 1


def test_adopts_a_database_created_before_alembic(tmp_path):
    """The first production database was built by create_all: revision 0001's tables with no version stamp."""
    url = f"sqlite:///{tmp_path / 'old.db'}"
    command.upgrade(alembic_config(url), "0001")
    engine = make_engine(url)
    with engine.begin() as db:
        db.execute(text("DROP TABLE alembic_version"))
        db.execute(text("INSERT INTO users (display_name, share_bpm, created_at) VALUES ('Ana', 0, '2026-12-26')"))

    migrate(url)

    assert "hr_consent_at" in {c["name"] for c in inspect(engine).get_columns("users")}
    with engine.connect() as db:
        assert db.execute(text("SELECT display_name, easy_mode FROM users")).one() == ("Ana", 0)
    engine.dispose()
