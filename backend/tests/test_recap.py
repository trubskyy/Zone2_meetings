"""The recap in the Telegram group. Nothing here talks to Telegram."""

import asyncio
from datetime import timedelta

import pytest
from telegram.error import Forbidden, NetworkError

from app.db import make_sessionmaker, utcnow
from app.models import Attendance, Meeting, User, Visibility
from app.recap import recap_text
from app.reminders import MAX_SLEEP_S, RETRY_S, ReminderScheduler

GROUP = -100123


class FakeBot:
    username = "RozomoveBot"

    def __init__(self):
        self.sent, self.errors = [], []

    def __call__(self, token):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def send_message(self, chat_id, text, reply_markup, **kwargs):
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append((chat_id, text, reply_markup.inline_keyboard[0][0].url))


@pytest.fixture
def telegram():
    return FakeBot()


@pytest.fixture
def db(tmp_path):
    with make_sessionmaker(f"sqlite:///{tmp_path}/recap.db")() as session:
        yield session


@pytest.fixture
def scheduler(db, tmp_path, telegram):
    sessions = make_sessionmaker(f"sqlite:///{tmp_path}/recap.db")
    return ReminderScheduler(
        sessions, "1:x", "https://app.example", make_bot=telegram, group_chat_id=GROUP, app_short_name="app"
    )


def ended(minutes_ago, people=(("Ana Kovalenko", 30), ("Bo", 12)), **meeting):
    """A 45-minute session that ended `minutes_ago`; people are (name, Zone 2 minutes[, named in the recap])."""
    m = Meeting(title="Easy Hour", starts_at=utcnow() - timedelta(minutes=45 + minutes_ago), duration_min=45, **meeting)
    for i, (name, minutes, *named) in enumerate(people, start=1):
        user = User(id=i, telegram_id=i, display_name=name, name_in_recap=named[0] if named else True)
        m.attendances.append(Attendance(id=i, user=user, user_id=i, tracked_seconds=60 * minutes, zone2_seconds=60 * minutes))
    m.host = m.attendances[0].user
    return m


def save(db, m):
    db.add(m)
    db.commit()
    return m


def run(scheduler):
    return asyncio.run(scheduler.send_due())


@pytest.mark.parametrize(
    "people, expected",
    [
        ([("Ana Kovalenko", 30), ("Bo", 12)], "Ana and Bo moved together and logged 42 Zone 2 minutes."),
        ([("Ana", 30), ("Bo", 12, False), ("Cy", 1)], "Ana, Cy and 1 more moved together and logged 43 Zone 2 minutes."),
        ([("Ana", 30, False), ("Bo", 12, False)], "2 people moved together and logged 42 Zone 2 minutes."),
        ([("Ana", 30), ("Bo", 12), ("Cy", 0)], "Ana and Bo moved together and logged 42 Zone 2 minutes."),
        ([("@ana_k", 30), ("Bo", 12)], "ana_k and Bo moved together and logged 42 Zone 2 minutes."),
    ],
    ids=["first names", "opted out", "all opted out", "never took part", "no mentions"],
)
def test_recap_text(people, expected):
    assert recap_text(ended(10, people), {}) == f"Easy Hour\n\n{expected}"


def test_one_persons_minutes_are_never_posted():
    assert recap_text(ended(10, [("Ana", 30), ("Bo", 0)]), {}) is None


def test_long_lists_are_cut():
    text = recap_text(ended(10, [(f"P{i}", 1) for i in range(25)]), {})
    assert "P19 and 5 more moved" in text and "P20" not in text


def test_people_still_in_the_room_count():
    m = ended(10, [("Ana", 30), ("Bo", 0)])
    assert "Ana and Bo moved together and logged 50 Zone 2 minutes" in recap_text(m, {2: (1500.0, 1200.0)})


def test_time_outside_zone_2_is_not_counted_as_zone_2():
    m = ended(10)
    for a in m.attendances:
        a.zone2_seconds = 0
    assert recap_text(m, {}) == "Easy Hour\n\nAna and Bo moved together."


def test_posted_once_in_the_group(db, scheduler, telegram):
    save(db, ended(11))
    assert run(scheduler) == MAX_SLEEP_S
    run(scheduler)
    [(chat, text, url)] = telegram.sent
    assert chat == GROUP and "Ana and Bo" in text and url == "https://t.me/RozomoveBot/app"


@pytest.mark.parametrize(
    "minutes_ago, meeting",
    [(5, {}), (11, {"visibility": Visibility.private}), (11, {"cancelled_at": utcnow()}), (400, {})],
    ids=["people may still be finishing", "private", "cancelled", "too long ago"],
)
def test_not_posted(db, scheduler, telegram, minutes_ago, meeting):
    save(db, ended(minutes_ago, **meeting))
    run(scheduler)
    assert telegram.sent == []


def test_wakes_up_for_the_recap(db, scheduler):
    save(db, ended(-20))
    assert run(scheduler) == pytest.approx(30 * 60, abs=5)


def test_no_group_no_recap(db, scheduler, telegram):
    scheduler._group_chat_id = 0
    save(db, ended(11))
    assert run(scheduler) == MAX_SLEEP_S and telegram.sent == []


def test_retried_only_when_telegram_was_unreachable(db, scheduler, telegram):
    save(db, ended(11))
    telegram.errors = [NetworkError("down"), Forbidden("not a member")]
    assert run(scheduler) == RETRY_S
    assert run(scheduler) == MAX_SLEEP_S
    run(scheduler)
    assert telegram.sent == []


def test_people_can_hide_their_name(client, login):
    headers, _, user = login("Ana")
    assert user["name_in_recap"] is True
    assert client.patch("/api/me", json={"name_in_recap": False}, headers=headers).json()["name_in_recap"] is False
    # Saving something else doesn't switch it back on.
    assert client.patch("/api/me", json={"birth_year": 1990}, headers=headers).json()["name_in_recap"] is False


def test_live_room_reports_unsaved_time(client, login):
    headers, token, user = login("Ana")
    body = {"title": "Ride", "starts_at": utcnow().isoformat() + "Z", "voice_chat": False}
    mid = client.post("/api/meetings", json=body, headers=headers).json()["id"]
    hub = client.app.state.hub
    assert hub.unsaved_totals(mid) == {}
    with client.websocket_connect(f"/api/meetings/{mid}/live?token={token}") as ws:
        ws.receive_json()
        hub.rooms[mid][user["id"]].tracked_s, hub.rooms[mid][user["id"]].zone2_s = 90.0, 60.0
        assert hub.unsaved_totals(mid) == {user["id"]: (90.0, 60.0)}
