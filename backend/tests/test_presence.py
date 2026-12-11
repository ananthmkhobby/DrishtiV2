"""Classmates on the street: presence only. No sockets or network: the handler is driven through a tiny fake socket."""
import asyncio
import json
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import _get_session_factory
from app.routers import presence as presence_router
from app.security import create_device_token, create_station_token
from app.services import presence
from tests.test_family import H, V1, _parent, real_auth  # noqa: F401  (real_auth is an autouse fixture: tokens are really checked)

pytestmark = pytest.mark.asyncio


class FakeWS:
    """What the server sees of a browser: messages it sends us, messages we feed it."""

    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.closed: int | None = None

    async def receive_text(self) -> str:
        return await self.inbox.get()

    async def send_json(self, data: dict) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None:
        self.closed = code

    def feed(self, **msg) -> None:
        self.inbox.put_nowait(json.dumps(msg))

    def last_players(self) -> list[dict]:
        return next((m["players"] for m in reversed(self.sent) if m["type"] == "players"), [])


def _settings(**kw) -> Settings:
    from app.config import get_settings

    return Settings(_env_file=None, skip_auth=False, presence_tick_sec=0.01, jwt_secret_key=get_settings().jwt_secret_key, **kw)


async def _child(client: AsyncClient, db: AsyncSession, school="DPS-BLR", on=True, consent=True, name="Asha", avatar="fox"):
    mum = await _parent(db)
    P = H(__import__("app.security", fromlist=["x"]).create_teacher_token(mum.id))
    kid = (await client.post(f"{V1}/children", headers=P, json={"name": name, "grade": "5", "avatar": avatar})).json()
    if consent:
        await client.post(f"{V1}/children/{kid['id']}/consent", headers=P, json={"agree": True})
    if school:
        await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"school_code": school, "multiplayer_ok": on})
    return mum, P, kid


def _token(mum) -> str:
    return create_device_token(mum.id)


async def _join(hub, mum, kid, settings=None, **extra):
    ws = FakeWS()
    ws.feed(type="hello", token=_token(mum), child_id=kid["id"])
    task = asyncio.create_task(presence_router.serve(ws, settings or _settings(**extra), _get_session_factory(), hub))
    await asyncio.sleep(0.05)
    return ws, task


async def _settle(t=0.06):
    await asyncio.sleep(t)


@pytest.fixture
def hub():
    return presence.PresenceHub(max_room=30, tick=0.01)


# ─── who may come in ────────────────────────────────────────────────────────

async def test_only_a_child_whose_parent_opted_in_can_join(client: AsyncClient, db: AsyncSession, hub):
    factory = _get_session_factory()
    s = _settings()
    mum, P, kid = await _child(client, db)
    child, why = await presence_router.eligible(s, _token(mum), kid["id"], factory)
    assert child is not None and why == ""

    m2, _, k2 = await _child(client, db, on=False)
    assert (await presence_router.eligible(s, _token(m2), k2["id"], factory))[1] == "Classmates aren't switched on for this child."
    m3, _, k3 = await _child(client, db, consent=False)
    assert "learning profile" in (await presence_router.eligible(s, _token(m3), k3["id"], factory))[1]
    m4, _, k4 = await _child(client, db, school=None)
    assert "aren't switched on" in (await presence_router.eligible(s, _token(m4), k4["id"], factory))[1]


async def test_bad_tokens_and_other_families_children_are_turned_away(client: AsyncClient, db: AsyncSession):
    factory, s = _get_session_factory(), _settings()
    mum, P, kid = await _child(client, db)
    other, _, _ = await _child(client, db)
    assert (await presence_router.eligible(s, "garbage", kid["id"], factory))[0] is None
    assert (await presence_router.eligible(s, _token(other), kid["id"], factory))[0] is None  # someone else's child
    assert (await presence_router.eligible(s, _token(mum), "not-a-uuid", factory))[0] is None
    assert (await presence_router.eligible(s, _token(mum), str(uuid.uuid4()), factory))[0] is None
    station = create_station_token(uuid.uuid4(), uuid.uuid4())
    assert (await presence_router.eligible(s, station, kid["id"], factory))[0] is None  # a homework token is not a tablet token


async def test_the_first_message_must_be_a_hello_and_a_stranger_is_denied_and_closed(client: AsyncClient, db: AsyncSession, hub):
    ws = FakeWS()
    ws.feed(type="move", x=1, z=1)
    await presence_router.serve(ws, _settings(), _get_session_factory(), hub)
    assert ws.sent[0]["type"] == "denied" and ws.closed == 1008 and hub.rooms == {}

    mum, P, kid = await _child(client, db, on=False)
    ws2, task = await _join(hub, mum, kid)
    await task
    assert ws2.sent[0]["type"] == "denied" and ws2.closed == 1008


# ─── seeing each other ──────────────────────────────────────────────────────

async def test_two_classmates_see_each_other_only_while_visible_and_only_as_a_nickname(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db, name="Asha", avatar="fox")
    mb, _, kb = await _child(client, db, name="Ben", avatar="owl")
    a, ta = await _join(hub, ma, ka)
    b, tb = await _join(hub, mb, kb)
    assert a.sent[0]["type"] == "welcome" and a.sent[0]["nickname"].endswith("Fox")
    await _settle()
    assert a.last_players() == [] and b.last_players() == []  # everyone arrives invisible

    a.feed(type="visible", value=True)
    a.feed(type="move", x=20, z=2)
    await _settle()
    seen = b.last_players()
    assert len(seen) == 1 and set(seen[0]) == {"id", "nick", "avatar", "x", "z"} and seen[0]["x"] == 20 and seen[0]["avatar"] == "fox"
    assert a.last_players() == []  # nobody sees themselves
    assert "Asha" not in json.dumps(b.sent) and ka["id"] not in json.dumps(b.sent) and ma.id.hex not in json.dumps(b.sent)  # no real name, no ids

    b.feed(type="visible", value=True)
    await _settle()
    assert [p["avatar"] for p in a.last_players()] == ["owl"]
    a.feed(type="visible", value=False)  # steps out of sight again
    await _settle()
    assert b.last_players() == []
    a.feed(type="bye")
    b.feed(type="bye")
    await asyncio.gather(ta, tb)


async def test_children_from_different_schools_never_meet(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db, school="SCHOOL-A")
    mb, _, kb = await _child(client, db, school="SCHOOL-B")
    a, ta = await _join(hub, ma, ka)
    b, tb = await _join(hub, mb, kb)
    a.feed(type="visible", value=True)
    b.feed(type="visible", value=True)
    await _settle()
    assert a.last_players() == [] and b.last_players() == []
    a.feed(type="bye"); b.feed(type="bye")
    await asyncio.gather(ta, tb)


async def test_a_second_tab_replaces_the_first(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    first, t1 = await _join(hub, ma, ka)
    second, t2 = await _join(hub, ma, ka)
    await _settle()
    assert {"type": "replaced"} in first.sent
    assert hub.count("DPS-BLR") == 1
    first.feed(type="bye"); second.feed(type="bye")
    await asyncio.gather(t1, t2)


async def test_leaving_removes_the_child_from_everyone_else(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    mb, _, kb = await _child(client, db)
    a, ta = await _join(hub, ma, ka)
    b, tb = await _join(hub, mb, kb)
    a.feed(type="visible", value=True)
    await _settle()
    assert len(b.last_players()) == 1
    a.feed(type="bye")
    await ta
    await _settle()
    assert b.last_players() == [] and hub.count("DPS-BLR") == 1
    b.feed(type="bye")
    await tb
    await _settle()
    assert hub.rooms == {}  # an empty room is cleaned up


async def test_a_full_room_opens_a_second_one(client: AsyncClient, db: AsyncSession):
    hub = presence.PresenceHub(max_room=2, tick=0.01)
    kids = [await _child(client, db) for _ in range(3)]
    conns = [await _join(hub, m, k) for m, _, k in kids]
    assert sorted(len(r.players) for r in hub.rooms.values()) == [1, 2]
    for ws, _ in conns:
        ws.feed(type="visible", value=True)
    await _settle()
    shown = sorted(len(ws.last_players()) for ws, _ in conns)
    assert shown == [0, 1, 1]  # the child in the second room sees nobody from the first
    for ws, _ in conns:
        ws.feed(type="bye")
    await asyncio.gather(*[t for _, t in conns])


# ─── nothing a child can send does harm ─────────────────────────────────────

async def test_positions_are_validated_and_clamped_by_the_server(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    mb, _, kb = await _child(client, db)
    a, ta = await _join(hub, ma, ka)
    b, tb = await _join(hub, mb, kb)
    a.feed(type="visible", value=True)
    a.feed(type="move", x=9e9, z=-9e9)
    await _settle()
    p = b.last_players()[0]
    assert p["x"] == presence.X_MAX and p["z"] == presence.Z_MIN
    for bad in ({"x": "left", "z": 1}, {"x": None, "z": 1}, {"x": float("nan"), "z": 1}, {"x": [1], "z": {}}):
        a.inbox.put_nowait(json.dumps({"type": "move", **bad}).replace("NaN", "NaN"))
    a.feed(type="visible", value="yes")  # not a boolean: ignored
    await _settle()
    assert b.last_players()[0]["x"] == presence.X_MAX and len(b.last_players()) == 1
    a.feed(type="bye"); b.feed(type="bye")
    await asyncio.gather(ta, tb)


async def test_there_is_no_way_to_send_text_to_another_child(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    mb, _, kb = await _child(client, db)
    a, ta = await _join(hub, ma, ka)
    b, tb = await _join(hub, mb, kb)
    a.feed(type="visible", value=True)
    for kind in ("chat", "say", "message", "emote", "nick"):
        a.feed(type=kind, text="hello you", value="Asha Kumar, DPS Jayanagar, 9876543210", nick="Asha")
    a.feed(type="move", x=30, z=0, text="call me", nick="Asha Kumar")
    await _settle()
    blob = json.dumps(b.sent)
    assert "hello" not in blob and "9876543210" not in blob and "Kumar" not in blob and "call me" not in blob
    assert all(set(p) == {"id", "nick", "avatar", "x", "z"} for m in b.sent if m["type"] == "players" for p in m["players"])
    a.feed(type="bye"); b.feed(type="bye")
    await asyncio.gather(ta, tb)


async def test_oversized_messages_and_garbage_are_handled(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    a, ta = await _join(hub, ma, ka)
    a.inbox.put_nowait("{not json")
    a.inbox.put_nowait("[1,2,3]")
    a.inbox.put_nowait('"just a string"')
    await _settle()
    assert a.closed is None  # tolerated
    a.inbox.put_nowait("x" * 100_000)
    await ta
    assert a.closed == 1009 and hub.rooms == {} or hub.count("DPS-BLR") == 0


async def test_a_flood_is_dropped_and_then_the_connection_is_closed(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    a, ta = await _join(hub, ma, ka)
    for _ in range(400):
        a.feed(type="move", x=5, z=1)
    await asyncio.wait_for(ta, 3)
    assert a.closed == 1008 and hub.count("DPS-BLR") == 0


async def test_a_silent_connection_is_closed(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    a, ta = await _join(hub, ma, ka, presence_idle_sec=0)
    await asyncio.wait_for(ta, 3)
    assert a.closed == 1000 and hub.count("DPS-BLR") == 0


async def test_a_connection_that_drops_does_not_take_the_room_down(client: AsyncClient, db: AsyncSession, hub):
    ma, _, ka = await _child(client, db)
    mb, _, kb = await _child(client, db)
    a, ta = await _join(hub, ma, ka)
    b, tb = await _join(hub, mb, kb)

    async def broken(_):
        raise RuntimeError("socket gone")

    next(iter(hub.rooms.values())).players[a_id(hub, ka)].send = broken
    b.feed(type="visible", value=True)
    await _settle()
    assert hub.count("DPS-BLR") == 1  # the dead one was dropped, the other carries on
    b.feed(type="bye")
    await tb
    ta.cancel()


def a_id(hub, kid):
    for room in hub.rooms.values():
        for cid, p in room.players.items():
            if str(p.child_id) == kid["id"]:
                return cid


# ─── the street knows whether classmates are on ─────────────────────────────

async def test_the_street_says_whether_classmates_are_switched_on(client: AsyncClient, db: AsyncSession, monkeypatch):
    from app.config import Settings as S
    from tests.test_neighbourhood import _u

    monkeypatch.setattr("app.routers.neighbourhood.get_settings", lambda: S(_env_file=None, skip_auth=False, openai_api_key="test-key"))
    mum, P, kid = await _child(client, db, on=True)
    D = H(_token(mum))
    assert (await client.get(_u(kid), headers=D)).json()["classmates"] == {"enabled": True}
    await client.patch(f"{V1}/children/{kid['id']}", headers=P, json={"multiplayer_ok": False})
    assert (await client.get(_u(kid), headers=D)).json()["classmates"] == {"enabled": False}


def test_nicknames_are_made_up_stable_and_never_a_real_name():
    cid = uuid.UUID(int=12345)
    assert presence.nickname(cid, "fox") == presence.nickname(cid, "fox")
    assert presence.nickname(cid, "owl").endswith("Owl") and " " in presence.nickname(cid, "owl")


def test_nicknames_in_a_room_are_all_different_even_for_the_same_animal():
    kids = [uuid.UUID(int=n * 7) for n in range(14)]  # more foxes than there are adjectives
    taken: set[str] = set()
    for k in kids:
        taken.add(presence.nickname(k, "fox", taken))
    assert len(taken) == 14 and all("Fox" in n for n in taken)
    assert presence.nickname(kids[0], "fox", set()) == presence.nickname(kids[0], "fox", frozenset())  # still stable when nobody else is there


async def test_two_foxes_walking_together_get_different_names(client: AsyncClient, db: AsyncSession, hub):
    ws = []
    for _ in range(4):
        m, _, k = await _child(client, db, avatar="fox")
        ws.append(await _join(hub, m, k))
    nicks = [w.sent[0]["nickname"] for w, _ in ws]
    assert len(set(nicks)) == 4
    for w, t in ws:
        w.feed(type="bye")
    await asyncio.gather(*[t for _, t in ws])
