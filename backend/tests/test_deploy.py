import pytest
from fastapi.testclient import TestClient

from app.db import engine_kwargs, normalize_url
from app.main import create_app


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
        cached = client.get("/", headers={"If-None-Match": page.headers["etag"]})
        assert cached.status_code == 304 and cached.headers["cache-control"] == "no-cache"
        assert "immutable" in client.get("/assets/index-abc123.js").headers["cache-control"]
        assert client.get("/assets/gone.js").status_code == 404
