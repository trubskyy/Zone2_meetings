from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.tokens import current_user
from app.consent import (
    HR_PROFILE_FIELDS,
    consented_profile,
    grant_hr_consent,
    has_hr_consent,
    hr_consent_lapsed,
    record_safety_check,
    shares_hr,
    withdraw_hr_consent,
)
from app.db import get_db, utcnow
from app.models import User
from app.schemas import HrConsentIn, ProgressOut, SafetyCheckIn, UserOut, UserUpdate
from app.weekly import progress

router = APIRouter(tags=["users"])


def user_out(user: User) -> UserOut:
    out = UserOut.model_validate(user)
    out.on_telegram = user.telegram_id is not None
    out.zones = consented_profile(user).as_dict()
    out.hr_consent = has_hr_consent(user)
    out.hr_consent_lapsed = hr_consent_lapsed(user)
    return out


def _save(db: Session, user: User) -> UserOut:
    db.add(user)
    db.commit()
    db.refresh(user)
    return user_out(user)


@router.get("/me", response_model=UserOut)
def get_me(user: User = Depends(current_user)):
    return user_out(user)


@router.get("/me/progress", response_model=ProgressOut)
def my_progress(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return progress(db, user.id, utcnow())


@router.patch("/me", response_model=UserOut)
def update_me(
    body: UserUpdate, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    changes = body.model_dump(exclude_unset=True)
    adds_hr_data = any(changes.get(f) is not None for f in HR_PROFILE_FIELDS) or changes.get("share_bpm") is True
    if adds_hr_data and not has_hr_consent(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Turn on heart-rate use before saving heart-rate numbers.")
    for key, value in changes.items():
        setattr(user, key, value)
    out = _save(db, user)
    if "share_bpm" in changes:
        from_thread.run(request.app.state.hub.set_share_bpm, user.id, shares_hr(user))
    return out


@router.post("/me/adult", response_model=UserOut)
def confirm_adult(user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.adult_confirmed_at = user.adult_confirmed_at or utcnow()
    return _save(db, user)


@router.post("/me/safety-check", response_model=UserOut)
def safety_check(body: SafetyCheckIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    record_safety_check(user, body.needs_clearance)
    return _save(db, user)


@router.put("/me/hr-consent", response_model=UserOut)
def hr_consent(
    body: HrConsentIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    if body.granted:
        grant_hr_consent(user)
    else:
        withdraw_hr_consent(db, user)
    out = _save(db, user)
    if not body.granted:
        # Also stop any live session. This endpoint runs in a worker thread; the hub belongs to the event loop.
        from_thread.run(request.app.state.hub.withdraw_hr, user.id)
    return out


@router.post("/me/outdoor-notice", response_model=UserOut)
def outdoor_notice_seen(user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.outdoor_notice_at = user.outdoor_notice_at or utcnow()
    return _save(db, user)
