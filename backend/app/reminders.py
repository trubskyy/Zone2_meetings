"""Telegram messages about sessions you joined: a reminder shortly before, or that the host cancelled.
The same loop tells the group when a public session is about to start and posts its recap (app/recap.py), and sends
everyone their own week on Monday (app/weekly.py).

Runs inside the API process, not the bot: the API knows when a session is created, so it can sleep until the
next reminder is due. Polling from the bot would keep Neon awake all month, beyond the free plan's compute hours.
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.orm import aliased, selectinload, sessionmaker
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, WebAppInfo
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError, TimedOut

from app.db import utcnow
from app.links import app_link, session_link
from app.models import MAX_DURATION_MIN, Attendance, Meeting, User, Visibility
from app.recap import GRACE, HOST_GAP, LATE_START, STALE, Recap, recap_due_at, recap_text, start_text
from app.weekly import WeekMessage, messages_due, next_send_at

log = logging.getLogger(__name__)

LEAD = timedelta(minutes=15)
RETRY_S = 30.0
# Look again now and then even if nothing is due, in case a session was added outside the API.
MAX_SLEEP_S = 6 * 3600.0
# A recap can still be ahead of a session that started this long ago.
RECAP_REACH = timedelta(minutes=MAX_DURATION_MIN) + GRACE + STALE


@dataclass(frozen=True)
class Notice:
    attendance_id: int
    telegram_id: int
    meeting_id: int
    title: str
    starts_at: datetime
    cancelled: bool  # otherwise it's a reminder
    host_voice_link: str | None = None  # only for the host, who has to start the voice chat


def notice_text(n: Notice, now: datetime) -> str:
    if n.cancelled:
        # With the date, because weekly sessions share a title. UTC, because we don't know anyone's time zone.
        return f"Cancelled by the host: {n.title}, {n.starts_at:%a %d %b %H:%M} UTC."
    minutes = max(1, math.ceil((n.starts_at - now).total_seconds() / 60))
    text = f"{n.title} starts in {minutes} minute{'' if minutes == 1 else 's'}."
    if n.host_voice_link:
        where = "voice chat in the Telegram group" if n.host_voice_link.startswith("https://t.me/") else "call"
        text += f"\n\nYou're hosting, so please start the {where}."
    return text


def notice_button(web_app_url: str, n: Notice) -> InlineKeyboardMarkup:
    if n.cancelled:
        label, url = "See other sessions", web_app_url
    else:
        # Same payload as invite links (App.tsx). No invite code: they have already joined.
        label, url = "Open session", f"{web_app_url.rstrip('/')}/?start=m{n.meeting_id}"
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, web_app=WebAppInfo(url=url))]])


class ReminderScheduler:
    def __init__(
        self,
        db: sessionmaker,
        token: str,
        web_app_url: str,
        make_bot: Callable[[str], Bot] = Bot,
        *,
        group_chat_id: int = 0,
        group_url: str = "",
        app_short_name: str = "",
        unsaved_totals: Callable[[int], dict[int, tuple[float, float]]] = lambda meeting_id: {},
        weekly_messages: bool = False,
    ):
        self._db = db
        self._token = token
        self._web_app_url = web_app_url
        self._make_bot = make_bot
        self._group_chat_id = group_chat_id
        self._group_url = group_url
        self._app_short_name = app_short_name
        self._unsaved_totals = unsaved_totals
        self._weekly_messages = weekly_messages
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
        starting = await asyncio.to_thread(self._starting, now) if self._group_chat_id else []
        recaps, retry = await self._recaps(now) if self._group_chat_id else ([], False)
        weeks = await asyncio.to_thread(self._weeks_due, now) if self._weekly_messages else []
        if due or starting or recaps or weeks:
            async with self._make_bot(self._token) as bot:
                for n in due:
                    retry |= not await self._send(bot, n)
                for m in starting:
                    retry |= not await self._announce(bot, m)
                for r in recaps:
                    retry |= not await self._post_recap(bot, r)
                for w in weeks:
                    retry |= not await self._send_week(bot, w)
        return RETRY_S if retry else await asyncio.to_thread(self._next_delay, now)

    async def _send(self, bot: Bot, n: Notice) -> bool:
        """False if it should be tried again."""
        # Claimed before sending, so a restart or an overlapping deploy can't send it twice.
        if not await asyncio.to_thread(self._claim, n):
            return True
        sent = await self._deliver(
            f"Message for attendance {n.attendance_id}",
            bot.send_message(
                n.telegram_id, notice_text(n, utcnow()), reply_markup=notice_button(self._web_app_url, n)
            ),
        )
        if not sent:
            await asyncio.to_thread(self._release, n)
        return sent

    async def _announce(self, bot: Bot, m: Meeting) -> bool:
        button = InlineKeyboardButton("Open session", url=session_link(bot.username, self._app_short_name, m.id))
        text = start_text(m, utcnow(), self._group_url)
        return await self._post(bot, m.id, Meeting.announced_at, text, button)

    async def _post_recap(self, bot: Bot, r: Recap) -> bool:
        button = InlineKeyboardButton("Join the next one", url=app_link(bot.username, self._app_short_name))
        return await self._post(bot, r.meeting_id, Meeting.recap_at, r.text, button)

    async def _post(self, bot: Bot, meeting_id: int, column, text: str, button: InlineKeyboardButton) -> bool:
        """Post in the group, once per session and `column`. False if it should be tried again.

        The button has to be a plain link: Telegram rejects Mini App buttons in groups.
        """
        if not await asyncio.to_thread(self._mark, meeting_id, column, utcnow()):
            return True
        sent = await self._deliver(
            f"Group message ({column.key}) for session {meeting_id}",
            bot.send_message(
                self._group_chat_id,
                text,
                reply_markup=InlineKeyboardMarkup([[button]]),
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            ),
        )
        if not sent:
            await asyncio.to_thread(self._mark, meeting_id, column, None)
        return sent

    async def _send_week(self, bot: Bot, w: WeekMessage) -> bool:
        """False if it should be tried again."""
        if not await asyncio.to_thread(self._claim_week, w):
            return True
        button = InlineKeyboardButton("See sessions", web_app=WebAppInfo(url=self._web_app_url))
        sent = await self._deliver(
            f"Weekly message for user {w.user_id}",
            bot.send_message(w.telegram_id, w.text, reply_markup=InlineKeyboardMarkup([[button]])),
        )
        if not sent:
            await asyncio.to_thread(self._release_week, w)
        return sent

    @staticmethod
    async def _deliver(what: str, sending: Awaitable) -> bool:
        """False if Telegram didn't take it and it's worth trying again."""
        try:
            await sending
        except (Forbidden, BadRequest, TimedOut) as e:
            # Forbidden: they never allowed the bot to write, or blocked it. TimedOut: it may have arrived.
            log.warning("%s not delivered: %s", what, type(e).__name__)
        except (NetworkError, RetryAfter) as e:
            log.warning("%s will be retried: %s", what, type(e).__name__)
            return False
        except TelegramError as e:
            log.warning("%s failed: %s", what, type(e).__name__)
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
                    host_voice_link=m.voice_link if m.host_id == a.user_id else None,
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
            due = [starts_at - LEAD] if starts_at else []
            if self._group_chat_id:
                due += [at for m in db.scalars(self._without_recap(looked_at)) if (at := recap_due_at(m)) > looked_at]
        if self._weekly_messages:
            due.append(next_send_at(looked_at))
        if not due:
            return MAX_SLEEP_S
        return min(max((min(due) - utcnow()).total_seconds(), 0.0), MAX_SLEEP_S)

    def _starting(self, now: datetime) -> list[Meeting]:
        """Public sessions the group should hear about now. _next_delay wakes up for them with the reminders."""
        with self._db() as db:
            return list(
                db.scalars(
                    select(Meeting)
                    .where(
                        Meeting.visibility == Visibility.public,
                        Meeting.cancelled_at.is_(None),
                        Meeting.announced_at.is_(None),
                        _host_not_announced_since(now - HOST_GAP),
                        Meeting.starts_at > now - LATE_START,
                        Meeting.starts_at <= now + LEAD,
                    )
                    .order_by(Meeting.starts_at)
                )
            )

    @staticmethod
    def _without_recap(now: datetime):
        return select(Meeting).where(
            Meeting.visibility == Visibility.public,
            Meeting.cancelled_at.is_(None),
            Meeting.recap_at.is_(None),
            Meeting.starts_at > now - RECAP_REACH,
        )

    async def _recaps(self, now: datetime) -> tuple[list[Recap], bool]:
        """The recaps to post now, and whether to look again soon."""
        recaps, again = [], False
        for meeting_id in await asyncio.to_thread(self._recaps_due, now):
            unsaved_before = self._unsaved_totals(meeting_id)
            m = await asyncio.to_thread(self._with_people, meeting_id)
            unsaved = self._unsaved_totals(meeting_id)
            # Someone was saved while we were reading, so `m` may miss their minutes. Unsaved time only ever grows
            # otherwise, so this also catches people who are already back in the room.
            if any(unsaved.get(uid, (0.0, 0.0))[0] < tracked for uid, (tracked, _) in unsaved_before.items()):
                again = True
            elif text := recap_text(m, unsaved):
                recaps.append(Recap(m.id, text))
            else:
                await asyncio.to_thread(self._mark, m.id, Meeting.recap_at, utcnow())  # nothing to post; don't look again
        return recaps, again

    def _recaps_due(self, now: datetime) -> list[int]:
        with self._db() as db:
            meetings = db.scalars(
                self._without_recap(now).where(Meeting.starts_at < now).order_by(Meeting.starts_at)
            )
            return [m.id for m in meetings if now - STALE < recap_due_at(m) <= now]

    def _with_people(self, meeting_id: int) -> Meeting:
        people = selectinload(Meeting.attendances).selectinload(Attendance.user)
        with self._db() as db:
            return db.scalars(select(Meeting).where(Meeting.id == meeting_id).options(people)).one()

    def _mark(self, meeting_id: int, column, at: datetime | None) -> bool:
        """Claim a group message (True if it was free and the session is still on), or release it with None."""
        change = update(Meeting).where(Meeting.id == meeting_id).values({column: at})
        if at is not None:
            change = change.where(column.is_(None), Meeting.cancelled_at.is_(None))
            if column.key == Meeting.announced_at.key:
                # Again here, for several sessions by one host in the same look.
                change = change.where(_host_not_announced_since(at - HOST_GAP))
        with self._db() as db:
            changed = db.execute(change.execution_options(synchronize_session=False))
            db.commit()
            return changed.rowcount == 1

    def _weeks_due(self, now: datetime) -> list[WeekMessage]:
        with self._db() as db:
            return messages_due(db, now)

    def _claim_week(self, w: WeekMessage) -> bool:
        claim = update(User).where(
            User.id == w.user_id,
            User.weekly_message,  # they may have just turned it off
            or_(User.week_told_at.is_(None), User.week_told_at < w.send_at),
        )
        with self._db() as db:
            claimed = db.execute(claim.values(week_told_at=utcnow()).execution_options(synchronize_session=False))
            db.commit()
            return claimed.rowcount == 1

    def _release_week(self, w: WeekMessage) -> None:
        with self._db() as db:
            db.execute(update(User).where(User.id == w.user_id).values(week_told_at=None))
            db.commit()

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


def _host_not_announced_since(since: datetime):
    # Cancelled sessions count too, or cancelling and creating again would get round it.
    other = aliased(Meeting)
    return ~exists().where(other.host_id == Meeting.host_id, other.announced_at > since).correlate(Meeting)


def _sent_column(n: Notice):
    return Attendance.cancel_told_at if n.cancelled else Attendance.reminded_at
