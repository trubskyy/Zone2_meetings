import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select

from app.auth.tokens import decode_token
from app.consent import consented_profile, has_hr_consent, shares_hr
from app.db import utcnow
from app.live import OVERTIME, WARM_UP, LiveHub, LiveParticipant
from app.models import Attendance, Meeting, User
from app.zones import EFFORT_ZONES

router = APIRouter(tags=["live"])

# Close codes in the 4000 range are application-defined.
CLOSE_UNAUTHORIZED = 4401
CLOSE_NOT_JOINED = 4403
CLOSE_CANCELLED = 4410


@router.websocket("/meetings/{meeting_id}/live")
async def live(ws: WebSocket, meeting_id: int, token: str = ""):
    settings = ws.app.state.settings
    hub: LiveHub = ws.app.state.hub
    sessionmaker = ws.app.state.sessionmaker

    # Accept before closing so browsers see our 44xx code instead of a generic handshake failure (1006).
    await ws.accept()
    user_id = decode_token(token, settings)
    # DB calls are synchronous; on the event loop they would stall every live room.
    found = await run_in_threadpool(_load_participant, sessionmaker, meeting_id, user_id)
    if isinstance(found, int):
        await ws.close(code=found)
        return

    participant = await hub.connect(meeting_id, ws, found)
    try:
        # Between loading the participant and registering it with the hub, they may have withdrawn consent or
        # stopped sharing, or the host may have cancelled. Later changes go through the hub, so one more look
        # closes the gap.
        allowed, shares, cancelled = await run_in_threadpool(
            _look_again, sessionmaker, meeting_id, participant.user_id
        )
        # Only ever switch off here: the hub may have heard something newer meanwhile.
        if participant.hr_allowed and not allowed:
            participant.withdraw_hr()
        if not shares:
            participant.share_bpm = False
        if cancelled:
            await ws.send_json({"type": "cancelled"})
        await hub.broadcast(meeting_id)
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "hr" and not participant.hr_allowed:
                # No consent, no processing: the reading is dropped, not recorded.
                await ws.send_json({"type": "error", "detail": "heart-rate use is off; turn it on in your profile"})
                continue
            if kind == "hr" and isinstance(msg.get("bpm"), int) and 30 <= msg["bpm"] <= 230:
                participant.record(bpm=msg["bpm"])
            elif kind == "effort" and msg.get("level") in EFFORT_ZONES:
                participant.record(effort=msg["level"])
            else:
                await ws.send_json({"type": "error", "detail": "expected {type: hr, bpm} or {type: effort, level}"})
                continue
            await hub.broadcast(meeting_id)
    except (WebSocketDisconnect, ValueError):  # ValueError: client sent non-JSON
        pass
    finally:
        last = await hub.disconnect(meeting_id, ws, participant.user_id)
        if last is not None:
            try:
                await run_in_threadpool(_persist, sessionmaker, meeting_id, last)
            finally:
                hub.saved(last)
            await hub.broadcast(meeting_id)


def _load_participant(sessionmaker, meeting_id: int, user_id: int | None) -> LiveParticipant | int:
    """The participant, or the close code to reject the socket with."""
    with sessionmaker() as db:
        user = db.get(User, user_id) if user_id else None
        if user is None:
            return CLOSE_UNAUTHORIZED
        joined = db.scalar(
            select(Attendance.id).where(Attendance.meeting_id == meeting_id, Attendance.user_id == user.id)
        )
        if joined is None:
            return CLOSE_NOT_JOINED
        meeting = db.get(Meeting, meeting_id)
        if meeting.cancelled_at is not None:
            return CLOSE_CANCELLED
        now, clock = utcnow(), time.monotonic()
        return LiveParticipant(
            user_id=user.id,
            name=user.display_name,
            profile=consented_profile(user),
            share_bpm=shares_hr(user),
            hr_allowed=has_hr_consent(user),
            counts_from=clock + (meeting.starts_at - WARM_UP - now).total_seconds(),
            counts_until=clock + (meeting.ends_at + OVERTIME - now).total_seconds(),
        )


def _look_again(sessionmaker, meeting_id: int, user_id: int) -> tuple[bool, bool, bool]:
    """Whether we may use their heart rate, whether others may see the number, and whether the host cancelled."""
    with sessionmaker() as db:
        user = db.get(User, user_id)
        return has_hr_consent(user), shares_hr(user), db.get(Meeting, meeting_id).cancelled_at is not None


def _persist(sessionmaker, meeting_id: int, p: LiveParticipant) -> None:
    with sessionmaker() as db:
        # Locked: quick reconnects can run two of these at once, and both add to the same totals.
        att = db.scalar(
            select(Attendance)
            .where(Attendance.meeting_id == meeting_id, Attendance.user_id == p.user_id)
            .with_for_update()
        )
        if att is None:
            return
        # Checked again at save time, after taking the lock: consent may have been withdrawn mid-session,
        # and a late save must not bring back heart-rate data we just erased.
        if p.hr_samples and has_hr_consent(db.get(User, p.user_id)):
            prev_sum = (att.avg_hr or 0) * att.samples
            att.samples += p.hr_samples
            att.avg_hr = round((prev_sum + p.hr_sum) / att.samples, 1)
        att.tracked_seconds += p.tracked_s
        att.zone2_seconds += p.zone2_s
        att.left_at = utcnow()
        db.commit()
