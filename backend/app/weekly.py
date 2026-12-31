"""Your own weeks: sessions, Zone 2 minutes and the streak, for the app and the private Monday message.

Weeks run Monday to Sunday in UTC, because we don't know anyone's time zone. The Monday message is sent by the
loop in app/reminders.py.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Attendance, Meeting, User
from app.recap import MIN_S

WEEK = timedelta(days=7)
SEND_AFTER = timedelta(hours=8)  # Monday 08:00 UTC
# After an outage, still worth sending until Monday 20:00 UTC.
STALE = timedelta(hours=12)


@dataclass(frozen=True)
class Week:
    streak: int  # weeks in a row with a session, up to this one
    sessions: int
    zone2_minutes: int


@dataclass(frozen=True)
class WeekMessage:
    user_id: int
    telegram_id: int
    send_at: datetime
    text: str


def week_start(at: datetime) -> datetime:
    return datetime.combine(at.date() - timedelta(days=at.weekday()), time.min)


def send_at(now: datetime) -> datetime:
    """When this week's message, about last week, is due. May be past or still ahead."""
    return week_start(now) + SEND_AFTER


def next_send_at(now: datetime) -> datetime:
    at = send_at(now)
    return at if at > now else at + WEEK


def week_of(start: datetime, attended: Iterable[tuple[datetime, float]]) -> Week:
    """The week beginning at `start`. `attended` holds (session start, seconds in Zone 2)."""
    attended = list(attended)
    active = {week_start(at) for at, _ in attended}
    streak, week = 0, start
    while week in active:
        streak += 1
        week -= WEEK
    this_week = [zone2_s for at, zone2_s in attended if week_start(at) == start]
    return Week(streak, len(this_week), round(sum(this_week) / 60))


def _attended(before: datetime):
    """Sessions people took part in, not only joined. The same rule as in the group recap."""
    return (
        select(Attendance.user_id, Meeting.starts_at, Attendance.zone2_seconds)
        .join(Meeting, Attendance.meeting_id == Meeting.id)
        .where(
            Attendance.tracked_seconds >= MIN_S,
            Meeting.cancelled_at.is_(None),
            Meeting.starts_at < before,
        )
    )


def progress(db: Session, user_id: int, now: datetime) -> Week:
    """This week so far. Until this week's first session, the streak is the one that last week ended with."""
    start = week_start(now)
    rows = db.execute(_attended(start + WEEK).where(Attendance.user_id == user_id)).all()
    attended = [(at, zone2_s) for _, at, zone2_s in rows]
    this_week = week_of(start, attended)
    if this_week.sessions:
        return this_week
    return Week(week_of(start - WEEK, attended).streak, 0, 0)


def weekly_text(w: Week) -> str:
    did = f"{w.sessions} session{'' if w.sessions == 1 else 's'}"
    if w.zone2_minutes:
        did += f" and {w.zone2_minutes} Zone 2 minute{'' if w.zone2_minutes == 1 else 's'}"
    if w.streak > 1:
        streak = f"That's {w.streak} weeks in a row."
    else:
        streak = "Join a session this week to make it 2 weeks in a row."
    return f"Your last week: {did}.\n{streak}\n\nYou can turn off this weekly message in your profile."


def messages_due(db: Session, now: datetime) -> list[WeekMessage]:
    at = send_at(now)
    if not at <= now < at + STALE:
        return []
    this_week = week_start(now)
    took_part = _attended(this_week).where(Meeting.starts_at >= this_week - WEEK)
    people = db.execute(
        select(User.id, User.telegram_id)
        .where(
            User.weekly_message,
            User.telegram_id > 0,  # dev logins have negative ids
            User.week_told_at.is_(None) | (User.week_told_at < at),
            User.id.in_(took_part.with_only_columns(Attendance.user_id)),
        )
        .order_by(User.id)
    ).all()
    if not people:
        return []
    attended: dict[int, list[tuple[datetime, float]]] = {user_id: [] for user_id, _ in people}
    for user_id, starts_at, zone2_s in db.execute(_attended(this_week).where(Attendance.user_id.in_(attended))):
        attended[user_id].append((starts_at, zone2_s))
    return [
        WeekMessage(user_id, telegram_id, at, weekly_text(week_of(this_week - WEEK, attended[user_id])))
        for user_id, telegram_id in people
    ]
