from datetime import timedelta

from app.api import public
from app.db import utcnow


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


def test_the_list_has_a_limit(client, login, monkeypatch):
    monkeypatch.setattr(public, "MAX_SESSIONS", 3)
    for name in ("Ana", "Bo"):
        headers = login(name)[0]
        create(client, headers)
        create(client, headers)
    assert len(listed(client)) == 3


def test_ended_sessions_disappear(client, login, monkeypatch):
    create(client, login("Ana")[0], minutes=5, duration_min=10)
    assert len(listed(client)) == 1
    later = utcnow() + timedelta(minutes=16)
    monkeypatch.setattr(public, "utcnow", lambda: later)
    assert listed(client) == []  # from the kept answer
    client.app.state.upcoming.clear()
    assert listed(client) == []  # and when read again


def test_visitors_do_not_wake_the_database_but_see_changes_at_once(client, login, monkeypatch):
    loads, load = [], public._load
    monkeypatch.setattr(public, "_load", lambda db: loads.append(1) or load(db))
    ana, bo = login("Ana")[0], login("Bo")[0]
    for _ in range(3):
        assert listed(client) == []
    assert len(loads) == 1
    mid = create(client, ana)
    assert listed(client)[0]["signed_up"] == 1
    client.post(f"/api/meetings/{mid}/join", json={}, headers=bo)
    assert listed(client)[0]["signed_up"] == 2
    client.post(f"/api/meetings/{mid}/leave", headers=bo)
    assert listed(client)[0]["signed_up"] == 1
    client.post(f"/api/meetings/{mid}/cancel", headers=ana)
    assert listed(client) == []


def test_an_answer_read_during_a_change_is_not_kept():
    cache = public.UpcomingCache()
    assert cache.get(lambda: cache.clear() or ["old"]) == ["old"]
    assert cache.get(lambda: ["new"]) == ["new"]
    assert cache.get(lambda: ["unused"]) == ["new"]
