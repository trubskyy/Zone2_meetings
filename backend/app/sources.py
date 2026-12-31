"""Where people came from: links carry a `src_<name>` payload, such as t.me/RozomoveBot/app?startapp=src_ig.

`python -m app.sources` prints sign-ups per source. Totals only, no names.
"""

import re
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import make_sessionmaker, utcnow
from app.models import Attendance, User

SOURCE_MAX = 32  # User.source column
_SOURCE = re.compile(rf"src_([a-z0-9_-]{{1,{SOURCE_MAX}}})", re.IGNORECASE | re.ASCII)


def source_from_start(start: str | None) -> str | None:
    """`src_ig` -> `ig`. Anything else, such as a session invite, is no source; it must never block a sign-in."""
    match = _SOURCE.fullmatch(start or "")
    return match[1].lower() if match else None


def sources_report(db: Session, now: datetime) -> str:
    took_part = select(Attendance.user_id).where(Attendance.tracked_seconds > 0)
    rows = db.execute(
        select(
            User.source,
            func.count(User.id),
            func.count(User.id).filter(User.created_at >= now - timedelta(days=7)),
            func.count(User.id).filter(User.id.in_(took_part)),
        )
        .where(or_(User.telegram_id > 0, User.email.is_not(None)))  # dev logins have negative ids
        .group_by(User.source)
        .order_by(func.count(User.id).desc(), User.source)
    ).all()
    lines = [f"{'source':<{SOURCE_MAX}} {'sign-ups':>8} {'last 7d':>8} {'took part':>9}"]
    lines += [f"{s or '(unknown)':<{SOURCE_MAX}} {total:>8} {week:>8} {active:>9}" for s, total, week, active in rows]
    return "\n".join(lines)


if __name__ == "__main__":
    with make_sessionmaker(get_settings().database_url)() as session:
        print(sources_report(session, utcnow()))
