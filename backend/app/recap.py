"""The message the Telegram group gets after a public session: who took part and their total Zone 2 minutes.

Sent by the loop in app/reminders.py. Never one person's minutes, and never anything about heart rate.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import Meeting

# Time to finish up and close the app after the planned end.
GRACE = timedelta(minutes=10)
# Too late to be worth posting, for example after an outage.
STALE = timedelta(hours=3)
# Less than this was a look at the screen, not taking part.
MIN_TRACKED_S = 60
MAX_NAMES = 20


@dataclass(frozen=True)
class Recap:
    meeting_id: int
    text: str


def recap_due_at(m: Meeting) -> datetime:
    return m.starts_at + timedelta(minutes=m.duration_min) + GRACE


def recap_text(m: Meeting, live: dict[int, tuple[float, float]]) -> str | None:
    """None if fewer than two people took part: the total would be one person's own minutes.

    `live` holds seconds not saved yet, for people still in the room: user id -> (tracked, in Zone 2).
    """
    names, people, zone2_s = [], 0, 0.0
    for a in sorted(m.attendances, key=lambda a: a.id):
        unsaved_tracked, unsaved_zone2 = live.get(a.user_id, (0.0, 0.0))
        if a.tracked_seconds + unsaved_tracked < MIN_TRACKED_S:
            continue
        people += 1
        zone2_s += a.zone2_seconds + unsaved_zone2
        first_name = a.user.display_name.lstrip("@ ").split(" ")[0]  # no @: it would ping someone
        if a.user.name_in_recap and first_name and len(names) < MAX_NAMES:
            names.append(first_name)
    if people < 2:
        return None
    if not names:
        who = f"{people} people"
    else:
        others = people - len(names)
        *first, last = [*names, f"{others} more"] if others else names
        who = f"{', '.join(first)} and {last}" if first else last
    minutes = round(zone2_s / 60)
    total = f" and logged {minutes} Zone 2 minute{'' if minutes == 1 else 's'}" if minutes else ""
    return f"{m.title}\n\n{who} moved together{total}."
