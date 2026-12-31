"""Streaks and the private Monday message. Nothing here talks to Telegram."""

import asyncio
import time
from datetime import datetime, timedelta

import pytest
from telegram.error import Forbidden, NetworkError

from app import reminders
from app.api import live as live_api
from app.api import users
from app.db import make_sessionmaker, utcnow
from app.live import LiveParticipant
from app.main import create_app
from app.models import Attendance, Meeting, User
from app.reminders import MAX_SLEEP_S, RETRY_S, ReminderScheduler
from app.weekly import Week, progress, week_of, week_start, weekly_text
from app.zones import zone_profile

MONDAY = datetime(2027, 1, 18)
NINE = MONDAY + timedelta(hours=9)


class FakeBot:
    def __init__(self):
        self.sent, self.errors = [], []

    def __call__(self, token):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def send_message(self, chat_id, text, reply_markup):
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append((chat_id, text, reply_markup.inline_keyboard[0][0].web_app.url))


@pytest.fixture
def telegram():
    return FakeBot()


@pytest.fixture
def sessions(tmp_path):
    return make_sessionmaker(f"sqlite:///{tmp_path}/weekly.db")


@pytest.fixture
def db(sessions):
    with sessions() as session:
        yield session


@pytest.fixture
def run(sessions, telegram, monkeypatch):
    scheduler = ReminderScheduler(sessions, "1:x", "https://app.example", make_bot=telegram, weekly_messages=True)

    def _run(now=NINE):
        monkeypatch.setattr(reminders, "utcnow", lambda: now)
        return asyncio.run(scheduler.send_due())

    return _run


def person(db, telegram_id=1, days_ago=(3,), minutes=30, tracked_s=1800, **user):
    """Took part in one session on each of these days before MONDAY, at noon."""
    u = User(telegram_id=telegram_id, display_name=f"U{telegram_id}", **user)
    db.add(u)
    for days in days_ago:
        attend(db, u, MONDAY - timedelta(days=days, hours=-12), minutes, tracked_s)
    db.commit()
    return u


def attend(db, u, starts_at, minutes=30, tracked_s=1800, **meeting):
    m = Meeting(title="Easy Hour", host=u, starts_at=starts_at, recap_at=starts_at, **meeting)
    m.attendances = [Attendance(user=u, tracked_seconds=tracked_s, zone2_seconds=60 * minutes)]
    db.add(m)
    db.commit()


def test_weeks_run_monday_to_sunday():
    assert week_start(MONDAY) == MONDAY
    assert week_start(MONDAY + timedelta(days=6, hours=23, minutes=59)) == MONDAY
    assert week_start(MONDAY - timedelta(seconds=1)) == MONDAY - timedelta(days=7)


@pytest.mark.parametrize(
    "days_ago, streak",
    [([], 0), ([3], 1), ([3, 4], 1), ([1, 8, 21], 3), ([3, 17], 1), ([8], 0)],
    ids=["none", "one", "twice in a week", "three weeks", "a gap", "not last week"],
)
def test_streak(days_ago, streak):
    attended = [(MONDAY - timedelta(days=d), 60.0) for d in days_ago]
    assert week_of(MONDAY - timedelta(days=7), attended).streak == streak


@pytest.mark.parametrize(
    "week, expected",
    [
        (Week(1, 1, 1), "1 session and 1 Zone 2 minute.\nJoin a session this week to make it 2 weeks in a row."),
        (Week(4, 3, 95), "3 sessions and 95 Zone 2 minutes.\nThat's 4 weeks in a row."),
        (Week(2, 2, 0), "2 sessions.\nThat's 2 weeks in a row."),
    ],
)
def test_text(week, expected):
    assert weekly_text(week).startswith(f"Your last week: {expected}\n\n")


def test_progress_keeps_last_weeks_streak_until_this_weeks_first_session(db):
    u = person(db, days_ago=(3, 10))
    person(db, telegram_id=2, days_ago=(17,))  # someone else's weeks don't count
    assert progress(db, u.id, NINE) == Week(2, 0, 0)
    attend(db, u, MONDAY + timedelta(hours=7), minutes=20)
    assert progress(db, u.id, NINE) == Week(3, 1, 20)
    assert progress(db, u.id, NINE + timedelta(days=14)) == Week(0, 0, 0)


def test_time_counts_from_ten_minutes_before_the_start():
    p = LiveParticipant(1, "Ana", profile=None, share_bpm=False, counts_from=100.0)
    for now in (80, 90, 104, 110):
        p.record(effort="conversational", now=now)
    assert p.zone == 2 and p.tracked_s == p.zone2_s == 10


def test_early_heart_rate_shows_the_zone_but_is_not_kept():
    p = LiveParticipant(1, "Ana", profile=zone_profile(), share_bpm=False, hr_allowed=True, counts_from=100.0)
    p.record(bpm=140, now=90)
    assert p.zone and p.hr_samples == 0
    p.record(bpm=140, now=101)
    assert p.hr_samples == 1


@pytest.mark.parametrize("starts_in, seconds", [(60, 0), (9, 12), (-5, 12)], ids=["early", "warming up", "started"])
def test_trying_the_room_early_is_not_taking_part(client, login, starts_in, seconds):
    headers, _, ana = login("Ana")
    body = {"title": "Ride", "starts_at": (utcnow() + timedelta(minutes=starts_in)).isoformat() + "Z"}
    mid = client.post("/api/meetings", json=body, headers=headers).json()["id"]
    p = live_api._load_participant(client.app.state.sessionmaker, mid, ana["id"])
    now = time.monotonic()
    p.record(effort="conversational", now=now)
    p.record(effort="conversational", now=now + 12)
    assert p.tracked_s == pytest.approx(seconds)


def test_joining_without_taking_part_does_not_count(db):
    u = person(db, tracked_s=59)
    attend(db, u, MONDAY - timedelta(days=2), cancelled_at=MONDAY)
    assert progress(db, u.id, NINE) == Week(0, 0, 0)


def test_everyone_gets_only_their_own_week_once(db, run, telegram):
    person(db, 1, days_ago=(3, 2, 10), minutes=30)
    person(db, 2, days_ago=(3,), minutes=12)
    assert run() == MAX_SLEEP_S
    run(NINE + timedelta(hours=5))
    [(ana, ana_text, url), (bo, bo_text, _)] = telegram.sent
    assert (ana, bo, url) == (1, 2, "https://app.example")
    assert "2 sessions and 60 Zone 2 minutes" in ana_text and "2 weeks in a row" in ana_text
    assert "1 session and 12 Zone 2 minutes" in bo_text


def test_a_session_on_monday_morning_belongs_to_the_next_message(db, run, telegram):
    u = person(db)
    attend(db, u, MONDAY + timedelta(hours=1), minutes=5)
    run()
    assert "1 session and 30 Zone 2 minutes.\nJoin a session" in telegram.sent[0][1]
    run(NINE + timedelta(days=7))
    assert "1 session and 5 Zone 2 minutes.\nThat's 2 weeks in a row" in telegram.sent[1][1]


@pytest.mark.parametrize(
    "who, now",
    [
        ({"weekly_message": False}, NINE),
        ({"telegram_id": -1}, NINE),
        ({"days_ago": (8,)}, NINE),
        ({"tracked_s": 59}, NINE),
        ({}, MONDAY + timedelta(hours=7, minutes=59)),
        ({}, MONDAY + timedelta(hours=20)),
    ],
    ids=["turned off", "dev login", "no session last week", "only looked in", "too early", "too late"],
)
def test_not_sent(db, run, telegram, who, now):
    person(db, **who)
    run(now)
    assert telegram.sent == []


def test_wakes_up_on_monday_morning(run):
    assert run(MONDAY + timedelta(hours=5)) == 3 * 3600
    assert run(MONDAY - timedelta(hours=1)) == MAX_SLEEP_S
    assert run(MONDAY + timedelta(days=7, hours=7)) == 3600


def test_retried_only_when_telegram_was_unreachable(db, run, telegram):
    person(db)
    telegram.errors = [NetworkError("down"), Forbidden("blocked")]
    assert run() == RETRY_S
    assert run() == MAX_SLEEP_S
    run()
    assert telegram.sent == [] and telegram.errors == []


def test_not_sent_if_turned_off_while_others_are_being_sent(db, run, telegram, monkeypatch):
    person(db, 1)
    second = person(db, 2)
    send = telegram.send_message

    async def send_then_turn_off(*args, **kwargs):
        await send(*args, **kwargs)
        second.weekly_message = False
        db.commit()

    monkeypatch.setattr(telegram, "send_message", send_then_turn_off)
    run()
    assert [s[0] for s in telegram.sent] == [1]


def test_api_turns_weekly_messages_on(settings):
    assert create_app(settings).state.reminders._weekly_messages is True


def test_people_can_turn_the_message_off(client, login):
    headers, _, user = login("Ana")
    assert user["weekly_message"] is True
    assert client.patch("/api/me", json={"weekly_message": False}, headers=headers).json()["weekly_message"] is False
    assert client.patch("/api/me", json={"birth_year": 1990}, headers=headers).json()["weekly_message"] is False


def test_progress_is_only_your_own(client, login, monkeypatch):
    monkeypatch.setattr(users, "utcnow", lambda: NINE)
    headers, _, ana = login("Ana")
    other, _, _ = login("Bo")
    with client.app.state.sessionmaker() as db:
        attend(db, db.get(User, ana["id"]), MONDAY + timedelta(hours=7), minutes=20)
    assert client.get("/api/me/progress", headers=headers).json() == {"streak": 1, "sessions": 1, "zone2_minutes": 20}
    assert client.get("/api/me/progress", headers=other).json() == {"streak": 0, "sessions": 0, "zone2_minutes": 0}
    assert client.get("/api/me/progress").status_code == 401
