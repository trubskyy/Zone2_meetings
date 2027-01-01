import enum
from datetime import datetime, timedelta

from sqlalchemy import BigInteger, ForeignKey, String, UniqueConstraint, false, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, utcnow


# The longest session a host can plan.
MAX_DURATION_MIN = 240


class Activity(enum.StrEnum):
    bike = "bike"
    treadmill = "treadmill"
    walk = "walk"
    run = "run"
    any = "any"


class Visibility(enum.StrEnum):
    public = "public"
    private = "private"


class Category(enum.StrEnum):
    """What a session's conversation is about. The web app's CATEGORY_LABEL has the names people see."""
    fitness = "fitness"
    triathlon = "triathlon"
    nutrition = "nutrition"
    politics = "politics"
    ai = "ai"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, index=True)
    # Lower case, and only ever set after a code sent there was typed in (app/login_codes.py).
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    username: Mapped[str | None] = mapped_column(String(64))
    photo_url: Mapped[str | None] = mapped_column(String(512))

    # Zone inputs; all optional; see app/zones.py for how defaults are derived.
    birth_year: Mapped[int | None]
    resting_hr: Mapped[int | None]
    max_hr: Mapped[int | None]
    zone2_low: Mapped[int | None]
    zone2_high: Mapped[int | None]
    share_bpm: Mapped[bool] = mapped_column(default=False)
    # Off: the group's session recap counts them without their name (app/recap.py).
    name_in_recap: Mapped[bool] = mapped_column(default=True, server_default=true())
    # The private Monday message about their own week (app/weekly.py), and when the last one was sent.
    weekly_message: Mapped[bool] = mapped_column(default=True, server_default=true())
    week_told_at: Mapped[datetime | None]

    # Safety and consent (see app/consent.py and docs/risks-and-safety.md).
    # When they confirmed they're 18 or older. Null for people from before we asked; the web app asks them once.
    adult_confirmed_at: Mapped[datetime | None]
    # The self-check answers never leave the device; only the outcome is stored.
    safety_check_at: Mapped[datetime | None]
    easy_mode: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Explicit opt-in to heart-rate processing (GDPR Art. 9). Null means heart rate is off.
    hr_consent_at: Mapped[datetime | None]
    hr_consent_version: Mapped[str | None] = mapped_column(String(16))
    outdoor_notice_at: Mapped[datetime | None]

    # The link's src_<name> at first sign-in, for example "ig" (app/sources.py). Never changed afterwards.
    source: Mapped[str | None] = mapped_column(String(32))

    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class LoginCode(Base):
    """A sign-in code sent by email. See app/login_codes.py for how long rows stay."""

    __tablename__ = "login_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    tries: Mapped[int] = mapped_column(default=0)
    used_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Meeting(Base):
    __tablename__ = "meetings"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(140))
    # The host's own words about the conversation; `category` is the topic picked from the list.
    topic: Mapped[str] = mapped_column(String(2000), default="")
    # A Category, or null for any topic. Plain text, so that a new one needs no migration.
    category: Mapped[str | None] = mapped_column(String(32))
    host_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime] = mapped_column(index=True)
    duration_min: Mapped[int] = mapped_column(default=45)
    activity: Mapped[Activity] = mapped_column(default=Activity.any)
    visibility: Mapped[Visibility] = mapped_column(default=Visibility.public)
    invite_code: Mapped[str | None] = mapped_column(String(32), index=True)
    # A Telegram group or voice chat, or any call link. We don't host audio.
    voice_link: Mapped[str | None] = mapped_column(String(512))
    # The host called it off. The row stays, so people who joined can be told and still see it.
    cancelled_at: Mapped[datetime | None]
    # Set when the group is told that it's about to start.
    announced_at: Mapped[datetime | None]
    # Set when the recap is posted in the group, or skipped.
    recap_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    host: Mapped[User] = relationship()
    attendances: Mapped[list["Attendance"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")

    @property
    def ends_at(self) -> datetime:
        """The planned end."""
        return self.starts_at + timedelta(minutes=self.duration_min)


class Attendance(Base):
    __tablename__ = "attendances"
    __table_args__ = (UniqueConstraint("meeting_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    joined_at: Mapped[datetime] = mapped_column(default=utcnow)
    left_at: Mapped[datetime | None]
    # Set when the Telegram reminder is sent (app/reminders.py), so nobody gets it twice.
    reminded_at: Mapped[datetime | None]
    # The same for the message that the session was cancelled.
    cancel_told_at: Mapped[datetime | None]

    # Aggregates only — raw HR samples are not persisted (see docs/risks-and-safety.md).
    samples: Mapped[int] = mapped_column(default=0)
    avg_hr: Mapped[float | None]
    tracked_seconds: Mapped[float] = mapped_column(default=0.0)
    zone2_seconds: Mapped[float] = mapped_column(default=0.0)

    meeting: Mapped[Meeting] = relationship(back_populates="attendances")
    user: Mapped[User] = relationship()
