from datetime import timedelta

import pytest

from app.api import public
from app.db import utcnow


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(public, "CACHE_S", 0)


def create(client, headers, minutes=60, **kw):
    starts_at = (utcnow() + timedelta(minutes=minutes)).isoformat() + "Z"
    r = client.post("/api/meetings", json={"title": "Secret title", "starts_at": starts_at, **kw}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def listed(client):
    return client.get("/api/public/sessions").json()


def test_shows_theme_time_and_sign_ups_without_signing_in(client, login):
    ana, bo = login("Ana")[0], login("Bo")[0]
    mid = create(client, ana, category="ai", topic="Secret words")
    client.post(f"/api/meetings/{mid}/join", json={}, headers=bo)
    r = client.get("/api/public/sessions", headers={"Origin": "https://rozomove.com"})
    assert r.headers["access-control-allow-origin"] == "*"
    [s] = r.json()
    assert set(s) == {"id", "category", "starts_at", "duration_min", "activity", "signed_up"}
    assert (s["id"], s["category"], s["signed_up"]) == (mid, "ai", 2) and s["starts_at"].endswith("Z")
    assert "Secret" not in r.text and "Ana" not in r.text
    client.post(f"/api/meetings/{mid}/leave", headers=bo)
    assert listed(client)[0]["signed_up"] == 1


def test_other_routes_stay_closed_to_other_websites(client):
    r = client.get("/api/config", headers={"Origin": "https://rozomove.com"})
    assert "access-control-allow-origin" not in r.headers


def test_leaves_out_private_cancelled_and_far_away(client, login):
    ana = login("Ana")[0]
    create(client, ana, visibility="private")
    create(client, ana, minutes=15 * 24 * 60)
    client.post(f"/api/meetings/{create(client, ana)}/cancel", headers=ana)
    running = create(client, ana, minutes=-5)
    assert [s["id"] for s in listed(client)] == [running]


def test_one_host_cannot_fill_the_website(client, login):
    ana, bo = login("Ana")[0], login("Bo")[0]
    for _ in range(public.MAX_PER_HOST + 2):
        create(client, ana)
    other = create(client, bo, minutes=120)
    ids = [s["id"] for s in listed(client)]
    assert len(ids) == public.MAX_PER_HOST + 1 and ids[-1] == other


def test_visitors_share_one_answer(client, login, monkeypatch):
    monkeypatch.setattr(public, "CACHE_S", 60)
    assert listed(client) == []
    create(client, login("Ana")[0])
    assert listed(client) == []
