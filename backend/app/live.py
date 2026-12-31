"""In-memory live state for meetings in progress.

Single-process by design (see docs/architecture.md, decision 5). Clients send a reading
(HR or self-reported effort) at least every few seconds; time between readings is credited
to the zone of the previous reading, capped at MAX_GAP_S so a dropped client doesn't accrue time.
"""

import asyncio
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from fastapi import WebSocket

from app.zones import EFFORT_ZONES, ZoneProfile

MAX_GAP_S = 15.0
# Earlier than this before the start, people are only trying things out: they see their zone, but no time is counted.
# The same 10 minutes as isLiveNow in the web app.
WARM_UP = timedelta(minutes=10)
# Later than this after the planned end, the app was probably just left open.
OVERTIME = timedelta(minutes=30)
# A phone that lost its connection mustn't hold up the room.
SEND_TIMEOUT_S = 2.0


@dataclass
class LiveParticipant:
    user_id: int
    name: str
    profile: ZoneProfile
    share_bpm: bool
    hr_allowed: bool = False  # heart-rate consent; see app/consent.py
    sockets: set[WebSocket] = field(default_factory=set)
    zone: int | None = None
    bpm: int | None = None
    source: str | None = None  # "hr" | "effort"
    last_ts: float | None = None
    # Time counts between these two, on the time.monotonic() clock, like last_ts.
    counts_from: float = -math.inf
    counts_until: float = math.inf
    tracked_s: float = 0.0
    zone2_s: float = 0.0
    hr_sum: float = 0.0
    hr_samples: int = 0

    def record(self, *, bpm: int | None = None, effort: str | None = None, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.last_ts is not None and self.zone is not None:
            counted = min(now, self.counts_until) - max(self.last_ts, self.counts_from)
            dt = max(min(counted, MAX_GAP_S), 0.0)
            self.tracked_s += dt
            if self.zone == 2:
                self.zone2_s += dt
        self.last_ts = now

        if bpm is not None:
            self.bpm, self.source = bpm, "hr"
            self.zone = self.profile.classify(bpm)
            if self.counts_from <= now <= self.counts_until:
                self.hr_sum += bpm
                self.hr_samples += 1
        elif effort is not None:
            self.bpm, self.source = None, "effort"
            self.zone = EFFORT_ZONES[effort]

    def withdraw_hr(self) -> None:
        """Consent withdrawn mid-session: forget heart-rate data and accept no more. Zone minutes stay."""
        self.hr_allowed = self.share_bpm = False
        self.bpm = None
        self.hr_sum, self.hr_samples = 0.0, 0
        if self.source == "hr":
            self.zone = self.source = None

    def public_state(self) -> dict:
        """What everyone in the room may see."""
        return {
            "user_id": self.user_id,
            "name": self.name,
            "zone": self.zone,
            "bpm": self.bpm if self.share_bpm else None,
        }

    def own_state(self) -> dict:
        """What they see about themselves. Others could work out their minutes from the percentage."""
        pct = round(100 * self.zone2_s / self.tracked_s) if self.tracked_s else None
        return {**self.public_state(), "zone2_pct": pct}


class LiveHub:
    def __init__(self) -> None:
        self.rooms: dict[int, dict[int, LiveParticipant]] = {}
        # Left the room, but their totals aren't in the database yet: (meeting id, participant).
        self._saving: list[tuple[int, LiveParticipant]] = []
        self._lock = asyncio.Lock()

    async def connect(self, meeting_id: int, ws: WebSocket, participant: LiveParticipant) -> LiveParticipant:
        async with self._lock:
            room = self.rooms.setdefault(meeting_id, {})
            existing = room.get(participant.user_id)
            if existing is None:
                room[participant.user_id] = existing = participant
            # Their settings may have changed since their first socket.
            existing.hr_allowed, existing.share_bpm = participant.hr_allowed, participant.share_bpm
            existing.profile = participant.profile
            existing.sockets.add(ws)
            return existing

    async def disconnect(self, meeting_id: int, ws: WebSocket, user_id: int) -> LiveParticipant | None:
        """Remove a socket. Returns the participant if this was their last connection; save them, then call saved()."""
        async with self._lock:
            room = self.rooms.get(meeting_id, {})
            p = room.get(user_id)
            if p is None:
                return None
            p.sockets.discard(ws)
            if p.sockets:
                return None
            del room[user_id]
            if not room:
                self.rooms.pop(meeting_id, None)
            self._saving.append((meeting_id, p))
            return p

    def saved(self, participant: LiveParticipant) -> None:
        self._saving = [(mid, p) for mid, p in self._saving if p is not participant]

    async def withdraw_hr(self, user_id: int) -> None:
        """Clear a user's heart rate from every live room, and from the other participants' screens."""
        for meeting_id, room in list(self.rooms.items()):
            if user_id in room:
                room[user_id].withdraw_hr()
                await self.broadcast(meeting_id)

    async def set_share_bpm(self, user_id: int, shares: bool) -> None:
        """They changed the setting, maybe on another device while in a live room."""
        for meeting_id, room in list(self.rooms.items()):
            if user_id in room:
                room[user_id].share_bpm = shares
                await self.broadcast(meeting_id)

    def state(self, meeting_id: int, viewer_id: int) -> dict:
        room = self.rooms.get(meeting_id, {})
        return {
            "type": "state",
            "participants": [p.own_state() if p.user_id == viewer_id else p.public_state() for p in room.values()],
        }

    def unsaved_totals(self, meeting_id: int) -> dict[int, tuple[float, float]]:
        """Seconds (tracked, in Zone 2) that aren't in the database yet: people in the room, or just leaving it."""
        totals: dict[int, tuple[float, float]] = {}
        leaving = [p for mid, p in self._saving if mid == meeting_id]
        for p in [*self.rooms.get(meeting_id, {}).values(), *leaving]:
            tracked, zone2 = totals.get(p.user_id, (0.0, 0.0))
            totals[p.user_id] = (tracked + p.tracked_s, zone2 + p.zone2_s)
        return totals

    async def announce_cancelled(self, meeting_id: int) -> None:
        """Tell everyone in the room that the host cancelled. The web app then closes its connection."""
        await self._send_all(meeting_id, lambda viewer_id: {"type": "cancelled"})

    async def broadcast(self, meeting_id: int) -> None:
        await self._send_all(meeting_id, lambda viewer_id: self.state(meeting_id, viewer_id))

    async def _send_all(self, meeting_id: int, message_for: Callable[[int], dict]) -> None:
        # Every message is built before the first is sent, so everyone gets the same moment.
        sends = []
        for p in self.rooms.get(meeting_id, {}).values():
            text = json.dumps(message_for(p.user_id), separators=(",", ":"), ensure_ascii=False)
            sends += [self._send(ws, text) for ws in p.sockets]
        await asyncio.gather(*sends)

    @staticmethod
    async def _send(ws: WebSocket, text: str) -> None:
        try:
            async with asyncio.timeout(SEND_TIMEOUT_S):
                await ws.send_text(text)
        except Exception:
            pass  # the socket's own handler will clean up on disconnect
