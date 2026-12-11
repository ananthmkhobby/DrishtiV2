"""Buddies: two parents pair two children with a code. Children never make or type one, and never see a real name."""
import asyncio
import json
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.buddy import Buddy, BuddyInvite
from app.security import create_device_token
from app.services import buddy_service
from tests.test_family import H, V1, real_auth  # noqa: F401  (an autouse fixture: tokens are really checked)
from tests.test_presence import FakeWS, _child, _join, _settle, _token, hub  # noqa: F401  (hub is a fixture)

pytestmark = pytest.mark.asyncio


async def _pair(client, mum_a, A, ka, mum_b, B, kb):
    """Parent A makes a code for Asha, parent B types it for Ben."""
    code = (await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=A)).json()["code"]
    r = await client.post(f"{V1}/buddy-invites/accept", headers=B, json={"code": code, "child_id": kb["id"]})
    return code, r


async def _two(client, db, school=None):
    school = school or f"S-{__import__('uuid').uuid4().hex[:6].upper()}"
    a = await _child(client, db, school=school, name="Asha", avatar="fox")
    b = await _child(client, db, school=school, name="Ben", avatar="owl")
    return a, b


async def test_two_parents_pair_two_children_and_each_sees_only_an_avatar_and_nickname(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    code, r = await _pair(client, ma, A, ka, mb, B, kb)
    assert r.status_code == 201, r.text
    assert len(code) == 6
    mine = (await client.get(f"{V1}/children/{ka['id']}/buddies", headers=A)).json()
    theirs = (await client.get(f"{V1}/children/{kb['id']}/buddies", headers=B)).json()
    assert len(mine["buddies"]) == 1 and len(theirs["buddies"]) == 1
    assert mine["buddies"][0]["avatar"] == "owl" and mine["buddies"][0]["nickname"].endswith("Owl")
    assert theirs["buddies"][0]["avatar"] == "fox"
    assert "Ben" not in json.dumps(mine) and kb["id"] not in json.dumps(mine)  # no real name, no child id
    assert "Asha" not in json.dumps(theirs) and ka["id"] not in json.dumps(theirs)
    assert mine["pending_invite_until"] is None  # the code was used


async def test_a_code_works_once_and_a_wrong_or_expired_code_is_refused_the_same_way(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    code, r = await _pair(client, ma, A, ka, mb, B, kb)
    assert r.status_code == 201
    again = await client.post(f"{V1}/buddy-invites/accept", headers=B, json={"code": code, "child_id": kb["id"]})
    assert again.status_code == 404 and again.json()["error"] == "BAD_CODE"
    wrong = await client.post(f"{V1}/buddy-invites/accept", headers=B, json={"code": "ZZZZZZ", "child_id": kb["id"]})
    short = await client.post(f"{V1}/buddy-invites/accept", headers=B, json={"code": "AB", "child_id": kb["id"]})
    assert wrong.status_code == short.status_code == 404
    assert wrong.json()["message"] == again.json()["message"]

    (mc, C, kc), (md, D, kd) = await _two(client, db)
    code2 = (await client.post(f"{V1}/children/{kc['id']}/buddy-invites", headers=C)).json()["code"]
    from app.security import hash_link_code
    await db.execute(update(BuddyInvite).where(BuddyInvite.code_hash == hash_link_code(code2)).values(expires_at=buddy_service._now() - timedelta(minutes=1)))
    await db.commit()
    late = await client.post(f"{V1}/buddy-invites/accept", headers=D, json={"code": code2, "child_id": kd["id"]})
    assert late.status_code == 404 and late.json()["error"] == "BAD_CODE"


async def test_only_the_code_hash_is_kept_and_a_new_code_replaces_the_old_one(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    first = (await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=A)).json()["code"]
    second = (await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=A)).json()["code"]
    rows = (await db.execute(select(BuddyInvite).where(BuddyInvite.child_id == __import__("uuid").UUID(ka["id"])))).scalars().all()
    assert len(rows) == 1 and first not in rows[0].code_hash and second not in rows[0].code_hash
    old = await client.post(f"{V1}/buddy-invites/accept", headers=B, json={"code": first, "child_id": kb["id"]})
    assert old.status_code == 404


async def test_children_from_different_schools_or_with_classmates_off_cannot_pair(client: AsyncClient, db: AsyncSession):
    ma, A, ka = await _child(client, db, school="SCHOOL-ONE", name="Asha")
    mb, B, kb = await _child(client, db, school="SCHOOL-TWO", name="Ben")
    code, r = await _pair(client, ma, A, ka, mb, B, kb)
    assert r.status_code == 404 and r.json()["error"] == "BAD_CODE"  # a different school looks like a wrong code

    mc, C, kc = await _child(client, db, school="SCHOOL-ONE", on=False, name="Cy")
    off = await client.post(f"{V1}/children/{kc['id']}/buddy-invites", headers=C)
    assert off.status_code == 422 and off.json()["error"] == "CLASSMATES_OFF"
    md, D, kd = await _child(client, db, school="SCHOOL-ONE", consent=False, name="Di")
    no_consent = await client.post(f"{V1}/children/{kd['id']}/buddy-invites", headers=D)
    assert no_consent.status_code == 403 and no_consent.json()["error"] == "CONSENT_REQUIRED"


async def test_a_child_cannot_pair_with_itself_or_twice_or_past_the_limit(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    code = (await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=A)).json()["code"]
    me = await client.post(f"{V1}/buddy-invites/accept", headers=A, json={"code": code, "child_id": ka["id"]})
    assert me.status_code == 404  # its own code

    _, ok = await _pair(client, ma, A, ka, mb, B, kb)
    assert ok.status_code == 201
    _, dup = await _pair(client, ma, A, ka, mb, B, kb)
    assert dup.status_code == 409 and dup.json()["error"] == "ALREADY_BUDDIES"

    school = ka and (await client.get(f"{V1}/children", headers=A)).json()[0]["school_code"]
    for n in range(2):  # Asha now has one buddy: two more fill her three
        mx, X, kx = await _child(client, db, school=school, name=f"Kid{n}")
        _, r = await _pair(client, ma, A, ka, mx, X, kx)
        assert r.status_code == 201
    my, Y, ky = await _child(client, db, school=school, name="Extra")
    full = await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=A)
    assert full.status_code == 409 and full.json()["error"] == "TOO_MANY_BUDDIES"


async def test_either_parent_can_end_a_pair_and_a_stranger_cannot(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    await _pair(client, ma, A, ka, mb, B, kb)
    pair_id = (await client.get(f"{V1}/children/{ka['id']}/buddies", headers=A)).json()["buddies"][0]["id"]
    mz, Z, _kz = await _child(client, db)
    assert (await client.delete(f"{V1}/buddies/{pair_id}", headers=Z)).status_code == 404  # not theirs: not found
    assert (await client.delete(f"{V1}/buddies/{pair_id}", headers=B)).status_code == 204  # Ben's parent ends it
    assert (await client.get(f"{V1}/children/{ka['id']}/buddies", headers=A)).json()["buddies"] == []
    assert (await client.delete(f"{V1}/buddies/{pair_id}", headers=A)).status_code == 404  # already ended

    _, again = await _pair(client, ma, A, ka, mb, B, kb)  # an ended pair can be made again
    assert again.status_code == 201
    rows = (await db.execute(select(Buddy))).scalars().all()
    assert sum(1 for b in rows if b.status == "active" and {str(b.child_a_id), str(b.child_b_id)} == {ka["id"], kb["id"]}) == 1


async def test_a_child_cannot_make_or_accept_a_code(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    tablet = H(create_device_token(ma.id))
    assert (await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=tablet)).status_code in (401, 403)
    code = (await client.post(f"{V1}/children/{ka['id']}/buddy-invites", headers=A)).json()["code"]
    assert (await client.post(f"{V1}/buddy-invites/accept", headers=H(create_device_token(mb.id)), json={"code": code, "child_id": kb["id"]})).status_code in (401, 403)


async def test_wrong_guesses_are_limited(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    codes = [(await client.post(f"{V1}/buddy-invites/accept", headers=B, json={"code": "QQQQQQ", "child_id": kb["id"]})).status_code for _ in range(12)]
    assert codes[:10] == [404] * 10 and codes[10] == 429


# ─── on the street ──────────────────────────────────────────────────────────

async def test_a_buddy_is_marked_on_the_street_and_a_classmate_is_not(client: AsyncClient, db: AsyncSession, hub):
    school = "STREET-1"
    (ma, A, ka), (mb, B, kb) = await _two(client, db, school)
    mc, C, kc = await _child(client, db, school=school, name="Cy", avatar="cat")
    await _pair(client, ma, A, ka, mb, B, kb)
    a, _ = await _join(hub, ma, ka)
    b, _ = await _join(hub, mb, kb)
    c, _ = await _join(hub, mc, kc)
    for ws in (a, b, c):
        ws.feed(type="visible", value=True)
    await _settle()
    seen_by_a = {p["avatar"]: p for p in a.last_players()}
    assert seen_by_a["owl"].get("buddy") is True  # Ben is Asha's buddy
    assert "buddy" not in seen_by_a["cat"]  # Cy is only a classmate
    assert all("buddy" not in p for p in c.last_players())  # Cy has no buddies, so nobody is marked for Cy
    assert json.dumps(a.sent).count("Ben") == 0 and kb["id"] not in json.dumps(a.sent)


async def test_making_and_ending_a_pair_changes_the_street_at_once(client: AsyncClient, db: AsyncSession, hub):
    from app.services import presence

    presence._hub = hub  # the services reach the street through the process's hub
    try:
        school = "STREET-2"
        (ma, A, ka), (mb, B, kb) = await _two(client, db, school)
        a, _ = await _join(hub, ma, ka)
        b, _ = await _join(hub, mb, kb)
        a.feed(type="visible", value=True)
        b.feed(type="visible", value=True)
        await _settle()
        assert all("buddy" not in p for p in b.last_players())

        await _pair(client, ma, A, ka, mb, B, kb)  # made while both are on the street
        await _settle()
        assert b.last_players()[0].get("buddy") is True and a.last_players()[0].get("buddy") is True

        pair_id = (await client.get(f"{V1}/children/{ka['id']}/buddies", headers=A)).json()["buddies"][0]["id"]
        await client.delete(f"{V1}/buddies/{pair_id}", headers=A)
        await _settle()
        assert "buddy" not in b.last_players()[0] and "buddy" not in a.last_players()[0]
    finally:
        presence._hub = None


async def test_the_child_sees_who_the_buddy_is_and_whether_they_are_on_the_street(client: AsyncClient, db: AsyncSession, hub):
    from app.services import presence

    presence._hub = hub
    try:
        (ma, A, ka), (mb, B, kb) = await _two(client, db, "STREET-3")
        await _pair(client, ma, A, ka, mb, B, kb)
        tablet = H(create_device_token(ma.id))
        listing = (await client.get(f"{V1}/kid/children/{ka['id']}/buddies", headers=tablet)).json()["buddies"]
        assert listing == [{"id": listing[0]["id"], "avatar": "owl", "nickname": listing[0]["nickname"], "here": False}]
        assert len(listing[0]["id"]) == 36 and kb["id"] not in json.dumps(listing)  # an opaque pair id (to start a race with), never the child's id
        b, _ = await _join(hub, mb, kb)
        await _settle()
        assert (await client.get(f"{V1}/kid/children/{ka['id']}/buddies", headers=tablet)).json()["buddies"][0]["here"] is False  # invisible: not shown
        b.feed(type="visible", value=True)
        await _settle()
        assert (await client.get(f"{V1}/kid/children/{ka['id']}/buddies", headers=tablet)).json()["buddies"][0]["here"] is True
    finally:
        presence._hub = None


async def test_a_pair_stops_working_when_classmates_are_switched_off(client: AsyncClient, db: AsyncSession):
    (ma, A, ka), (mb, B, kb) = await _two(client, db)
    await _pair(client, ma, A, ka, mb, B, kb)
    import uuid
    assert await buddy_service.buddy_ids(db, uuid.UUID(ka["id"])) == {uuid.UUID(kb["id"])}
    await client.patch(f"{V1}/children/{kb['id']}", headers=B, json={"multiplayer_ok": False})
    db.expire_all()
    assert await buddy_service.buddy_ids(db, uuid.UUID(ka["id"])) == set()  # the row stays, the street ignores it


# ─── signals: a fixed list of taps, only to a buddy ─────────────────────────

def _signals(ws):
    return [m for m in ws.sent if m["type"] == "signal"]


async def _street_of_three(client, db, hub, school):
    (ma, A, ka), (mb, B, kb) = await _two(client, db, school)
    mc, C, kc = await _child(client, db, school=school, name="Cy", avatar="cat")
    await _pair(client, ma, A, ka, mb, B, kb)
    a, _ = await _join(hub, ma, ka)
    b, _ = await _join(hub, mb, kb)
    c, _ = await _join(hub, mc, kc)
    for ws in (a, b, c):
        ws.feed(type="visible", value=True)
    await _settle()
    return (a, b, c), (A, B, C), (ka, kb, kc)


async def test_a_signal_reaches_the_buddy_and_nobody_else(client: AsyncClient, db: AsyncSession, hub):
    (a, b, c), _, (ka, kb, kc) = await _street_of_three(client, db, hub, "SIG-1")
    welcome = a.sent[0]
    assert [s["code"] for s in welcome["signals"]] == ["wave", "highfive", "your_turn", "nice", "ready", "oops", "thanks", "come"]
    a.feed(type="signal", code="wave")
    await _settle()
    got = _signals(b)
    assert len(got) == 1 and got[0]["code"] == "wave" and got[0]["emoji"] == "\U0001F44B" and got[0]["label"] == "Hi!"
    assert got[0]["nick"].endswith("Fox") or got[0]["nick"]  # a made-up nickname
    assert _signals(c) == [] and _signals(a) == []  # a classmate who is not a buddy hears nothing; nor does the sender
    blob = json.dumps(got)
    assert "Asha" not in blob and ka["id"] not in blob  # no real name, no child id
    assert got[0]["from"] != ka["id"] and len(got[0]["from"]) == 12  # the opaque connection id the street already uses


async def test_only_listed_codes_pass_and_nothing_a_child_types_gets_through(client: AsyncClient, db: AsyncSession, hub):
    (a, b, c), _, _ = await _street_of_three(client, db, hub, "SIG-2")
    for bad in ("hello there", "WAVE", "", None, 7, ["wave"], {"x": 1}, "wave\n", "wave " * 50):
        a.feed(type="signal", code=bad)
        await asyncio.sleep(0.01)
    a.feed(type="signal", text="hi Ben, it's Asha", message="hi", label="hi", emoji="x")  # no code at all
    await _settle()
    assert _signals(b) == []
    a.feed(type="signal", code="nice", text="extra words", emoji="\U0001F4A5", label="boom")  # extra fields are ignored; the server's own emoji is used
    await _settle()
    got = _signals(b)
    assert len(got) == 1 and got[0]["emoji"] == "⭐" and got[0]["label"] == "Nice one!"
    assert "extra words" not in json.dumps(got) and "boom" not in json.dumps(got)


async def test_signals_are_rate_limited_to_one_every_two_seconds(client: AsyncClient, db: AsyncSession, hub, monkeypatch):
    (a, b, c), _, _ = await _street_of_three(client, db, hub, "SIG-3")
    from app.services import presence

    clock = {"t": 1000.0}
    monkeypatch.setattr(presence, "_clock", lambda: clock["t"])
    for _ in range(5):
        a.feed(type="signal", code="wave")
    await _settle()
    assert len(_signals(b)) == 1  # a burst is one signal
    clock["t"] += 1.0
    a.feed(type="signal", code="highfive")
    await _settle()
    assert len(_signals(b)) == 1  # one second later is still too soon
    clock["t"] += 1.5
    a.feed(type="signal", code="highfive")
    await _settle()
    assert [s["code"] for s in _signals(b)] == ["wave", "highfive"]


async def test_an_invisible_child_or_one_without_buddies_sends_nothing(client: AsyncClient, db: AsyncSession, hub):
    (a, b, c), _, _ = await _street_of_three(client, db, hub, "SIG-4")
    c.feed(type="signal", code="wave")  # Cy has no buddies
    a.feed(type="visible", value=False)
    await _settle()
    a.feed(type="signal", code="wave")  # Asha is invisible now
    await _settle()
    assert _signals(a) == _signals(b) == _signals(c) == []
    a.feed(type="visible", value=True)
    await _settle()
    a.feed(type="signal", code="wave")
    await _settle()
    assert len(_signals(b)) == 1


async def test_a_buddy_who_is_away_is_not_revealed_and_an_ended_pair_stops_signals(client: AsyncClient, db: AsyncSession, hub):
    from app.services import presence

    presence._hub = hub
    try:
        (ma, A, ka), (mb, B, kb) = await _two(client, db, "SIG-5")
        await _pair(client, ma, A, ka, mb, B, kb)
        a, _ = await _join(hub, ma, ka)
        a.feed(type="visible", value=True)
        await _settle()
        a.feed(type="signal", code="wave")  # Ben is not connected: nothing happens and nothing is said back
        await _settle()
        assert [m for m in a.sent if m["type"] not in ("welcome", "players")] == []

        b, _ = await _join(hub, mb, kb)
        await _settle()
        pair_id = (await client.get(f"{V1}/children/{ka['id']}/buddies", headers=A)).json()["buddies"][0]["id"]
        await client.delete(f"{V1}/buddies/{pair_id}", headers=B)  # Ben's parent ends it
        await _settle()
        a.feed(type="signal", code="wave")
        b.feed(type="signal", code="wave")
        await _settle()
        assert _signals(a) == _signals(b) == []
    finally:
        presence._hub = None
