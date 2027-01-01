import secrets
from datetime import timedelta

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.auth.tokens import current_user, get_settings_dep
from app.config import Settings
from app.consent import shares_hr
from app.db import get_db, utcnow
from app.models import MAX_DURATION_MIN, Attendance, Meeting, User, Visibility
from app.recap import MIN_S
from app.schemas import AttendanceOut, JoinIn, MeetingCreate, MeetingOut, MeetingSummary, UserPublic

router = APIRouter(prefix="/meetings", tags=["meetings"])


def meeting_out(m: Meeting, viewer: User) -> MeetingOut:
    return MeetingOut(
        id=m.id,
        title=m.title,
        topic=m.topic,
        category=m.category,
        host=UserPublic.model_validate(m.host),
        starts_at=m.starts_at,
        duration_min=m.duration_min,
        activity=m.activity,
        visibility=m.visibility,
        voice_link=m.voice_link,
        attendee_count=len(m.attendances),
        joined=any(a.user_id == viewer.id for a in m.attendances),
        cancelled=m.cancelled_at is not None,
        invite_code=m.invite_code if m.host_id == viewer.id else None,
    )


def _can_see(m: Meeting, user: User, invite_code: str | None = None) -> bool:
    return (
        m.visibility == Visibility.public
        or m.host_id == user.id
        or any(a.user_id == user.id for a in m.attendances)
        or (invite_code is not None and secrets.compare_digest(invite_code, m.invite_code or ""))
    )


def load_meeting(db: Session, meeting_id: int) -> Meeting:
    m = db.scalar(
        select(Meeting)
        .where(Meeting.id == meeting_id)
        .options(selectinload(Meeting.attendances).selectinload(Attendance.user), selectinload(Meeting.host))
    )
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "meeting not found")
    return m


@router.get("", response_model=list[MeetingOut])
def list_meetings(
    mine: bool = Query(False, description="Only meetings I host or joined"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    now = utcnow()
    joined_ids = select(Attendance.meeting_id).where(Attendance.user_id == user.id)
    q = (
        select(Meeting)
        .where(Meeting.starts_at >= now - timedelta(minutes=MAX_DURATION_MIN))
        .options(selectinload(Meeting.attendances), selectinload(Meeting.host))
        .order_by(Meeting.starts_at)
    )
    mine_clause = or_(Meeting.host_id == user.id, Meeting.id.in_(joined_ids))
    # A cancelled session stays visible to people who joined: the Telegram message may not have reached them.
    q = q.where(or_(Meeting.cancelled_at.is_(None), Meeting.id.in_(joined_ids)))
    q = q.where(mine_clause) if mine else q.where(or_(Meeting.visibility == Visibility.public, mine_clause))
    return [meeting_out(m, user) for m in db.scalars(q) if m.ends_at > now]


def _voice_link(body: MeetingCreate, group_url: str) -> str | None:
    if not body.voice_chat:
        return None
    if body.voice_link:
        return str(body.voice_link)
    # Never for a private session: anyone in the community group could walk in.
    return group_url or None if body.visibility == Visibility.public else None


@router.post("", response_model=MeetingOut, status_code=status.HTTP_201_CREATED)
def create_meeting(
    body: MeetingCreate,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    if body.starts_at + timedelta(minutes=body.duration_min) <= utcnow():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "This session would already be over. Check the date and time."
        )
    m = Meeting(
        title=body.title,
        topic=body.topic,
        category=body.category,
        host_id=user.id,
        starts_at=body.starts_at,
        duration_min=body.duration_min,
        activity=body.activity,
        visibility=body.visibility,
        voice_link=_voice_link(body, settings.group_url),
        invite_code=secrets.token_urlsafe(6) if body.visibility == Visibility.private else None,
    )
    m.attendances.append(Attendance(user_id=user.id))
    db.add(m)
    db.commit()
    request.app.state.upcoming.clear()
    # This endpoint runs in a worker thread; the scheduler belongs to the event loop.
    from_thread.run_sync(request.app.state.reminders.wake)
    return meeting_out(load_meeting(db, m.id), user)


@router.get("/{meeting_id}", response_model=MeetingOut)
def get_meeting(
    meeting_id: int,
    invite_code: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    m = load_meeting(db, meeting_id)
    if not _can_see(m, user, invite_code):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "meeting not found")
    return meeting_out(m, user)


@router.post("/{meeting_id}/join", response_model=MeetingOut)
def join_meeting(
    meeting_id: int,
    body: JoinIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    m = load_meeting(db, meeting_id)
    if not _can_see(m, user, body.invite_code):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "meeting not found")
    if m.cancelled_at is not None:
        raise HTTPException(status.HTTP_410_GONE, "This session was cancelled by its host.")
    if not any(a.user_id == user.id for a in m.attendances):
        if m.ends_at <= utcnow():
            raise HTTPException(status.HTTP_410_GONE, "This session has ended.")
        db.add(Attendance(meeting_id=meeting_id, user_id=user.id))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  # a double tap: they have just joined
        request.app.state.upcoming.clear()
        db.expire_all()
    return meeting_out(load_meeting(db, meeting_id), user)


@router.post("/{meeting_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
def leave_meeting(
    meeting_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    att = db.scalar(select(Attendance).where(Attendance.meeting_id == meeting_id, Attendance.user_id == user.id))
    if att is None:
        return
    if att.tracked_seconds == 0 or att.meeting.starts_at > utcnow():
        # Never took part, or only tried the live room early: give up the place, and the reminder with it.
        db.delete(att)
    else:
        att.left_at = utcnow()
    db.commit()
    request.app.state.upcoming.clear()


@router.post("/{meeting_id}/cancel", response_model=MeetingOut)
def cancel_meeting(
    meeting_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    m = load_meeting(db, meeting_id)
    if not _can_see(m, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "meeting not found")
    if m.host_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the host can cancel a session.")
    if m.cancelled_at is None:
        if m.starts_at <= utcnow():
            raise HTTPException(status.HTTP_409_CONFLICT, "This session has already started.")
        m.cancelled_at = utcnow()
        db.commit()
        request.app.state.upcoming.clear()
        # Tells everyone who joined on Telegram (app/reminders.py), and whoever is in the live room already.
        from_thread.run_sync(request.app.state.reminders.wake)
        from_thread.run(request.app.state.hub.announce_cancelled, m.id)
    return meeting_out(m, user)


@router.get("/{meeting_id}/summary", response_model=MeetingSummary)
def meeting_summary(meeting_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = load_meeting(db, meeting_id)
    if not _can_see(m, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "meeting not found")
    attendees = []
    for a in m.attendances:
        out = AttendanceOut.model_validate(a)
        if a.user_id != user.id:
            # Their minutes are theirs, and so is when they came and went; others see the total.
            # Average HR only if they opted in to sharing.
            out.joined_at = out.left_at = out.tracked_seconds = out.zone2_seconds = None
            if not shares_hr(a.user):
                out.avg_hr = None
        attendees.append(out)
    in_zone2 = [a for a in m.attendances if a.zone2_seconds >= MIN_S]
    # With fewer than two people in Zone 2, the total would be one person's own minutes. Same rule as the group recap.
    hide_total = len(in_zone2) < 2 and any(a.zone2_seconds > 0 and a.user_id != user.id for a in m.attendances)
    total = sum(a.zone2_seconds for a in m.attendances) / 60
    return MeetingSummary(
        meeting=meeting_out(m, user),
        attendees=attendees,
        people=sum(a.tracked_seconds > 0 for a in m.attendances),
        total_zone2_minutes=None if hide_total else round(total, 1),
    )
