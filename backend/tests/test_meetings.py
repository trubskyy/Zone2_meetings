import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from starlette.websockets import WebSocketDisconnect

from app.db import utcnow
from app.models import Attendance, Meeting


def _soon(minutes: int = 10) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def _create(client, headers, **kw):
    body = {"title": "Founders ride", "starts_at": _soon(), "activity": "bike", **kw}
    r = client.post("/api/meetings", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_requires_auth(client):
    assert client.get("/api/meetings").status_code == 401


def test_dev_login_disabled_by_default(client, settings):
    settings.dev_login = False
    assert client.post("/api/auth/dev", json={"name": "x"}).status_code == 404


def test_create_list_join_leave(client, login):
    host, _, _ = login("Host")
    guest, _, _ = login("Guest")
    m = _create(client, host, voice_link="https://t.me/zone2club?videochat")
    assert m["joined"] and m["attendee_count"] == 1 and m["starts_at"].endswith("Z")

    listed = client.get("/api/meetings", headers=guest).json()
    assert [x["id"] for x in listed] == [m["id"]]
    assert not listed[0]["joined"]

    joined = client.post(f"/api/meetings/{m['id']}/join", json={}, headers=guest).json()
    assert joined["joined"] and joined["attendee_count"] == 2
    assert client.get("/api/meetings?mine=true", headers=guest).json()[0]["id"] == m["id"]

    assert client.post(f"/api/meetings/{m['id']}/leave", headers=guest).status_code == 204
    assert client.get(f"/api/meetings/{m['id']}", headers=guest).json()["attendee_count"] == 1


@pytest.mark.parametrize("starts_in, still_joined", [(60, False), (-5, True)], ids=["before", "during"])
def test_leaving_after_moving(client, login, starts_in, still_joined):
    """Trying the talk test early doesn't keep you signed up; minutes from the session itself are kept."""
    (host, _, _), (guest, _, me) = login("Ana"), login("Bo")
    starts_at = (utcnow() + timedelta(minutes=starts_in)).isoformat() + "Z"
    body = {"title": "Ride", "starts_at": starts_at, "voice_chat": False}
    mid = client.post("/api/meetings", json=body, headers=host).json()["id"]
    client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
    with client.app.state.sessionmaker() as db:
        db.query(Attendance).filter_by(meeting_id=mid, user_id=me["id"]).update({"tracked_seconds": 30})
        db.commit()
    assert client.post(f"/api/meetings/{mid}/leave", headers=guest).status_code == 204
    assert client.get(f"/api/meetings/{mid}", headers=guest).json()["joined"] is still_joined


def test_host_cancels_a_session(client, login, monkeypatch):
    (host, _, _), (guest, token, _), (other, _, _) = login("Ana"), login("Bo"), login("Cy")
    mid = _create(client, host)["id"]
    client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
    woken = []
    monkeypatch.setattr(client.app.state.reminders, "wake", lambda: woken.append(1))

    assert client.post(f"/api/meetings/{mid}/cancel", headers=guest).status_code == 403
    assert not woken
    for _ in range(2):  # a second tap changes nothing
        assert client.post(f"/api/meetings/{mid}/cancel", headers=host).json()["cancelled"] is True
    assert woken == [1]

    # People who joined still see it, marked; nobody else does, and nobody can join or enter.
    assert [m["cancelled"] for m in client.get("/api/meetings", headers=guest).json()] == [True]
    assert client.get("/api/meetings", headers=other).json() == []
    for headers in (guest, other):
        assert client.post(f"/api/meetings/{mid}/join", json={}, headers=headers).status_code == 410
    with client.websocket_connect(f"/api/meetings/{mid}/live?token={token}") as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4410


def test_cancelling_reaches_people_already_in_the_room(client, login):
    (host, _, _), (guest, token, _) = login("Ana"), login("Bo")
    mid = _create(client, host)["id"]
    client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
    with client.websocket_connect(f"/api/meetings/{mid}/live?token={token}") as ws:
        assert ws.receive_json()["type"] == "state"
        assert client.post(f"/api/meetings/{mid}/cancel", headers=host).status_code == 200
        assert ws.receive_json() == {"type": "cancelled"}


def test_cancelled_while_connecting(client, login, monkeypatch):
    from app.api import live

    host, token, _ = login("Ana")
    mid = _create(client, host)["id"]
    load = live._load_participant

    def load_then_cancel(sessionmaker, meeting_id, user_id):
        found = load(sessionmaker, meeting_id, user_id)
        with sessionmaker() as db:
            db.get(Meeting, meeting_id).cancelled_at = utcnow()
            db.commit()
        return found

    monkeypatch.setattr(live, "_load_participant", load_then_cancel)
    with client.websocket_connect(f"/api/meetings/{mid}/live?token={token}") as ws:
        assert ws.receive_json() == {"type": "cancelled"}


def test_cancelling_is_refused_after_the_start_and_hides_private_sessions(client, login):
    (host, _, _), (other, _, _) = login("Ana"), login("Bo")
    started = _create(client, host, starts_at=_soon(-5))["id"]
    assert client.post(f"/api/meetings/{started}/cancel", headers=host).status_code == 409
    private = _create(client, host, visibility="private", voice_chat=False)["id"]
    assert client.post(f"/api/meetings/{private}/cancel", headers=other).status_code == 404


def test_finished_meetings_drop_off_the_list(client, login):
    h, _, _ = login("Host")
    _create(client, h, starts_at=(datetime.now(UTC) - timedelta(hours=2)).isoformat(), duration_min=30)
    assert client.get("/api/meetings", headers=h).json() == []


def test_private_meeting_needs_invite_code(client, login):
    host, _, _ = login("Host")
    guest, _, _ = login("Guest")
    m = _create(client, host, visibility="private")
    code = m["invite_code"]
    assert code
    assert client.get("/api/meetings", headers=guest).json() == []
    assert client.get(f"/api/meetings/{m['id']}", headers=guest).status_code == 404
    assert client.post(f"/api/meetings/{m['id']}/join", json={"invite_code": "nope"}, headers=guest).status_code == 404
    seen = client.get(f"/api/meetings/{m['id']}?invite_code={code}", headers=guest).json()
    assert seen["invite_code"] is None  # only the host sees the code
    assert client.post(f"/api/meetings/{m['id']}/join", json={"invite_code": code}, headers=guest).json()["joined"]


def test_profile_update_changes_zones(client, login, consent):
    h, _, _ = login("Ana")
    consent(h)
    r = client.patch("/api/me", json={"resting_hr": 50, "max_hr": 190, "share_bpm": True}, headers=h)
    me = r.json()
    assert me["share_bpm"] and me["zones"]["max_hr"] == 190 and not me["zones"]["estimated"]
    bad = client.patch("/api/me", json={"zone2_low": 150, "zone2_high": 140}, headers=h)
    assert bad.status_code == 422


def test_live_room_shares_zone_not_bpm(client, login, consent):
    host, host_token, host_user = login("Host")
    consent(host)
    guest, guest_token, _ = login("Guest")
    m = _create(client, host)
    url = f"/api/meetings/{m['id']}/live"

    with pytest.raises(WebSocketDisconnect) as exc:  # not joined yet
        with client.websocket_connect(f"{url}?token={guest_token}") as ws:
            ws.receive_json()
    assert exc.value.code == 4403
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"{url}?token=garbage") as ws:
            ws.receive_json()
    assert exc.value.code == 4401

    with client.websocket_connect(f"{url}?token={host_token}") as ws:
        assert ws.receive_json()["participants"][0]["zone"] is None
        ws.send_json({"type": "hr", "bpm": 135})
        state = ws.receive_json()
        me = state["participants"][0]
        assert me["user_id"] == host_user["id"] and me["zone"] == 2 and me["bpm"] is None
        ws.send_json({"type": "effort", "level": "breathless"})
        assert ws.receive_json()["participants"][0]["zone"] == 4
        ws.send_json({"type": "hr", "bpm": 5})
        assert ws.receive_json()["type"] == "error"

    summary = client.get(f"/api/meetings/{m['id']}/summary", headers=host).json()
    me = summary["attendees"][0]
    assert me["avg_hr"] == 135.0 and me["left_at"] is not None

    client.post(f"/api/meetings/{m['id']}/join", json={}, headers=guest)
    others_view = client.get(f"/api/meetings/{m['id']}/summary", headers=guest).json()
    host_row = next(a for a in others_view["attendees"] if a["user"]["id"] == host_user["id"])
    assert host_row["avg_hr"] is None  # host hasn't opted in to sharing BPM


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/" + "a" * 600,
        "https://example.com/" + "é" * 200,  # short as typed, over the limit once percent-encoded
    ],
)
def test_overlong_voice_link_is_rejected(client, login, link):
    h, _, _ = login("Host")
    body = {"title": "Ride", "starts_at": _soon(), "voice_link": link}
    assert client.post("/api/meetings", json=body, headers=h).status_code == 422


def test_live_room_db_calls_stay_off_the_event_loop(client, login):
    h, token, _ = login("Host")
    m = _create(client, h)
    real = client.app.state.sessionmaker
    on_loop = []

    def spy():
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real()

    client.app.state.sessionmaker = spy
    with client.websocket_connect(f"/api/meetings/{m['id']}/live?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "effort", "level": "conversational"})
        ws.receive_json()
    client.app.state.sessionmaker = real
    assert on_loop == [False, False, False]  # load on connect, look again for a cancellation, persist on disconnect


GROUP = "https://t.me/+communityInvite"


@pytest.mark.parametrize(
    "body, expected",
    [
        ({}, GROUP),
        ({"visibility": "private"}, None),
        ({"voice_chat": False}, None),
        ({"voice_chat": False, "voice_link": "mygroup"}, None),
        ({"voice_link": "mygroup"}, "https://t.me/mygroup?videochat"),
        ({"visibility": "private", "voice_link": "mygroup"}, "https://t.me/mygroup?videochat"),
    ],
)
def test_voice_chat_defaults_to_the_community_group(client, login, settings, body, expected):
    settings.group_url = GROUP
    assert client.get("/api/config").json() == {"community_group": True}
    h, _, _ = login("Host")
    assert _create(client, h, **body)["voice_link"] == expected


def test_no_voice_chat_when_no_community_group_is_set(client, login, settings):
    settings.group_url = ""
    assert client.get("/api/config").json() == {"community_group": False}
    h, _, _ = login("Host")
    assert _create(client, h)["voice_link"] is None


@pytest.mark.parametrize(
    "typed, stored",
    [
        (" @My_Group1 ", "https://t.me/My_Group1?videochat"),
        ("t.me/mygroup", "https://t.me/mygroup?videochat"),
        ("https://t.me/mygroup/", "https://t.me/mygroup?videochat"),
        ("telegram.me/mygroup", "https://t.me/mygroup?videochat"),
        ("www.t.me/mygroup", "https://t.me/mygroup?videochat"),
        ("t.me/+AbC-123", "https://t.me/+AbC-123"),
        ("meet.example.com/room", "https://meet.example.com/room"),
        ("https://t.me/mygroup?videochat=hash", "https://t.me/mygroup?videochat=hash"),
        ("https://meet.example.com/room", "https://meet.example.com/room"),
    ],
)
def test_group_names_become_voice_chat_links(client, login, typed, stored):
    h, _, _ = login("Host")
    assert _create(client, h, voice_link=typed)["voice_link"] == stored


@pytest.mark.parametrize("typed", ["", "abc", "my riding group", "javascript:alert(1)", "example.com"])
def test_an_unusable_group_name_is_rejected(client, login, typed):
    h, _, _ = login("Host")
    r = client.post("/api/meetings", json={"title": "Ride", "starts_at": _soon(), "voice_link": typed}, headers=h)
    assert r.status_code == 422
