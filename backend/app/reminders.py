"""Telegram reminders shortly before a session you joined.

Runs inside the API process, not the bot: the API knows when a session is created, so it can sleep until the
next reminder is due. Polling from the bot would keep Neon awake all month, beyond the free plan's compute hours.
"""

import asyncio
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import sessionmaker
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from app.db import utcnow
from app.models import Attendance, Meeting, User

log = logging.getLogger(__name__)

LEAD = timedelta(minutes=15)
RETRY_S = 30.0
# Look again now and then even if nothing is due, in case a session was added outside the API.
MAX_SLEEP_S = 6 * 3600.0


@dataclass(frozen=True)
class Reminder:
    attendance_id: int
    telegram_id: int
    meeting_id: int
    title: str
    starts_at: datetime
    hosts_voice_chat: bool


def reminder_text(r: Reminder, now: datetime) -> str:
    # Minutes left rather than a clock time: we don't know anyone's time zone.
    minutes = max(1, math.ceil((r.starts_at - now).total_seconds() / 60))
    text = f"{r.title} starts in {minutes} minute{'' if minutes == 1 else 's'}."
    if r.hosts_voice_chat:
        text += "\n\nYou're hosting, so please start the voice chat in the Telegram group."
    return text


def session_button(web_app_url: str, meeting_id: int) -> InlineKeyboardMarkup:
    # Same payload as invite links (App.tsx). No invite code: they have already joined.
    url = f"{web_app_url.rstrip('/')}/?start=m{meeting_id}"
    return InlineKeyboardMarkup([[InlineKeyboardButton("Open session", web_app=WebAppInfo(url=url))]])


class ReminderScheduler:
    def __init__(self, db: sessionmaker, token: str, web_app_url: str, make_bot: Callable[[str], Bot] = Bot):
        self._db = db
        self._token = token
        self._web_app_url = web_app_url
        self._make_bot = make_bot
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """A session was created, so the next reminder may be due sooner. Call on the event loop."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            # Cleared before looking, so a session created meanwhile triggers another look.
            self._wake.clear()
            try:
                delay = await self.send_due()
            except TelegramError as e:  # its message can contain the bot token
                log.warning("Reminders not sent, will retry: %s", type(e).__name__)
                delay = RETRY_S
            except Exception:
                log.exception("Reminders failed, will retry")
                delay = RETRY_S
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except TimeoutError:
                pass

    async def send_due(self) -> float:
        """Send what is due and return the seconds until the next look."""
        now = utcnow()
        due = await asyncio.to_thread(self._due, now)
        retry = False
        if due:
            async with self._make_bot(self._token) as bot:
                for r in due:
                    retry |= not await self._send(bot, r)
        return RETRY_S if retry else await asyncio.to_thread(self._next_delay, now)

    async def _send(self, bot: Bot, r: Reminder) -> bool:
        """False if it should be tried again."""
        # Claimed before sending, so a restart or an overlapping deploy can't send it twice.
        if not await asyncio.to_thread(self._claim, r.attendance_id):
            return True
        try:
            await bot.send_message(
                r.telegram_id, reminder_text(r, utcnow()), reply_markup=session_button(self._web_app_url, r.meeting_id)
            )
        except (Forbidden, BadRequest, TimedOut) as e:
            # Forbidden: they never allowed the bot to write, or blocked it. TimedOut: it may have arrived.
            log.warning("Reminder for attendance %s not delivered: %s", r.attendance_id, type(e).__name__)
        except (NetworkError, RetryAfter) as e:
            log.warning("Reminder for attendance %s will be retried: %s", r.attendance_id, type(e).__name__)
            await asyncio.to_thread(self._release, r.attendance_id)
            return False
        except TelegramError as e:
            log.warning("Reminder for attendance %s failed: %s", r.attendance_id, type(e).__name__)
        return True

    def _due(self, now: datetime) -> list[Reminder]:
        with self._db() as db:
            rows = db.execute(
                select(Attendance, Meeting, User.telegram_id)
                .join(Meeting, Attendance.meeting_id == Meeting.id)
                .join(User, Attendance.user_id == User.id)
                .where(
                    Meeting.starts_at > now,
                    Meeting.starts_at <= now + LEAD,
                    Attendance.reminded_at.is_(None),
                    User.telegram_id > 0,  # dev logins have negative ids
                )
                .order_by(Meeting.starts_at, Attendance.id)
            ).all()
            return [
                Reminder(a.id, telegram_id, m.id, m.title, m.starts_at, m.host_id == a.user_id and bool(m.voice_link))
                for a, m, telegram_id in rows
                # Whoever joins in the last 15 minutes already knows it's about to start.
                if a.joined_at <= m.starts_at - LEAD
            ]

    def _next_delay(self, looked_at: datetime) -> float:
        # From the time of the last look, so a session that became due while we were sending isn't skipped.
        with self._db() as db:
            starts_at = db.scalar(select(func.min(Meeting.starts_at)).where(Meeting.starts_at > looked_at + LEAD))
        if starts_at is None:
            return MAX_SLEEP_S
        return min(max((starts_at - LEAD - utcnow()).total_seconds(), 0.0), MAX_SLEEP_S)

    def _claim(self, attendance_id: int) -> bool:
        with self._db() as db:
            claimed = db.execute(
                update(Attendance)
                .where(Attendance.id == attendance_id, Attendance.reminded_at.is_(None))
                .values(reminded_at=utcnow())
            )
            db.commit()
            return claimed.rowcount == 1

    def _release(self, attendance_id: int) -> None:
        with self._db() as db:
            db.execute(update(Attendance).where(Attendance.id == attendance_id).values(reminded_at=None))
            db.commit()
