"""Six-digit codes that prove someone reads an email address. They are how people sign in without Telegram.

Only a keyed hash of a code is stored. Rows older than a day go when the next code is asked for. Limits: one code a minute and five an
hour per address, ten an hour per visitor, and a daily total just under the email service's free plan.
"""

import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models import LoginCode

TTL = timedelta(minutes=10)
MAX_TRIES = 5
COOLDOWN = timedelta(minutes=1)
PER_HOUR = 5
KEEP = timedelta(days=1)

# ASCII only: look-alike letters could otherwise pass for someone else's address.
_EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z][a-z0-9-]{1,62}")


class TooManyCodes(Exception):
    """Its message is shown to the person."""


def normalize_email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 254 or not _EMAIL.fullmatch(value):
        raise ValueError("That doesn't look like an email address.")
    return value


def _hash(email: str, code: str, secret: str) -> str:
    # Keyed, because a plain hash of six digits is guessed in an instant.
    return hmac.new(secret.encode(), f"login-code:{email}:{code}".encode(), hashlib.sha256).hexdigest()


def create_code(db: Session, email: str, secret: str, now: datetime, daily_limit: int) -> tuple[int, str]:
    """Store a new code and return its row id and the code. It replaces any earlier one for this address."""
    db.execute(delete(LoginCode).where(LoginCode.created_at < now - KEEP))
    last_hour = db.scalars(
        select(LoginCode.created_at)
        .where(LoginCode.email == email, LoginCode.created_at > now - timedelta(hours=1))
        .order_by(LoginCode.created_at.desc())
    ).all()
    if last_hour and last_hour[0] > now - COOLDOWN:
        raise TooManyCodes("We just sent you a code. Check your inbox, or try again in a minute.")
    if len(last_hour) >= PER_HOUR:
        raise TooManyCodes("That's a lot of codes. Please try again in an hour.")
    # The email service counts per UTC day.
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if db.scalar(select(func.count(LoginCode.id)).where(LoginCode.created_at >= today)) >= daily_limit:
        raise TooManyCodes("We can't send more emails today. Please sign in with Telegram, or try again tomorrow.")
    code = f"{secrets.randbelow(10**6):06}"
    row = LoginCode(email=email, code_hash=_hash(email, code, secret), created_at=now)
    db.add(row)
    db.commit()
    return row.id, code


def discard_code(db: Session, code_id: int) -> None:
    """The email wasn't sent, so it shouldn't count towards the limits."""
    db.execute(delete(LoginCode).where(LoginCode.id == code_id))
    db.commit()


def check_code(db: Session, email: str, code: str, secret: str, now: datetime) -> int | None:
    """The code's row id if it is right. Every call uses up a try, counted before comparing."""
    latest = db.scalar(
        select(LoginCode).where(LoginCode.email == email).order_by(LoginCode.id.desc()).limit(1)
    )
    if latest is None or latest.created_at <= now - TTL:
        return None
    counted = db.execute(
        update(LoginCode)
        .where(LoginCode.id == latest.id, LoginCode.used_at.is_(None), LoginCode.tries < MAX_TRIES)
        .values(tries=LoginCode.tries + 1)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    if counted.rowcount != 1 or not hmac.compare_digest(latest.code_hash, _hash(email, code, secret)):
        return None
    return latest.id


def give_back_try(db: Session, code_id: int) -> None:
    """The code was right, but we still need the person's name before using it."""
    db.execute(update(LoginCode).where(LoginCode.id == code_id).values(tries=LoginCode.tries - 1))
    db.commit()


def use_code(db: Session, code_id: int, now: datetime) -> bool:
    """False if someone else just used it. The caller commits, together with the sign-in itself."""
    used = db.execute(
        update(LoginCode)
        .where(LoginCode.id == code_id, LoginCode.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    return used.rowcount == 1


class VisitorLimit:
    """How often one visitor may ask for a code. In memory, so IP addresses are never stored."""

    def __init__(self, limit: int = 10, window_s: float = 3600.0):
        self._limit, self._window_s = limit, window_s
        self._seen: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, ip: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        key = _network(ip)
        with self._lock:
            since = now - self._window_s
            self._seen = {k: kept for k, ts in self._seen.items() if (kept := [t for t in ts if t > since])}
            times = self._seen.setdefault(key, [])
            if len(times) >= self._limit:
                return False
            times.append(now)
            return True


def _network(ip: str) -> str:
    """One home or phone usually has a whole IPv6 /64, so count that as one visitor."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(ipaddress.ip_network((address, 64), strict=False)) if address.version == 6 else ip
