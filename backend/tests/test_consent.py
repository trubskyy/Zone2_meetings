"""Safety self-check, heart-rate consent and the outdoor notice (app/consent.py)."""

from app.api import live as live_api
from app.api.live import _persist
from app.consent import HR_CONSENT_VERSION, withdraw_hr_consent
from app.db import utcnow
from app.live import LiveParticipant
from app.models import Attendance, User
from tests.test_meetings import _create


def test_new_user_has_not_done_safety_or_consent(client, login):
    h, _, user = login("Ana")
    assert user["safety_check_at"] is None and user["easy_mode"] is False
    assert user["hr_consent"] is False and user["outdoor_notice_at"] is None


def test_confirming_age_is_stored_once(client, login):
    h, _, user = login("Ana")
    assert user["adult_confirmed_at"] is None
    first = client.post("/api/me/adult", headers=h).json()["adult_confirmed_at"]
    assert first.endswith("Z")
    assert client.post("/api/me/adult", headers=h).json()["adult_confirmed_at"] == first


def test_birth_year_must_be_an_adults(client, login):
    h = login("Ana")[0]
    assert client.patch("/api/me", json={"birth_year": utcnow().year - 18}, headers=h).status_code == 200
    r = client.patch("/api/me", json={"birth_year": utcnow().year - 17}, headers=h)
    assert r.status_code == 422 and "18 and over" in r.json()["detail"][0]["msg"]


def test_safety_check_stores_outcome_only(client, login):
    h, _, _ = login("Ana")
    me = client.post("/api/me/safety-check", json={"needs_clearance": True}, headers=h).json()
    assert me["easy_mode"] is True and me["safety_check_at"].endswith("Z")
    me = client.post("/api/me/safety-check", json={"needs_clearance": False}, headers=h).json()
    assert me["easy_mode"] is False
    # Answers are not accepted: only the outcome is part of the API.
    assert client.post("/api/me/safety-check", json={"answers": [True]}, headers=h).status_code == 422


def test_heart_rate_fields_need_consent(client, login, consent):
    h, _, _ = login("Ana")
    for body in ({"resting_hr": 50}, {"zone2_low": 120, "zone2_high": 140}, {"share_bpm": True}):
        assert client.patch("/api/me", json=body, headers=h).status_code == 403
    # Clearing them, and non-heart-rate fields, are always allowed.
    assert client.patch("/api/me", json={"resting_hr": None, "share_bpm": False, "birth_year": 1990}, headers=h).status_code == 200
    consent(h)
    assert client.patch("/api/me", json={"resting_hr": 50, "share_bpm": True}, headers=h).json()["resting_hr"] == 50


def test_live_room_drops_bpm_without_consent(client, login):
    h, token, _ = login("Ana")
    m = _create(client, h)
    with client.websocket_connect(f"/api/meetings/{m['id']}/live?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "hr", "bpm": 135})
        msg = ws.receive_json()
        assert msg["type"] == "error" and "heart-rate use is off" in msg["detail"]
        ws.send_json({"type": "effort", "level": "conversational"})
        assert ws.receive_json()["participants"][0]["zone"] == 2  # the talk test still works
    att = client.get(f"/api/meetings/{m['id']}/summary", headers=h).json()["attendees"][0]
    assert att["avg_hr"] is None


def test_withdrawing_consent_erases_heart_rate_data(client, login, consent):
    h, token, user = login("Ana")
    consent(h)
    client.patch("/api/me", json={"resting_hr": 50, "max_hr": 190, "zone2_low": 125, "zone2_high": 145, "share_bpm": True}, headers=h)
    m = _create(client, h)
    with client.websocket_connect(f"/api/meetings/{m['id']}/live?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "hr", "bpm": 135})
        ws.receive_json()
    sm = client.app.state.sessionmaker
    with sm() as db:
        assert db.query(Attendance).filter_by(user_id=user["id"]).one().avg_hr == 135

    me = client.put("/api/me/hr-consent", json={"granted": False}, headers=h).json()
    assert me["hr_consent"] is False and me["share_bpm"] is False
    assert all(me[f] is None for f in ("resting_hr", "max_hr", "zone2_low", "zone2_high"))
    with sm() as db:
        att = db.query(Attendance).filter_by(user_id=user["id"]).one()
        assert att.avg_hr is None and att.samples == 0
        assert att.tracked_seconds >= 0  # Zone 2 minutes and tracked time are kept
        u = db.get(User, user["id"])
        assert u.hr_consent_at is None and u.hr_consent_version is None


def test_consent_lapses_when_the_text_version_changes(client, login, consent):
    h, _, user = login("Ana")
    consent(h)
    with client.app.state.sessionmaker() as db:
        u = db.get(User, user["id"])
        assert u.hr_consent_version == HR_CONSENT_VERSION
        u.hr_consent_version = "2000-01-01"
        db.commit()
    me = client.get("/api/me", headers=h).json()
    assert me["hr_consent"] is False and me["hr_consent_lapsed"] is True  # the app asks again
    assert client.patch("/api/me", json={"resting_hr": 50}, headers=h).status_code == 403


def test_outdoor_notice_is_recorded_once(client, login):
    h, _, _ = login("Ana")
    first = client.post("/api/me/outdoor-notice", headers=h).json()["outdoor_notice_at"]
    assert first and client.post("/api/me/outdoor-notice", headers=h).json()["outdoor_notice_at"] == first


def test_withdrawing_consent_mid_session_stops_and_forgets_heart_rate(client, login, consent):
    h, token, user = login("Ana")
    consent(h)
    m = _create(client, h)
    with client.websocket_connect(f"/api/meetings/{m['id']}/live?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "hr", "bpm": 135})
        ws.receive_json()
        client.put("/api/me/hr-consent", json={"granted": False}, headers=h)
        me = ws.receive_json()["participants"][0]  # everyone's screen is updated right away
        assert me["bpm"] is None and me["zone"] is None
        ws.send_json({"type": "hr", "bpm": 135})
        assert "heart-rate use is off" in ws.receive_json()["detail"]
        # Opting in again must not bring back readings from before the withdrawal.
        consent(h)
    with client.app.state.sessionmaker() as db:
        att = db.query(Attendance).filter_by(user_id=user["id"]).one()
        assert att.avg_hr is None and att.samples == 0


def test_late_save_does_not_restore_erased_heart_rate(client, login):
    """A save already on its way when consent is withdrawn must not write the average back."""
    h, _, user = login("Ana")
    m = _create(client, h)
    p = LiveParticipant(user_id=user["id"], name="Ana", profile=None, share_bpm=False, hr_sum=135, hr_samples=1, zone2_s=60)
    _persist(client.app.state.sessionmaker, m["id"], p)
    with client.app.state.sessionmaker() as db:
        att = db.query(Attendance).filter_by(user_id=user["id"]).one()
        assert att.avg_hr is None and att.samples == 0 and att.zone2_seconds == 60


def test_heart_rate_stored_before_consent_existed_is_unused_and_erased_on_no(client, login):
    h, _, user = login("Ana")
    guest, _, _ = login("Guest")
    m = _create(client, h)
    client.post(f"/api/meetings/{m['id']}/join", json={}, headers=guest)
    default_zones = client.get("/api/me", headers=h).json()["zones"]
    with client.app.state.sessionmaker() as db:
        u = db.get(User, user["id"])
        u.resting_hr, u.max_hr, u.share_bpm = 50, 190, True
        db.query(Attendance).filter_by(user_id=user["id"]).one().avg_hr = 135
        db.commit()

    def avg_hr_seen_by(headers):
        attendees = client.get(f"/api/meetings/{m['id']}/summary", headers=headers).json()["attendees"]
        return next(a["avg_hr"] for a in attendees if a["user"]["id"] == user["id"])

    assert client.get("/api/me", headers=h).json()["zones"] == default_zones
    assert avg_hr_seen_by(guest) is None

    me = client.put("/api/me/hr-consent", json={"granted": False}, headers=h).json()
    assert me["resting_hr"] is None and me["share_bpm"] is False and me["hr_consent_lapsed"] is False
    assert avg_hr_seen_by(h) is None


def test_consent_withdrawn_while_connecting(client, login, consent, monkeypatch):
    h, token, user = login("Ana")
    consent(h)
    m = _create(client, h)
    real = live_api._load_participant

    def load_then_withdraw(sessionmaker, *args):
        stale = real(sessionmaker, *args)
        with sessionmaker() as db:
            withdraw_hr_consent(db, db.get(User, user["id"]))
            db.commit()
        return stale

    monkeypatch.setattr(live_api, "_load_participant", load_then_withdraw)
    with client.websocket_connect(f"/api/meetings/{m['id']}/live?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"type": "hr", "bpm": 135})
        assert "heart-rate use is off" in ws.receive_json()["detail"]
