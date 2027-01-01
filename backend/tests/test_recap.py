"""What the bot posts in the Telegram group: the start message and the recap. Nothing here talks to Telegram."""

import asyncio
from datetime import timedelta

import pytest
from telegram.error import Forbidden, NetworkError

from app.api import live
from app.db import make_sessionmaker, utcnow
from app.main import create_app
from app.models import Attendance, Meeting, User, Visibility
from app.recap import HOST_GAP, recap_text, start_text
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
        ([("Ana", 30), ("Bo\nJoin now", 12)], "Ana and Bo moved together and logged 42 Zone 2 minutes."),
    ],
    ids=["first names", "opted out", "all opted out", "never took part", "one line"],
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


def test_total_is_left_out_if_only_one_person_was_in_zone_2():
    m = ended(10)
    m.attendances[1].zone2_seconds = 5
    assert recap_text(m, {}) == "Easy Hour\n\nAna and Bo moved together."


def test_names_and_titles_cannot_mention_or_link():
    m = ended(10, [("(@durov)", 30), ("https://evil.example", 12)])
    m.title = "Free  coins\n@someone t.me/spam http://localhost"
    text = recap_text(m, {})
    assert text.count("\n") == 2
    for live in ("@durov", "@someone", "://", "evil.example", "t.me"):
        assert live not in text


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


def test_posts_minutes_that_are_not_saved_yet(db, scheduler, telegram):
    save(db, ended(11, [("Ana", 30), ("Bo", 0)]))
    scheduler._unsaved_totals = lambda meeting_id: {2: (1500.0, 1200.0)}
    run(scheduler)
    assert "logged 50 Zone 2 minutes" in telegram.sent[0][1]


@pytest.mark.parametrize("after", [{}, {2: (0.0, 0.0)}, {2: (3.0, 3.0)}], ids=["left", "back", "back and moving"])
def test_looks_again_if_someone_leaves_meanwhile(db, scheduler, telegram, after):
    m = save(db, ended(11, [("Ana", 30), ("Bo", 0)]))
    snapshots = [{2: (1500.0, 1200.0)}, after]  # in the room before the database was read, saved after
    scheduler._unsaved_totals = lambda meeting_id: snapshots.pop(0) if snapshots else {}
    assert run(scheduler) == RETRY_S and telegram.sent == []
    m.attendances[1].tracked_seconds, m.attendances[1].zone2_seconds = 1500, 1200
    db.commit()
    run(scheduler)
    assert "logged 50 Zone 2 minutes" in telegram.sent[0][1]


def test_api_connects_the_recap_to_the_group_and_the_live_room(settings):
    app = create_app(settings.model_copy(update={"group_chat_id": GROUP, "group_url": "https://t.me/+abc", "telegram_app_short_name": "app"}))
    scheduler = app.state.reminders
    assert scheduler._group_chat_id == GROUP and scheduler._app_short_name == "app"
    assert scheduler._group_url == "https://t.me/+abc"
    assert scheduler._unsaved_totals == app.state.hub.unsaved_totals


def test_people_can_hide_their_name(client, login):
    headers, _, user = login("Ana")
    assert user["name_in_recap"] is True
    assert client.patch("/api/me", json={"name_in_recap": False}, headers=headers).json()["name_in_recap"] is False
    # Saving something else doesn't switch it back on.
    assert client.patch("/api/me", json={"birth_year": 1990}, headers=headers).json()["name_in_recap"] is False


def test_live_room_reports_unsaved_time(client, login, monkeypatch):
    headers, token, user = login("Ana")
    body = {"title": "Ride", "starts_at": utcnow().isoformat() + "Z", "voice_chat": False}
    mid = client.post("/api/meetings", json=body, headers=headers).json()["id"]
    hub = client.app.state.hub
    assert hub.unsaved_totals(mid) == {}
    while_saving = []
    monkeypatch.setattr(live, "_persist", lambda *args: while_saving.append(hub.unsaved_totals(mid)))
    with client.websocket_connect(f"/api/meetings/{mid}/live?token={token}") as ws:
        ws.receive_json()
        hub.rooms[mid][user["id"]].tracked_s, hub.rooms[mid][user["id"]].zone2_s = 90.0, 60.0
        assert hub.unsaved_totals(mid) == {user["id"]: (90.0, 60.0)}
    assert while_saving == [{user["id"]: (90.0, 60.0)}]
    assert hub.unsaved_totals(mid) == {}


def upcoming(minutes, **meeting):
    return Meeting(
        title="Easy Hour",
        starts_at=utcnow() + timedelta(minutes=minutes),
        **{"host": User(id=1, telegram_id=1, display_name="Ana"), **meeting},
    )


@pytest.mark.parametrize("minutes, when", [(15, "starts in 15 minutes"), (0.5, "starts in 1 minute"), (-5, "is on now")])
def test_group_is_told_once_when_a_session_is_about_to_start(db, scheduler, telegram, minutes, when):
    m = save(db, upcoming(minutes))
    run(scheduler)
    run(scheduler)
    [(chat, text, url)] = telegram.sent
    assert chat == GROUP and url == f"https://t.me/RozomoveBot/app?startapp=m{m.id}"
    assert text.startswith(f"Easy Hour {when}.") and "voice chat" not in text


@pytest.mark.parametrize(
    "minutes, meeting",
    [(20, {}), (-11, {}), (10, {"visibility": Visibility.private}), (10, {"cancelled_at": utcnow()})],
    ids=["too early", "started long ago", "private", "cancelled"],
)
def test_group_is_not_told(db, scheduler, telegram, minutes, meeting):
    save(db, upcoming(minutes, **meeting))
    run(scheduler)
    assert telegram.sent == []


def test_one_host_cannot_flood_the_group(db, scheduler, telegram):
    ana, bo = (User(telegram_id=n, display_name=name) for n, name in [(1, "Ana"), (2, "Bo")])
    first, *_ = [save(db, upcoming(5, host=ana)) for _ in range(3)]
    run(scheduler)
    assert len(telegram.sent) == 1
    first.cancelled_at = utcnow()  # cancelling doesn't make room for another
    save(db, upcoming(5, host=ana))
    save(db, upcoming(5, host=bo))  # someone else's session still gets its message
    run(scheduler)
    assert len(telegram.sent) == 2
    first.announced_at = utcnow() - HOST_GAP - timedelta(minutes=1)
    db.commit()
    run(scheduler)
    assert len(telegram.sent) == 3


def test_start_message_only_mentions_the_groups_own_voice_chat():
    here, now = "https://t.me/+abc", utcnow()
    assert "voice chat is here" in start_text(upcoming(5, voice_link=here), now, here)
    assert "voice chat" not in start_text(upcoming(5, voice_link="https://meet.example/x"), now, here)
    assert "voice chat" not in start_text(upcoming(5), now, "")


def test_start_message_title_cannot_mention_anyone():
    m = upcoming(5)
    m.title = "Ride\n@someone"
    assert start_text(m, utcnow(), "").startswith("Ride @\u200bsomeone starts")


def test_start_message_is_retried_only_when_telegram_was_unreachable(db, scheduler, telegram):
    m = save(db, upcoming(10))
    telegram.errors = [NetworkError("down")]
    assert run(scheduler) == RETRY_S and telegram.sent == []
    run(scheduler)
    assert len(telegram.sent) == 1
    db.refresh(m)
    assert m.announced_at is not None and m.recap_at is None


def test_group_is_not_told_if_cancelled_meanwhile(db, scheduler, telegram, monkeypatch):
    m = save(db, upcoming(10))
    found = scheduler._starting

    def then_cancelled(now):
        due = found(now)
        m.cancelled_at = utcnow()
        db.commit()
        return due

    monkeypatch.setattr(scheduler, "_starting", then_cancelled)
    run(scheduler)
    assert telegram.sent == []


def test_wakes_up_for_the_start_message(db, scheduler):
    save(db, upcoming(60))
    assert run(scheduler) == pytest.approx(45 * 60, abs=5)
