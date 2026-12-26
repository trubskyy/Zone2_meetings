import pytest
from fastapi.testclient import TestClient

from app.db import normalize_url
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


def test_serves_web_app_without_shadowing_api(settings, tmp_path):
    (tmp_path / "index.html").write_text("<title>Zone 2 Club</title>")
    app = create_app(settings.model_copy(update={"web_dist": str(tmp_path)}))
    with TestClient(app) as client:
        assert "Zone 2 Club" in client.get("/?start=m1").text
        assert client.get("/api/health").json() == {"ok": True}
