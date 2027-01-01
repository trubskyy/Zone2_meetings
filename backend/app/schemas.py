import re
from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, HttpUrl, PlainSerializer, StringConstraints, field_validator, model_validator

from app.db import utcnow
from app.login_codes import normalize_email
from app.models import MAX_DURATION_MIN, Activity, Category, Visibility


def _to_naive_utc(d: datetime) -> datetime:
    return d.astimezone(UTC).replace(tzinfo=None) if d.tzinfo else d


# Stored naive-UTC (see app.db.utcnow); always serialized with an explicit Z.
UtcDatetime = Annotated[
    datetime,
    AfterValidator(_to_naive_utc),
    PlainSerializer(lambda d: d.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z"), return_type=str),
]


# --- auth ---

class StartIn(BaseModel):
    # Payload of the link that opened the app (?startapp= or ?start=); see app/sources.py.
    start: str | None = None


class WebAppAuthIn(StartIn):
    init_data: str


class LoginWidgetAuthIn(StartIn):
    model_config = ConfigDict(extra="allow")
    id: int
    first_name: str = ""
    auth_date: int
    hash: str


class DevAuthIn(StartIn):
    name: str = Field(min_length=1, max_length=64)
    telegram_id: int | None = None


Email = Annotated[str, AfterValidator(normalize_email)]


class EmailCodeIn(BaseModel):
    email: Email


class EmailLoginIn(StartIn):
    email: Email
    code: str = Field(pattern=r"^[0-9]{6}$")
    # Asked for once the code is right, if they have no account yet.
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)] | None = None


class TokenOut(BaseModel):
    token: str
    user: "UserOut"


class EmailLoginOut(BaseModel):
    # The code is right, but they are new: ask for a name and send the same code again with it.
    needs_name: bool = False
    token: str | None = None
    user: "UserOut | None" = None


# --- users ---

class UserPublic(BaseModel):
    """What other people get about someone. Add only what a screen shows."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    display_name: str


class UserOut(UserPublic):
    username: str | None = None
    photo_url: str | None = None
    email: str | None = None
    on_telegram: bool = False  # reminders and other messages can only reach them there
    birth_year: int | None = None
    resting_hr: int | None = None
    max_hr: int | None = None
    zone2_low: int | None = None
    zone2_high: int | None = None
    share_bpm: bool = False
    name_in_recap: bool = True
    weekly_message: bool = True
    zones: dict | None = None
    adult_confirmed_at: UtcDatetime | None = None
    safety_check_at: UtcDatetime | None = None
    easy_mode: bool = False
    hr_consent: bool = False
    hr_consent_lapsed: bool = False  # opted in to an older text; ask again
    outdoor_notice_at: UtcDatetime | None = None


class ProgressOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    streak: int  # weeks in a row
    # This week so far.
    sessions: int
    zone2_minutes: int


class SafetyCheckIn(BaseModel):
    # The outcome only: true if any self-check answer was "yes". The answers themselves are not sent.
    needs_clearance: bool


class HrConsentIn(BaseModel):
    granted: bool


MIN_AGE = 18  # the web app's Onboarding.tsx asks for the same


class UserUpdate(BaseModel):
    # Only the fields that were sent are changed. The ones without None can't be cleared.
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)] = ""
    birth_year: int | None = Field(None, ge=1900)
    resting_hr: int | None = Field(None, ge=30, le=120)
    max_hr: int | None = Field(None, ge=100, le=230)
    zone2_low: int | None = Field(None, ge=60, le=200)
    zone2_high: int | None = Field(None, ge=60, le=210)
    share_bpm: bool = False
    name_in_recap: bool = True
    weekly_message: bool = True

    @field_validator("birth_year")
    @classmethod
    def _adults_only(cls, year: int | None) -> int | None:
        if year and year > utcnow().year - MIN_AGE:
            raise ValueError(f"Rozomove is for people aged {MIN_AGE} and over.")
        return year

    @model_validator(mode="after")
    def _zone2_order(self):
        if self.zone2_low and self.zone2_high and self.zone2_low >= self.zone2_high:
            raise ValueError("zone2_low must be below zone2_high")
        if self.resting_hr and self.max_hr and self.resting_hr >= self.max_hr:
            raise ValueError("resting_hr must be below max_hr")
        return self


# --- meetings ---

VOICE_LINK_MAX = 512  # Meeting.voice_link column; Postgres enforces it, SQLite doesn't.


# A public Telegram group: its name, or its t.me address without anything after it.
_GROUP_NAME = re.compile(r"(?:(?:https?://)?(?:www\.)?(?:t|telegram)\.me/|@)?([a-z][a-z0-9_]{3,31})/?", re.IGNORECASE)

# A link typed without https://. GROUP_PATTERN in the web app's MeetingForm.tsx accepts the same forms.
_BARE_LINK = re.compile(r"[^\s./:]+(?:\.[^\s./:]+)+/\S+")


def _expand_group_name(value: object) -> object:
    """Hosts may type just a group's name; ?videochat opens its voice chat directly. Other links stay as they are."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    if name := _GROUP_NAME.fullmatch(value):
        return f"https://t.me/{name[1]}?videochat"
    return f"https://{value}" if _BARE_LINK.fullmatch(value) else value


def _fits_column(url: HttpUrl) -> HttpUrl:
    # Check the normalized form: that's what we store, and it can be longer than the input.
    if len(str(url)) > VOICE_LINK_MAX:
        raise ValueError(f"link must be at most {VOICE_LINK_MAX} characters")
    return url


class MeetingCreate(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    topic: str = Field("", max_length=2000)
    category: Category | None = None
    starts_at: UtcDatetime
    duration_min: int = Field(45, ge=10, le=MAX_DURATION_MIN)
    activity: Activity = Activity.any
    visibility: Visibility = Visibility.public
    # Without a voice_link, a public session uses the community group (Z2_GROUP_URL).
    voice_chat: bool = True
    voice_link: Annotated[HttpUrl, BeforeValidator(_expand_group_name), AfterValidator(_fits_column)] | None = None


class MeetingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    topic: str
    category: Category | None = None
    host: UserPublic
    starts_at: UtcDatetime
    duration_min: int
    activity: Activity
    visibility: Visibility
    voice_link: str | None
    attendee_count: int = 0
    joined: bool = False
    cancelled: bool = False
    # Only returned to the host.
    invite_code: str | None = None


class UpcomingSession(BaseModel):
    """A public session as anyone sees it on the website. No names, and nothing a member wrote."""
    id: int
    category: Category | None
    starts_at: UtcDatetime
    duration_min: int
    activity: Activity
    signed_up: int  # the host too


class JoinIn(BaseModel):
    invite_code: str | None = None


class AttendanceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    user: UserPublic
    # Your own; null for everyone else, except avg_hr if they share their heart rate.
    joined_at: UtcDatetime | None
    left_at: UtcDatetime | None
    avg_hr: float | None
    tracked_seconds: float | None
    zone2_seconds: float | None


class MeetingSummary(BaseModel):
    meeting: MeetingOut
    attendees: list[AttendanceOut]
    people: int  # who took part, not everyone who joined
    total_zone2_minutes: float | None  # null if it would be one other person's own minutes


TokenOut.model_rebuild()
EmailLoginOut.model_rebuild()
