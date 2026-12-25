"""Heart-rate consent and the safety self-check.

Heart rate is special-category health data under GDPR, so we process it only after an explicit opt-in.
Without consent the live room ignores BPM readings and the profile refuses heart-rate fields.
Withdrawing consent erases the heart-rate numbers we hold. Zone 2 minutes are kept: they are training
totals that the talk test produces too.
"""

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Attendance, User

# Bump when the consent text in web/src/consentText.ts changes in substance; users then consent again.
HR_CONSENT_VERSION = "2026-12-25"

# Profile fields that are heart-rate data and need consent to store.
HR_PROFILE_FIELDS = ("resting_hr", "max_hr", "zone2_low", "zone2_high")


def has_hr_consent(user: User) -> bool:
    return user.hr_consent_at is not None and user.hr_consent_version == HR_CONSENT_VERSION


def grant_hr_consent(user: User) -> None:
    user.hr_consent_at = utcnow()
    user.hr_consent_version = HR_CONSENT_VERSION


def withdraw_hr_consent(db: Session, user: User) -> None:
    """Stop heart-rate processing and erase the heart-rate numbers we store for this user."""
    user.hr_consent_at = None
    user.hr_consent_version = None
    user.share_bpm = False
    for field in HR_PROFILE_FIELDS:
        setattr(user, field, None)
    db.execute(update(Attendance).where(Attendance.user_id == user.id).values(avg_hr=None, samples=0))


def record_safety_check(user: User, needs_clearance: bool) -> None:
    user.safety_check_at = utcnow()
    user.easy_mode = needs_clearance
