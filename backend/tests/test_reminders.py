"""Session reminders. Nothing here talks to Telegram."""

import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from telegram.error import Forbidden, InvalidToken, NetworkError, RetryAfter, TimedOut

from app import reminders
from app.db import make_sessionmaker, utcnow
from app.main import create_app
from app.models import Attendance, Meeting, User
from app.reminders import MAX_SLEEP_S, RETRY_S, Notice, ReminderScheduler, notice_text


class FakeBot:
    def __init__(self):
        self.sent = []
        self.errors = {}  # telegram_id -> errors to raise, in order

    def __call__(self, token):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def send_message(self, chat_id, text, reply_markup):
        if self.errors.get(chat_id):
            raise self.errors[chat_id].pop(0)
        self.sent.append((chat_id, text, reply_markup.inline_keyboard[0][0].web_app.url))


@pytest.fixture
def telegram():
    return FakeBot()


@pytest.fixture
def sessions(tmp_path):
    return make_sessionmaker(f"sqlite:///{tmp_path}/reminders.db")


@pytest.fixture
def db(sessions):
    with sessions() as session:
        yield session


@pytest.fixture
def scheduler(sessions, telegram):
    return ReminderScheduler(sessions, "1:x", "https://app.example/", make_bot=telegram)


def session_in(db, minutes, telegram_ids=(1,), joined_before=60, voice_link=None):
    """A session starting in `minutes`; the first person hosts. Everyone joined `joined_before` min before start."""
    starts_at = utcnow() + timedelta(minutes=minutes)
    users = [User(telegram_id=t, display_name=f"U{t}") for t in telegram_ids]
    m = Meeting(title="Easy Hour", host=users[0], starts_at=starts_at, voice_link=voice_link)
    m.attendances = [Attendance(user=u, joined_at=starts_at - timedelta(minutes=joined_before)) for u in users]
    db.add(m)
    db.commit()
    return m


def run(scheduler):
    return asyncio.run(scheduler.send_due())


def test_reminds_everyone_once_with_a_link_to_the_session(db, scheduler, telegram):
    m = session_in(db, 14.9, (1, 2), voice_link="https://t.me/+abc")
    run(scheduler)
    run(scheduler)
    url = f"https://app.example/?start=m{m.id}"
    host, guest = telegram.sent
    assert guest == (2, "Easy Hour starts in 15 minutes.", url)
    assert host[0] == 1 and host[1].startswith(guest[1]) and "start the voice chat" in host[1]


@pytest.mark.parametrize(
    "minutes, telegram_id, joined_before",
    [(16, 1, 60), (-1, 1, 60), (10, -1, 60), (10, 1, 12)],
    ids=["too early", "already started", "dev login", "joined at the last minute"],
)
def test_not_reminded(db, scheduler, telegram, minutes, telegram_id, joined_before):
    session_in(db, minutes, (telegram_id,), joined_before)
    run(scheduler)
    assert telegram.sent == []


def cancel(db, m):
    m.cancelled_at = utcnow()
    db.commit()


@pytest.mark.parametrize("minutes", [600, 10, -1])
def test_guests_are_told_once_when_a_session_is_cancelled(db, scheduler, telegram, minutes):
    m = session_in(db, minutes, (1, 2, -3), joined_before=1)
    cancel(db, m)
    assert run(scheduler) == MAX_SLEEP_S  # and doesn't wait for its reminder
    run(scheduler)
    [(who, text, url)] = telegram.sent
    assert who == 2 and url == "https://app.example/"
    assert text == f"Cancelled by the host: Easy Hour, {m.starts_at:%a %d %b %H:%M} UTC."


def test_cancellation_is_retried_and_reaches_people_already_reminded(db, scheduler, telegram):
    m = session_in(db, 10, (1, 2))
    run(scheduler)
    telegram.sent.clear()
    cancel(db, m)
    telegram.errors[2] = [NetworkError("down")]
    assert run(scheduler) == RETRY_S
    run(scheduler)
    assert [s[0] for s in telegram.sent] == [2] and "Cancelled" in telegram.sent[0][1]


def test_no_reminder_if_cancelled_while_sending(db, scheduler, telegram, monkeypatch):
    m = session_in(db, 10, (1, 2))
    send = telegram.send_message

    async def send_then_cancel(*args, **kwargs):
        await send(*args, **kwargs)
        if m.cancelled_at is None:
            cancel(db, m)

    monkeypatch.setattr(telegram, "send_message", send_then_cancel)
    run(scheduler)
    assert [s[0] for s in telegram.sent] == [1]
    run(scheduler)
    assert telegram.sent[1][0] == 2 and "Cancelled" in telegram.sent[1][1]


def test_says_the_minutes_really_left_after_a_restart(db, scheduler, telegram):
    session_in(db, 0.5)
    run(scheduler)
    assert telegram.sent[0][1] == "Easy Hour starts in 1 minute."


@pytest.mark.parametrize("error", [Forbidden("blocked"), TimedOut()])
def test_one_unreachable_person_does_not_stop_the_rest(db, scheduler, telegram, error):
    session_in(db, 10, (1, 2))
    telegram.errors[1] = [error]
    assert run(scheduler) == MAX_SLEEP_S
    run(scheduler)
    assert [s[0] for s in telegram.sent] == [2]


@pytest.mark.parametrize("error", [NetworkError("down"), RetryAfter(5)])
def test_retries_when_telegram_did_not_take_it(db, scheduler, telegram, error):
    session_in(db, 10, (1, 2))
    telegram.errors[1] = [error]
    assert run(scheduler) == RETRY_S
    run(scheduler)
    assert [s[0] for s in telegram.sent] == [2, 1]


def test_sleeps_until_the_next_reminder(db, scheduler):
    assert run(scheduler) == MAX_SLEEP_S
    session_in(db, 75)
    assert run(scheduler) == pytest.approx(3600, abs=5)


def test_session_that_becomes_due_while_sending_is_not_skipped(db, scheduler, telegram, monkeypatch):
    session_in(db, 14.9, (1,))
    session_in(db, 15.5, (2,))
    clock = [utcnow()]
    monkeypatch.setattr(reminders, "utcnow", lambda: clock[0])
    send = telegram.send_message

    async def slow_send(*args, **kwargs):
        await send(*args, **kwargs)
        clock[0] += timedelta(minutes=1)

    monkeypatch.setattr(telegram, "send_message", slow_send)
    assert run(scheduler) == 0
    run(scheduler)
    assert [s[0] for s in telegram.sent] == [1, 2]


def test_loop_wakes_for_a_new_session_and_survives_errors(scheduler, monkeypatch, caplog):
    monkeypatch.setattr(reminders, "RETRY_S", 0.01)
    monkeypatch.setattr(reminders.log, "disabled", False)  # Alembic's logging setup in test_deploy turns it off
    outcomes = [InvalidToken("The token `1:secret` was rejected"), RuntimeError("db down"), 3600.0, 3600.0]
    looks = []

    async def send_due():
        looks.append(1)
        outcome = outcomes[len(looks) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def until(n):
        while len(looks) < n:
            await asyncio.sleep(0.005)

    async def scenario():
        task = asyncio.create_task(scheduler.run())
        await asyncio.wait_for(until(3), 2)
        await asyncio.sleep(0.03)
        assert len(looks) == 3  # asleep until something is due
        scheduler.wake()
        await asyncio.wait_for(until(4), 2)
        task.cancel()

    monkeypatch.setattr(scheduler, "send_due", send_due)
    asyncio.run(scenario())
    assert "InvalidToken" in caplog.text and "secret" not in caplog.text


@pytest.mark.parametrize("dev_login, token, runs", [(False, "1:x", True), (True, "1:x", False), (False, "", False)])
def test_api_runs_reminders_only_in_production(settings, monkeypatch, dev_login, token, runs):
    started = []

    async def fake_run(self):
        started.append(1)
        await asyncio.Event().wait()

    monkeypatch.setattr(ReminderScheduler, "run", fake_run)
    with TestClient(create_app(settings.model_copy(update={"dev_login": dev_login, "telegram_bot_token": token}))) as c:
        c.get("/api/health")
    assert bool(started) == runs


def test_creating_a_session_wakes_the_scheduler(client, login, monkeypatch):
    woken = []
    monkeypatch.setattr(client.app.state.reminders, "wake", lambda: woken.append(1))
    headers, _, _ = login("Ana")
    starts_at = (utcnow() + timedelta(hours=1)).isoformat() + "Z"
    r = client.post("/api/meetings", json={"title": "Ride", "starts_at": starts_at, "voice_chat": False}, headers=headers)
    assert r.status_code == 201 and woken


def test_host_is_told_what_to_start():
    def text(link):
        return notice_text(Notice(1, 1, 1, "Ride", utcnow(), cancelled=False, host_voice_link=link), utcnow())

    assert "start the voice chat in the Telegram group" in text("https://t.me/+abc")
    assert "start the call" in text("https://meet.google.com/abc")
    assert "hosting" not in text(None)
