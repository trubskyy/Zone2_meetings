"""What anyone can see without signing in: the upcoming public sessions on rozomove.com.

Only the theme, the time and how many people signed up. Never names, and never a title or a description: any member
can write those, and this ends up on our own website.
"""

import time
from collections import Counter
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db, utcnow
from app.models import MAX_DURATION_MIN, Attendance, Meeting, Visibility
from app.schemas import UpcomingSession

router = APIRouter(prefix="/public", tags=["public"])

AHEAD = timedelta(days=14)
# So that one member can't fill the website.
MAX_PER_HOST = 6
MAX_SESSIONS = 12
# Visitors share one answer for this long, which also lets the database sleep.
CACHE_S = 60


@router.get("/sessions", response_model=list[UpcomingSession])
def upcoming_sessions(request: Request, response: Response, db: Session = Depends(get_db)):
    # Any website may read this. The other routes stay limited to Z2_CORS_ORIGINS.
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Cache-Control"] = f"public, max-age={CACHE_S}"
    cached_at, sessions = getattr(request.app.state, "upcoming_sessions", (None, []))
    if cached_at is None or time.monotonic() - cached_at >= CACHE_S:
        sessions = _load(db)
        request.app.state.upcoming_sessions = (time.monotonic(), sessions)
    now = utcnow()
    return [s for s in sessions if s.starts_at + timedelta(minutes=s.duration_min) > now]


def _load(db: Session) -> list[UpcomingSession]:
    now = utcnow()
    signed_up = select(func.count(Attendance.id)).where(Attendance.meeting_id == Meeting.id).scalar_subquery()
    rows = db.execute(
        select(Meeting, signed_up)
        .where(
            Meeting.visibility == Visibility.public,
            Meeting.cancelled_at.is_(None),
            Meeting.starts_at > now - timedelta(minutes=MAX_DURATION_MIN),
            Meeting.starts_at <= now + AHEAD,
        )
        .order_by(Meeting.starts_at, Meeting.id)
    )
    sessions, per_host = [], Counter()
    for m, count in rows:
        if m.ends_at <= now or per_host[m.host_id] == MAX_PER_HOST:
            continue
        per_host[m.host_id] += 1
        sessions.append(
            UpcomingSession(
                id=m.id,
                category=m.category,
                starts_at=m.starts_at,
                duration_min=m.duration_min,
                activity=m.activity,
                signed_up=count,
            )
        )
        if len(sessions) == MAX_SESSIONS:
            break
    return sessions
