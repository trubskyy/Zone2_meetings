"""Telegram messages about sessions you joined: a reminder shortly before, or that the host cancelled.

Runs inside the API process, not the bot: the API knows when a session is created, so it can sleep until the
next reminder is due. Polling from the bot would keep Neon awake all month, beyond the free plan's compute hours.
"""

import asyncio
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, update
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
class Notice:
    attendance_id: int
    telegram_id: int
    meeting_id: int
    title: str
    starts_at: datetime
    cancelled: bool  # otherwise it's a reminder
    hosts_voice_chat: bool = False


def notice_text(n: Notice, now: datetime) -> str:
    if n.cancelled:
        # With the date, because weekly sessions share a title. UTC, because we don't know anyone's time zone.
        return f"Cancelled by the host: {n.title}, {n.starts_at:%a %d %b %H:%M} UTC."
    minutes = max(1, math.ceil((n.starts_at - now).total_seconds() / 60))
    text = f"{n.title} starts in {minutes} minute{'' if minutes == 1 else 's'}."
    if n.hosts_voice_chat:
        text += "\n\nYou're hosting, so please start the voice chat in the Telegram group."
    return text


def notice_button(web_app_url: str, n: Notice) -> InlineKeyboardMarkup:
    if n.cancelled:
        label, url = "See other sessions", web_app_url
    else:
        # Same payload as invite links (App.tsx). No invite code: they have already joined.
        label, url = "Open session", f"{web_app_url.rstrip('/')}/?start=m{n.meeting_id}"
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, web_app=WebAppInfo(url=url))]])


class ReminderScheduler:
    def __init__(self, db: sessionmaker, token: str, web_app_url: str, make_bot: Callable[[str], Bot] = Bot):
        self._db = db
        self._token = token
        self._web_app_url = web_app_url
        self._make_bot = make_bot
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """A session was created or cancelled, so something may be due sooner. Call on the event loop."""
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
                for n in due:
                    retry |= not await self._send(bot, n)
        return RETRY_S if retry else await asyncio.to_thread(self._next_delay, now)

    async def _send(self, bot: Bot, n: Notice) -> bool:
        """False if it should be tried again."""
        # Claimed before sending, so a restart or an overlapping deploy can't send it twice.
        if not await asyncio.to_thread(self._claim, n):
            return True
        try:
            await bot.send_message(
                n.telegram_id, notice_text(n, utcnow()), reply_markup=notice_button(self._web_app_url, n)
            )
        except (Forbidden, BadRequest, TimedOut) as e:
            # Forbidden: they never allowed the bot to write, or blocked it. TimedOut: it may have arrived.
            log.warning("Message for attendance %s not delivered: %s", n.attendance_id, type(e).__name__)
        except (NetworkError, RetryAfter) as e:
            log.warning("Message for attendance %s will be retried: %s", n.attendance_id, type(e).__name__)
            await asyncio.to_thread(self._release, n)
            return False
        except TelegramError as e:
            log.warning("Message for attendance %s failed: %s", n.attendance_id, type(e).__name__)
        return True

    def _due(self, now: datetime) -> list[Notice]:
        with self._db() as db:
            rows = db.execute(
                select(Attendance, Meeting, User.telegram_id)
                .join(Meeting, Attendance.meeting_id == Meeting.id)
                .join(User, Attendance.user_id == User.id)
                .where(
                    User.telegram_id > 0,  # dev logins have negative ids
                    or_(
                        and_(
                            Meeting.cancelled_at.is_(None),
                            Meeting.starts_at > now,
                            Meeting.starts_at <= now + LEAD,
                            Attendance.reminded_at.is_(None),
                        ),
                        and_(
                            Meeting.cancelled_at.is_not(None),
                            # Cancelled at the last moment: still worth saying shortly after the start.
                            Meeting.starts_at > now - LEAD,
                            Attendance.cancel_told_at.is_(None),
                            Attendance.user_id != Meeting.host_id,
                        ),
                    ),
                )
                .order_by(Meeting.starts_at, Attendance.id)
            ).all()
            return [
                Notice(
                    a.id,
                    telegram_id,
                    m.id,
                    m.title,
                    m.starts_at,
                    cancelled=m.cancelled_at is not None,
                    hosts_voice_chat=m.host_id == a.user_id and bool(m.voice_link),
                )
                for a, m, telegram_id in rows
                # Whoever joins in the last 15 minutes already knows it's about to start.
                if m.cancelled_at is not None or a.joined_at <= m.starts_at - LEAD
            ]

    def _next_delay(self, looked_at: datetime) -> float:
        # From the time of the last look, so a session that became due while we were sending isn't skipped.
        with self._db() as db:
            starts_at = db.scalar(
                select(func.min(Meeting.starts_at)).where(
                    Meeting.starts_at > looked_at + LEAD, Meeting.cancelled_at.is_(None)
                )
            )
        if starts_at is None:
            return MAX_SLEEP_S
        return min(max((starts_at - LEAD - utcnow()).total_seconds(), 0.0), MAX_SLEEP_S)

    def _claim(self, n: Notice) -> bool:
        column = _sent_column(n)
        claim = update(Attendance).where(Attendance.id == n.attendance_id, column.is_(None))
        if not n.cancelled:
            # The host may have cancelled while earlier reminders were being sent.
            active = select(Meeting.id).where(Meeting.cancelled_at.is_(None))
            claim = claim.where(Attendance.meeting_id.in_(active))
        with self._db() as db:
            claimed = db.execute(claim.values({column: utcnow()}).execution_options(synchronize_session=False))
            db.commit()
            return claimed.rowcount == 1

    def _release(self, n: Notice) -> None:
        with self._db() as db:
            db.execute(update(Attendance).where(Attendance.id == n.attendance_id).values({_sent_column(n): None}))
            db.commit()


def _sent_column(n: Notice):
    return Attendance.cancel_told_at if n.cancelled else Attendance.reminded_at
