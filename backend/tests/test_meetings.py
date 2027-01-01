import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from app.db import utcnow
from app.live import LiveHub, LiveParticipant
from app.main import create_app
from app.models import Attendance, Meeting, User
from app.zones import zone_profile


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


def test_category(client, login):
    host, _, _ = login("Host")
    guest, _, _ = login("Guest")
    assert _create(client, host)["category"] is None
    m = _create(client, host, category="ai", topic="Agents at work")
    assert (m["category"], m["topic"]) == ("ai", "Agents at work")
    assert [x["category"] for x in client.get("/api/meetings", headers=guest).json()] == [None, "ai"]
    r = client.post("/api/meetings", json={"title": "x", "starts_at": _soon(), "category": "gossip"}, headers=host)
    assert r.status_code == 422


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
    mid = _create(client, h, duration_min=30)["id"]
    _move(client, mid, timedelta(hours=-2))
    assert client.get("/api/meetings", headers=h).json() == []


def _move(client, meeting_id, by):
    with client.app.state.sessionmaker() as db:
        db.get(Meeting, meeting_id).starts_at += by
        db.commit()


def test_a_finished_session_takes_nobody_new(client, login):
    (host, _, _), (guest, _, _), (other, _, _) = login("Ana"), login("Bo"), login("Cy")
    mid = _create(client, host, duration_min=30)["id"]
    client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
    _move(client, mid, timedelta(hours=-2))
    assert client.post(f"/api/meetings/{mid}/join", json={}, headers=other).status_code == 410
    assert client.post(f"/api/meetings/{mid}/join", json={}, headers=guest).status_code == 200  # already in
    late = {"title": "Ride", "starts_at": _soon(-60), "duration_min": 30}
    assert client.post("/api/meetings", json=late, headers=host).status_code == 422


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
    assert host_row["tracked_seconds"] is None and host_row["zone2_seconds"] is None  # only the total is shared
    assert me["tracked_seconds"] is not None


def test_summary_shows_who_took_part_but_never_one_persons_minutes(client, login):
    (host, _, me), (guest, _, _) = login("Ana"), login("Bo")
    mid = _create(client, host)["id"]
    client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
    with client.app.state.sessionmaker() as db:
        db.query(Attendance).filter_by(user_id=me["id"]).update({"tracked_seconds": 120, "zone2_seconds": 60})
        db.commit()
    def summary(headers):
        s = client.get(f"/api/meetings/{mid}/summary", headers=headers).json()
        return s["people"], s["total_zone2_minutes"]

    assert summary(host) == (1, 1)
    assert summary(guest) == (1, None)  # the total would be Ana's own minutes
    with client.app.state.sessionmaker() as db:
        db.query(Attendance).filter(Attendance.user_id != me["id"]).update({"tracked_seconds": 60})
        db.commit()
    assert summary(guest) == (2, None)  # Bo took part, but only Ana was in Zone 2
    with client.app.state.sessionmaker() as db:
        db.query(Attendance).filter(Attendance.user_id != me["id"]).update({"zone2_seconds": 3})
        db.commit()
    assert summary(guest) == (2, None)  # a few seconds don't hide whose minutes they are
    with client.app.state.sessionmaker() as db:
        db.query(Attendance).filter(Attendance.user_id != me["id"]).update({"zone2_seconds": 60})
        db.commit()
    assert summary(guest) == (2, 2)


@pytest.mark.parametrize("body", [{"display_name": None}, {"share_bpm": None}, {"display_name": "  "},
                                  {"resting_hr": 110, "max_hr": 105}])  # fmt: skip
def test_profile_refuses_values_it_cannot_store_or_use(client, login, consent, body):
    h, _, _ = login("Ana")
    consent(h)
    assert client.patch("/api/me", json=body, headers=h).status_code == 422
    assert client.get("/api/me", headers=h).json()["display_name"] == "Ana"


def test_turning_off_sharing_reaches_a_running_live_room(client, login, consent):
    h, token, _ = login("Ana")
    consent(h)
    client.patch("/api/me", json={"share_bpm": True}, headers=h)
    mid = _create(client, h)["id"]
    with client.websocket_connect(f"/api/meetings/{mid}/live?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "hr", "bpm": 135})
        assert ws.receive_json()["participants"][0]["bpm"] == 135
        client.patch("/api/me", json={"share_bpm": False}, headers=h)  # on another device
        assert ws.receive_json()["participants"][0]["bpm"] is None


def test_others_get_only_a_name_and_a_zone(client, login):
    (host, host_token, host_user), (guest, guest_token, guest_user) = login("Ana"), login("Bo")
    with client.app.state.sessionmaker() as db:
        for u in db.query(User):
            u.username, u.photo_url = f"tg_{u.display_name}", "https://t.me/photo.jpg"
        db.commit()
    mid = _create(client, host)["id"]
    client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
    url = f"/api/meetings/{mid}/live?token="
    with client.websocket_connect(url + host_token) as a:
        a.receive_json()
        with client.websocket_connect(url + guest_token) as b:
            a.receive_json(), b.receive_json()
            b.send_json({"type": "effort", "level": "conversational"})
            for ws, me in ((a, host_user), (b, guest_user)):
                for p in ws.receive_json()["participants"]:
                    own = {"zone2_pct"} if p["user_id"] == me["id"] else set()
                    assert set(p) == {"user_id", "name", "zone", "bpm"} | own

    person = {"id", "display_name"}
    assert all(set(m["host"]) == person for m in client.get("/api/meetings", headers=guest).json())
    summary = client.get(f"/api/meetings/{mid}/summary", headers=guest).json()
    assert all(set(x["user"]) == person for x in summary["attendees"])
    theirs, own = sorted(summary["attendees"], key=lambda x: x["user"]["id"] == guest_user["id"])
    assert own["joined_at"] and own["left_at"]
    assert all(value is None for field, value in theirs.items() if field != "user")
    assert client.get("/api/me", headers=host).json()["username"] == "tg_Ana"  # your own


def test_time_stops_counting_well_after_the_end():
    p = LiveParticipant(1, "Ana", zone_profile(), share_bpm=False, counts_until=100)
    for now in (90, 95, 103, 106):
        p.record(effort="conversational", now=now)
    assert p.tracked_s == p.zone2_s == 10
    p.record(bpm=130, now=107)
    assert p.hr_samples == 0


def test_the_planned_end_sets_when_time_stops_counting(client, login):
    from app.api.live import _load_participant

    h, _, me = login("Ana")
    mid = _create(client, h, starts_at=_soon(0), duration_min=30)["id"]
    p = _load_participant(client.app.state.sessionmaker, mid, me["id"])
    assert p.counts_until - p.counts_from == pytest.approx((10 + 30 + 30) * 60)


def test_a_dead_connection_does_not_hold_up_the_room(monkeypatch):
    monkeypatch.setattr("app.live.SEND_TIMEOUT_S", 0.05)

    class Socket:
        def __init__(self, dead=False):
            self.dead, self.got = dead, []

        async def send_text(self, text):
            if self.dead:
                await asyncio.sleep(60)
            self.got.append(text)

    async def scenario():
        hub, dead, alive = LiveHub(), Socket(dead=True), Socket()
        for user_id, ws in ((1, dead), (2, alive)):
            await hub.connect(5, ws, LiveParticipant(user_id, "Ana", zone_profile(), share_bpm=False))
        await asyncio.wait_for(hub.broadcast(5), timeout=5)
        return alive.got

    assert len(asyncio.run(scenario())) == 1


def _get_in_first(sessionmaker, row):
    """Saves `row` from another connection just before the request saves its own."""
    pending = [row]

    def before_flush(session, *_):
        if pending and any(type(new) is type(row) for new in session.new):
            other = pending.pop()
            with Session(sessionmaker.kw["bind"]) as db:
                db.add(other)
                db.commit()

    event.listen(sessionmaker, "before_flush", before_flush)


def test_double_tap_on_join(tmp_path, settings):
    app = create_app(settings.model_copy(update={"database_url": f"sqlite:///{tmp_path / 'a.db'}"}))
    with TestClient(app) as client:
        def login(name):
            r = client.post("/api/auth/dev", json={"name": name}).json()
            return {"Authorization": f"Bearer {r['token']}"}, r["user"]["id"]

        (host, _), (guest, guest_id) = login("Ana"), login("Bo")
        mid = _create(client, host)["id"]
        _get_in_first(app.state.sessionmaker, Attendance(meeting_id=mid, user_id=guest_id))
        joined = client.post(f"/api/meetings/{mid}/join", json={}, headers=guest)
        assert joined.status_code == 200 and joined.json()["joined"] and joined.json()["attendee_count"] == 2


def test_two_first_sign_ins_at_once(tmp_path, settings):
    app = create_app(settings.model_copy(update={"database_url": f"sqlite:///{tmp_path / 'a.db'}"}))
    with TestClient(app) as client:
        _get_in_first(app.state.sessionmaker, User(telegram_id=-7, display_name="Ana"))
        r = client.post("/api/auth/dev", json={"name": "Ana", "telegram_id": -7})
        assert r.status_code == 200 and r.json()["user"]["display_name"] == "Ana"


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
    assert client.get("/api/config").json()["community_group"] is True
    h, _, _ = login("Host")
    assert _create(client, h, **body)["voice_link"] == expected


def test_no_voice_chat_when_no_community_group_is_set(client, login, settings):
    settings.group_url = ""
    assert client.get("/api/config").json()["community_group"] is False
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
