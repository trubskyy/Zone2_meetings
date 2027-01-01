"""What the Telegram group is told about a public session: that it's about to start, and afterwards a recap of who
took part and their total Zone 2 minutes.

Sent by the loop in app/reminders.py. Never one person's minutes, and never anything about heart rate.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import Meeting

# Still worth telling the group about a session that started this long ago.
LATE_START = timedelta(minutes=10)
# One start message per host in this time: anyone can host, and the group shouldn't be flooded.
HOST_GAP = timedelta(hours=2)
# Time to finish up and close the app after the planned end.
GRACE = timedelta(minutes=10)
# Too late to be worth posting, for example after an outage.
STALE = timedelta(hours=3)
# Less than this was a look at the screen, not taking part. The same goes for time in Zone 2.
MIN_S = 60
MAX_NAMES = 20


@dataclass(frozen=True)
class Recap:
    meeting_id: int
    text: str


def recap_due_at(m: Meeting) -> datetime:
    return m.ends_at + GRACE


def _plain(text: str) -> str:
    """One line, with invisible breaks where Telegram would make a mention or a link: anyone can pick these texts."""
    text = " ".join(text.split()).replace("@", "@\u200b").replace("://", ":\u200b//")
    return re.sub(r"(?<=\w)\.(?=\w)", ".\u200b", text)


def start_text(m: Meeting, now: datetime, group_url: str) -> str:
    minutes = math.ceil((m.starts_at - now).total_seconds() / 60)
    when = f"starts in {minutes} minute{'' if minutes == 1 else 's'}" if minutes > 0 else "is on now"
    where = "The voice chat is here in the group. " if group_url and m.voice_link == group_url else ""
    return f"{_plain(m.title)} {when}.\n\n{where}Tap below to open the session in the app, also to get back to it."


def recap_text(m: Meeting, live: dict[int, tuple[float, float]]) -> str | None:
    """None if fewer than two people took part: the total would be one person's own minutes.

    `live` holds seconds not saved yet, for people still in the room: user id -> (tracked, in Zone 2).
    """
    names, people, in_zone2, zone2_s = [], 0, 0, 0.0
    for a in sorted(m.attendances, key=lambda a: a.id):
        unsaved_tracked, unsaved_zone2 = live.get(a.user_id, (0.0, 0.0))
        if a.tracked_seconds + unsaved_tracked < MIN_S:
            continue
        people += 1
        zone2_s += a.zone2_seconds + unsaved_zone2
        in_zone2 += a.zone2_seconds + unsaved_zone2 >= MIN_S
        first_name = a.user.display_name.split()[:1]
        if a.user.name_in_recap and first_name and len(names) < MAX_NAMES:
            names.append(_plain(first_name[0]))
    if people < 2:
        return None
    if not names:
        who = f"{people} people"
    else:
        others = people - len(names)
        *first, last = [*names, f"{others} more"] if others else names
        who = f"{', '.join(first)} and {last}" if first else last
    # With only one person in Zone 2, the total would be theirs.
    total = f" and logged {round(zone2_s / 60)} Zone 2 minutes" if in_zone2 >= 2 else ""
    return f"{_plain(m.title)}\n\n{who} moved together{total}."
