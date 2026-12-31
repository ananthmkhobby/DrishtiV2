"""
Classmates on Neighbourhood Lane: PRESENCE ONLY.

Children from the same school, whose parents switched it on, can see each other's avatars walking the street. That is all:
there is no chat, no message and no name. The protocol has no free-text field at all (a nickname is made by the server from the
avatar), so there is nothing to moderate and nothing a child can type. The one exception is SIGNALS: two children whose parents paired
them as buddies (see buddy_service) can send each other one of a few fixed taps (a wave, "your turn"). A signal is a code from a list
the server owns, goes only to a buddy, and is rate limited; anything else is dropped.

  * A child appears only while they choose to be visible. Invisible children see others but are not shown.
  * Rooms are per school and hold at most `max_room` children (a second room opens for the same school when one fills).
  * One connection per child: a new one replaces the old.
  * Positions are clamped and validated by the server; messages are rate limited and size capped.

The hub is IN MEMORY: one process owns a room. Run it as a single instance (or put sticky routing in front), or move the hub's
`publish` behind Redis pub/sub before running several instances. See docs/deploy/README.md.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

_ADJECTIVES = ("Curious", "Brave", "Sunny", "Quick", "Gentle", "Clever", "Cheerful", "Calm", "Bright", "Kind", "Happy", "Zippy")
X_MIN, X_MAX, Z_MIN, Z_MAX = -10.0, 330.0, -70.0, 50.0  # the lane is three streets long, with cross streets running north and south (see town.py)
START_X, START_Z = 6.0, 1.5

# Signals: the only thing one child can say to another. A fixed list the SERVER owns: a child's browser sends a code, never any text, and
# a code that is not on this list is dropped. (code, emoji, label shown to both children.)
SIGNALS: dict[str, tuple[str, str]] = {
    "wave": ("\U0001F44B", "Hi!"),
    "highfive": ("\U0001F64C", "High five!"),
    "your_turn": ("\U0001F449", "Your turn"),
    "nice": ("\u2B50", "Nice one!"),
    "ready": ("\u2705", "Ready"),
    "oops": ("\U0001F648", "Oops"),
    "thanks": ("\U0001F64F", "Thank you"),
    "come": ("\U0001F4CD", "Come here"),
}
SIGNAL_GAP_SEC = 2.0  # one signal every two seconds per child
_clock = time.monotonic  # a name of our own, so a test can move it without stopping the event loop's clock


def signal_menu() -> list[dict]:
    return [{"code": c, "emoji": e, "label": label} for c, (e, label) in SIGNALS.items()]


def nickname(child_id: uuid.UUID, avatar: str, taken: set[str] | frozenset[str] = frozenset()) -> str:
    """
    A made-up name from the avatar ('Curious Fox'). Stable for a child, never their real name, and different from everyone already in
    the room (two foxes get two adjectives). Only when every adjective for that avatar is taken does a number follow.
    """
    animal = (avatar or "star").title()
    start = child_id.int % len(_ADJECTIVES)
    for step in range(len(_ADJECTIVES)):
        name = f"{_ADJECTIVES[(start + step) % len(_ADJECTIVES)]} {animal}"
        if name not in taken:
            return name
    n = 2
    while f"{_ADJECTIVES[start]} {animal} {n}" in taken:
        n += 1
    return f"{_ADJECTIVES[start]} {animal} {n}"


@dataclass(eq=False)
class Player:
    child_id: uuid.UUID
    nick: str
    avatar: str
    send: Callable[[dict], Awaitable[None]]
    conn_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])  # an opaque id for this connection, never the child's id
    x: float = START_X
    z: float = START_Z
    visible: bool = False
    room: str = ""
    buddies: set[uuid.UUID] = field(default_factory=set)  # children whose parents paired them with this one (see buddy_service)
    last_signal: float = -1e9  # monotonic time of the last signal this child sent

    def public(self) -> dict:
        return {"id": self.conn_id, "nick": self.nick, "avatar": self.avatar, "x": round(self.x, 2), "z": round(self.z, 2)}


class Room:
    def __init__(self, key: str):
        self.key = key
        self.players: dict[str, Player] = {}
        self.dirty = False
        self.task: asyncio.Task | None = None


class PresenceHub:
    def __init__(self, max_room: int = 30, tick: float = 0.2):
        self.max_room, self.tick = max_room, tick
        self.rooms: dict[str, Room] = {}
        self._by_child: dict[uuid.UUID, Player] = {}

    # ── joining and leaving ──
    async def join(self, school: str, player: Player) -> str:
        old = self._by_child.get(player.child_id)
        if old is not None:  # the same child opened it twice (a second tab): the new one wins
            try:
                await old.send({"type": "replaced"})
            except Exception:
                pass
            await self.leave(old)
        n = 0
        while True:
            key = f"{school}#{n}"
            room = self.rooms.get(key)
            if room is None or len(room.players) < self.max_room:
                break
            n += 1
        room = self.rooms.setdefault(key, Room(key))
        player.nick = nickname(player.child_id, player.avatar, {p.nick for p in room.players.values()})
        player.room = key
        room.players[player.conn_id] = player
        self._by_child[player.child_id] = player
        room.dirty = True
        if room.task is None or room.task.done():
            room.task = asyncio.create_task(self._run(room))
        return key

    async def leave(self, player: Player) -> None:
        room = self.rooms.get(player.room)
        if room is not None and room.players.pop(player.conn_id, None) is not None:
            room.dirty = room.dirty or player.visible
        if self._by_child.get(player.child_id) is player:
            del self._by_child[player.child_id]

    # ── what a player may change ──
    def move(self, player: Player, x, z) -> bool:
        try:
            fx, fz = float(x), float(z)
        except (TypeError, ValueError):
            return False
        if not (math.isfinite(fx) and math.isfinite(fz)):
            return False
        player.x, player.z = min(max(fx, X_MIN), X_MAX), min(max(fz, Z_MIN), Z_MAX)
        self._touch(player)
        return True

    def set_visible(self, player: Player, value) -> bool:
        if not isinstance(value, bool):
            return False
        if player.visible != value:
            player.visible = value
            self._touch(player)
        return True

    def set_buddies(self, child_id: uuid.UUID, ids) -> None:
        """A pair was made or ended: tell the hub, if this child is on the street now. Their view refreshes on the next tick."""
        player = self._by_child.get(child_id)
        if player is not None:
            player.buddies = set(ids)
            self._touch(player)

    async def signal(self, player: Player, code) -> int:
        """
        A child taps one of the fixed signals. It goes to that child's buddies who are connected, and to nobody else.
        Dropped (returns 0, nothing is said to the sender either way, so a buddy who is away is not revealed) when:
        the code is not on the list, the sender is invisible, they signalled less than two seconds ago, or they have no buddies.
        """
        if not isinstance(code, str) or code not in SIGNALS or not player.visible or not player.buddies:
            return 0
        now = _clock()
        if now - player.last_signal < SIGNAL_GAP_SEC:
            return 0
        player.last_signal = now
        emoji, label = SIGNALS[code]
        sent = 0
        for child_id in player.buddies:
            other = self._by_child.get(child_id)
            if other is None or player.child_id not in other.buddies:  # a pair ended a moment ago: both sides must still agree
                continue
            try:
                await other.send({"type": "signal", "from": player.conn_id, "nick": player.nick, "code": code, "emoji": emoji, "label": label})
                sent += 1
            except Exception:
                pass
        return sent

    def is_visible(self, child_id: uuid.UUID) -> bool:
        player = self._by_child.get(child_id)
        return bool(player and player.visible)

    def _touch(self, player: Player) -> None:
        room = self.rooms.get(player.room)
        if room is not None:
            room.dirty = True

    # ── telling everyone ──
    def snapshot(self, room: Room, exclude: Player | None = None) -> list[dict]:
        """The visible others. `exclude` is the player we are sending to: a buddy of theirs is marked, nobody else is."""
        out = []
        for p in room.players.values():
            if not p.visible or p is exclude:
                continue
            row = p.public()
            if exclude is not None and p.child_id in exclude.buddies:
                row["buddy"] = True
            out.append(row)
        return out

    async def flush(self, room: Room) -> None:
        """Send each player the visible others. Players whose connection has gone are dropped."""
        room.dirty = False
        gone: list[Player] = []
        for p in list(room.players.values()):
            try:
                await p.send({"type": "players", "players": self.snapshot(room, exclude=p)})
            except Exception:
                gone.append(p)
        for p in gone:
            await self.leave(p)

    async def _run(self, room: Room) -> None:
        while room.players:
            await asyncio.sleep(self.tick)
            if room.dirty:
                await self.flush(room)
        self.rooms.pop(room.key, None)

    def count(self, school: str) -> int:
        return sum(len(r.players) for k, r in self.rooms.items() if k.rsplit("#", 1)[0] == school)


class RateLimiter:
    """A small token bucket: bursts are fine, a flood is dropped."""

    def __init__(self, per_sec: float = 12.0, burst: int = 24):
        self.per_sec, self.burst, self.tokens, self.last = per_sec, float(burst), float(burst), time.monotonic()

    def allow(self) -> bool:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.last) * self.per_sec)
        self.last = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


_hub: PresenceHub | None = None


def get_hub(max_room: int = 30, tick: float = 0.2) -> PresenceHub:
    global _hub
    if _hub is None:
        _hub = PresenceHub(max_room, tick)
    return _hub


def peek_hub() -> PresenceHub | None:
    """The hub if the street has ever been opened in this process; never creates one."""
    return _hub


def reset_hub() -> None:
    global _hub
    _hub = None
