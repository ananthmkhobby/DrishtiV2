"""Namma Bengaluru: friendships need both parents, children only pick phrases, strangers see nothing, parents can read the log."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.main import app
from app.models.teacher import Teacher
from app.routers import town
from app.security import create_device_token, create_guardian_token, hash_password

V1 = "/v1"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, skip_auth=False)
    for d in (town._PRESENT, town._LAST_SAY, town._JOINS, town._ASKS, town._CHALLENGES, town._LAST_TICK):
        d.clear()
    town._SAYS.clear()
    town._MET.clear()
    monkeypatch.setattr(town, "SAY_EVERY", 0.0)
    yield
    app.dependency_overrides.pop(get_settings, None)


def H(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


class Fam:
    def __init__(self, G, D, kid):
        self.G, self.D, self.kid = H(G), H(D), kid
        self.cid = kid["id"]


async def fam(client: AsyncClient, db: AsyncSession, kid_name: str) -> Fam:
    t = Teacher(name="Parent", email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash=hash_password("pw-long-enough"), is_active=True)
    db.add(t)
    await db.commit()
    G = create_guardian_token(t.id)
    kid = (await client.post(f"{V1}/children", headers=H(G), json={"name": kid_name, "grade": "4"})).json()
    return Fam(G, create_device_token(t.id), kid)


async def befriend(client, a: Fam, b: Fam, approve=True):
    """a makes a code, b types it, a approves."""
    code = (await client.post(f"{V1}/town/children/{a.cid}/code", headers=a.G)).json()["code"]
    j = await client.post(f"{V1}/town/join", headers=b.G, json={"child_id": b.cid, "code": code})
    assert j.status_code == 201, j.text
    if approve:
        assert (await client.post(f"{V1}/town/friendships/{j.json()['id']}/approve", headers=a.G)).status_code == 200
    return j.json()["id"]


async def turn_on(client, *fs: Fam):
    for f in fs:
        assert (await client.post(f"{V1}/town/children/{f.cid}/enabled", headers=f.G, json={"enabled": True})).json()["enabled"] is True


def tick(client, f: Fam, x=40.0, z=-2.0, visible=True):
    return client.post(f"{V1}/town/{f.cid}/tick", headers=f.D, json={"x": x, "z": z, "visible": visible})


@pytest.mark.asyncio
async def test_it_is_off_until_a_parent_turns_it_on(client: AsyncClient, db: AsyncSession):
    a = await fam(client, db, "Asha Rao")
    r = await tick(client, a)
    assert r.status_code == 403 and r.json()["error"] == "TOWN_OFF"
    assert (await client.post(f"{V1}/town/{a.cid}/say", headers=a.D, json={"phrase": "hello"})).status_code == 403
    assert (await client.post(f"{V1}/town/children/{a.cid}/enabled", headers=a.D, json={"enabled": True})).status_code == 403  # a tablet can't switch it on


@pytest.mark.asyncio
async def test_friends_meet_only_after_both_parents_agree(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    fid = await befriend(client, a, b, approve=False)
    await tick(client, a, 20.0, 3.0)
    assert (await tick(client, b, 70.0, -3.0)).json()["friends"] == []          # requested, not approved: strangers
    assert (await client.post(f"{V1}/town/friendships/{fid}/approve", headers=b.G)).status_code == 403   # the one who typed the code can't approve
    assert (await client.post(f"{V1}/town/friendships/{fid}/approve", headers=a.G)).status_code == 200
    r = await tick(client, b, 70.0, -3.0)
    assert r.json()["friends"] == [{"id": town.public_id(uuid.UUID(a.cid)), "nick": town.nick_for(uuid.UUID(a.cid)), "avatar": a.kid["avatar"], "x": 20.0, "z": 3.0}]
    assert "Asha" not in r.text and a.cid not in r.text    # a made-up nickname, an avatar, a spot: never the real name or the real id


@pytest.mark.asyncio
async def test_children_can_only_pick_phrases_and_friends_see_them(client: AsyncClient, db: AsyncSession):
    a, b, stranger = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair"), await fam(client, db, "Chetan Iyer")
    await turn_on(client, a, b, stranger)
    await befriend(client, a, b)
    for f in (a, b, stranger):
        await tick(client, f)
    assert (await client.post(f"{V1}/town/{a.cid}/say", headers=a.D, json={"phrase": "meet me at 5, my address is 12 Park Road"})).json()["error"] == "PHRASE_NOT_ALLOWED"
    assert (await client.post(f"{V1}/town/{a.cid}/say", headers=a.D, json={"phrase": "dosa"})).status_code == 200
    says = (await tick(client, b)).json()["says"]
    assert [s["text"] for s in says] == ["I love dosa! 🥞"] and says[0]["nick"] == town.nick_for(uuid.UUID(a.cid))
    assert (await tick(client, stranger)).json()["says"] == []                   # someone who is not a friend hears nothing


@pytest.mark.asyncio
async def test_saying_too_fast_is_refused(client: AsyncClient, db: AsyncSession, monkeypatch):
    monkeypatch.setattr(town, "SAY_EVERY", 5.0)
    a = await fam(client, db, "Asha Rao")
    await turn_on(client, a)
    assert (await client.post(f"{V1}/town/{a.cid}/say", headers=a.D, json={"phrase": "hello"})).status_code == 200
    assert (await client.post(f"{V1}/town/{a.cid}/say", headers=a.D, json={"phrase": "hello"})).status_code == 429


@pytest.mark.asyncio
async def test_ending_it_or_switching_it_off_hides_them_at_once(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    fid = await befriend(client, a, b)
    await tick(client, a)
    assert len((await tick(client, b)).json()["friends"]) == 1
    await client.post(f"{V1}/town/children/{a.cid}/enabled", headers=a.G, json={"enabled": False})   # Asha's parent switches it off
    assert (await tick(client, b)).json()["friends"] == []
    await turn_on(client, a)
    await tick(client, a)
    assert len((await tick(client, b)).json()["friends"]) == 1
    assert (await client.delete(f"{V1}/town/friendships/{fid}", headers=b.G)).status_code == 204   # either parent can end it
    assert (await tick(client, b)).json()["friends"] == [] and (await tick(client, a)).json()["friends"] == []


@pytest.mark.asyncio
async def test_codes_are_one_use_and_not_for_your_own_family(client: AsyncClient, db: AsyncSession):
    a, b, c = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair"), await fam(client, db, "Chetan Iyer")
    code = (await client.post(f"{V1}/town/children/{a.cid}/code", headers=a.G)).json()["code"]
    own = await client.post(f"{V1}/town/join", headers=a.G, json={"child_id": a.cid, "code": code})
    assert own.status_code == 400 and own.json()["error"] == "SAME_FAMILY"
    assert (await client.post(f"{V1}/town/join", headers=b.G, json={"child_id": b.cid, "code": code})).status_code == 201
    assert (await client.post(f"{V1}/town/join", headers=c.G, json={"child_id": c.cid, "code": code})).status_code == 404   # used up
    assert (await client.post(f"{V1}/town/join", headers=c.G, json={"child_id": c.cid, "code": "ZZZZZZZZ"})).json()["error"] == "INVALID_CODE"
    code2 = (await client.post(f"{V1}/town/children/{a.cid}/code", headers=a.G)).json()["code"]
    assert (await client.post(f"{V1}/town/join", headers=b.G, json={"child_id": b.cid, "code": code2})).json()["error"] == "ALREADY_FRIENDS"


@pytest.mark.asyncio
async def test_you_cannot_join_with_a_child_that_is_not_yours_and_guessing_is_limited(client: AsyncClient, db: AsyncSession):
    a, b, c = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair"), await fam(client, db, "Chetan Iyer")
    code = (await client.post(f"{V1}/town/children/{a.cid}/code", headers=a.G)).json()["code"]
    assert (await client.post(f"{V1}/town/join", headers=b.G, json={"child_id": c.cid, "code": code})).status_code == 404
    for _ in range(10):   # ten wrong guesses an hour is the limit; the real code is then refused too
        await client.post(f"{V1}/town/join", headers=b.G, json={"child_id": b.cid, "code": "ZZZZZZZZ"})
    assert (await client.post(f"{V1}/town/join", headers=b.G, json={"child_id": b.cid, "code": code})).status_code == 429


@pytest.mark.asyncio
async def test_parents_see_requests_friends_and_a_log_of_what_happened(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    fid = await befriend(client, a, b, approve=False)
    listing = lambda f: client.get(f"{V1}/town/friends", headers=f.G)
    assert (await listing(a)).json()["children"][0]["friends"][0]["state"] == "needs_you"
    assert (await listing(b)).json()["children"][0]["friends"][0]["state"] == "waiting_for_them"
    await client.post(f"{V1}/town/friendships/{fid}/approve", headers=a.G)
    await tick(client, a)
    await tick(client, b)
    await tick(client, a)
    await client.post(f"{V1}/town/{b.cid}/say", headers=b.D, json={"phrase": "play"})
    entries = (await client.get(f"{V1}/town/log", headers=b.G, params={"child_id": b.cid})).json()["entries"]
    kinds = {(e["kind"], e["with"], e["detail"]) for e in entries}
    assert ("entered", None, None) in kinds and ("met", "Asha", "Asha") in kinds and ("said", None, "Want to play?") in kinds
    assert (await client.get(f"{V1}/town/log", headers=a.G, params={"child_id": b.cid})).status_code == 404   # not their child


@pytest.mark.asyncio
async def test_a_ghost_sees_friends_but_is_not_seen(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    await befriend(client, a, b)
    await tick(client, b, 70.0, 0.0)
    assert len((await tick(client, a, 20.0, 0.0, visible=False)).json()["friends"]) == 1      # the ghost sees B
    assert (await tick(client, b, 70.0, 0.0)).json()["friends"] == []                          # B does not see the ghost
    assert len((await tick(client, a, 20.0, 0.0, visible=True)).json()["friends"]) == 1
    assert len((await tick(client, b, 70.0, 0.0)).json()["friends"]) == 1                      # once they choose to be seen


def test_nicknames_are_stable_made_up_and_say_nothing_about_the_child():
    cid = uuid.uuid4()
    assert town.nick_for(cid) == town.nick_for(cid) and len(town.nick_for(cid).split()) == 2
    assert town.public_id(cid) != str(cid) and str(cid).replace("-", "")[:8] not in town.public_id(cid)


@pytest.mark.asyncio
async def test_the_street_has_invented_people_of_bengaluru(client: AsyncClient, db: AsyncSession):
    a = await fam(client, db, "Asha Rao")
    w = (await client.get(f"{V1}/town/world", headers=a.D)).json()
    assert len(w["friends"]) >= 10 and all(f["story"] and 0 <= f["x"] <= 280 for f in w["friends"]) and "Not real people" in w["note"]
    assert (await client.get(f"{V1}/town/world")).status_code == 401


def pid(f: Fam) -> str:
    return town.public_id(uuid.UUID(f.cid))


@pytest.mark.asyncio
async def test_strangers_nearby_can_ask_to_be_friends_and_both_parents_must_agree(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    await tick(client, b, 40.0, 0.0)                                     # B is in the street, visible, and they are NOT friends
    near = (await tick(client, a, 20.0, 0.0, visible=False)).json()["nearby"]   # A is a ghost and still sees them
    assert near == [{"id": pid(b), "nick": town.nick_for(uuid.UUID(b.cid)), "avatar": b.kid["avatar"], "x": 40.0, "z": 0.0, "asked": False}]
    assert "Bhavya" not in str(near)
    r = await client.post(f"{V1}/town/{a.cid}/befriend", headers=a.D, json={"id": pid(b)})
    assert r.status_code == 201
    # strangers still cannot talk, and the other family sees nothing yet
    assert (await tick(client, b, 40.0, 0.0)).json()["friends"] == []
    fb = {c["name"]: c for c in (await client.get(f"{V1}/town/friends", headers=b.G)).json()["children"]}
    assert fb["Bhavya Nair"]["friends"] == []
    fa = {c["name"]: c for c in (await client.get(f"{V1}/town/friends", headers=a.G)).json()["children"]}
    ask = fa["Asha Rao"]["friends"][0]
    assert ask["state"] == "approve_ask" and ask["name"] == "Bhavya"
    fid = ask["id"]
    # the other family cannot jump the queue, and the asking family cannot approve for them
    assert (await client.post(f"{V1}/town/friendships/{fid}/approve", headers=b.G)).status_code in (403, 404)
    assert (await client.post(f"{V1}/town/friendships/{fid}/approve", headers=a.G)).json() == {"status": "pending"}
    assert (await client.post(f"{V1}/town/friendships/{fid}/approve", headers=a.G)).status_code == 403
    fb = {c["name"]: c for c in (await client.get(f"{V1}/town/friends", headers=b.G)).json()["children"]}
    assert fb["Bhavya Nair"]["friends"][0]["state"] == "needs_you"
    assert (await tick(client, a, 20.0, 0.0)).json()["friends"] == []
    assert (await client.post(f"{V1}/town/friendships/{fid}/approve", headers=b.G)).json() == {"status": "active"}
    assert len((await tick(client, a, 20.0, 0.0)).json()["friends"]) == 1


@pytest.mark.asyncio
async def test_asking_needs_the_switch_on_a_present_child_and_has_limits(client: AsyncClient, db: AsyncSession):
    a, b, c = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair"), await fam(client, db, "Chetan Rao")
    await turn_on(client, a, b)
    assert (await client.post(f"{V1}/town/{c.cid}/befriend", headers=c.D, json={"id": pid(b)})).status_code == 403   # switch off
    assert (await client.post(f"{V1}/town/{a.cid}/befriend", headers=a.D, json={"id": pid(b)})).status_code == 404   # B is not in the street
    await tick(client, b, 40.0, 0.0)
    assert (await client.post(f"{V1}/town/{a.cid}/befriend", headers=a.D, json={"id": pid(b)})).status_code == 201
    assert (await client.post(f"{V1}/town/{a.cid}/befriend", headers=a.D, json={"id": pid(b)})).status_code == 409   # already asked
    assert (await client.post(f"{V1}/town/{a.cid}/befriend", headers=b.D, json={"id": pid(a)})).status_code in (401, 403, 404)  # not a's device


@pytest.mark.asyncio
async def test_a_ghost_who_asks_stays_unseen_and_far_strangers_are_not_listed(client: AsyncClient, db: AsyncSession):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    await tick(client, b, 300.0, 0.0)
    assert (await tick(client, a, 10.0, 0.0, visible=False)).json()["nearby"] == []          # too far along the street
    assert (await tick(client, b, 300.0, 0.0)).json()["nearby"] == []                        # and the ghost is not seen


async def friends_in_street(client, db):
    a, b = await fam(client, db, "Asha Rao"), await fam(client, db, "Bhavya Nair")
    await turn_on(client, a, b)
    await befriend(client, a, b)
    await tick(client, a, 20.0, 0.0)
    await tick(client, b, 30.0, 0.0)
    return a, b


@pytest.mark.asyncio
async def test_a_friend_can_give_and_take_a_challenge(client: AsyncClient, db: AsyncSession):
    a, b = await friends_in_street(client, db)
    r = await client.post(f"{V1}/town/{a.cid}/challenge", headers=a.D, json={"to": pid(b), "kind": "maths", "level": "medium"})
    assert r.status_code == 201
    inc = (await tick(client, b, 30.0, 0.0)).json()["challenges"]
    assert len(inc) == 1 and inc[0]["nick"] == town.nick_for(uuid.UUID(a.cid)) and len(inc[0]["questions"]) == 3
    assert "a" not in inc[0] and "answers" not in str(inc[0])                                   # answers stay on the server
    qs = town._CHALLENGES[inc[0]["id"]]["qs"]
    done = await client.post(f"{V1}/town/{b.cid}/challenge/{inc[0]['id']}/answer", headers=b.D, json={"answers": [qs[0]["a"], qs[1]["a"], -1]})
    assert done.json()["score"] == 2 and done.json()["of"] == 3
    assert (await client.post(f"{V1}/town/{b.cid}/challenge/{inc[0]['id']}/answer", headers=b.D, json={"answers": [1, 2, 3]})).status_code == 404   # once only
    res = (await tick(client, a, 20.0, 0.0)).json()["results"]
    assert res == [{"id": inc[0]["id"], "nick": town.nick_for(uuid.UUID(b.cid)), "label": "Maths sprint", "score": 2, "of": 3}]
    assert (await tick(client, a, 20.0, 0.0)).json()["results"] == []                          # shown once
    kinds = [e["kind"] for e in (await client.get(f"{V1}/town/log", params={"child_id": a.cid}, headers=a.G)).json()["entries"]]
    assert "challenge" in kinds


@pytest.mark.asyncio
async def test_challenges_are_only_for_friends_and_fit_the_taker(client: AsyncClient, db: AsyncSession):
    a, b = await friends_in_street(client, db)
    c = await fam(client, db, "Chetan Rao")
    await turn_on(client, c)
    await tick(client, c, 25.0, 0.0)
    assert (await client.post(f"{V1}/town/{a.cid}/challenge", headers=a.D, json={"to": pid(c), "kind": "maths"})).status_code == 403   # a stranger
    assert (await client.post(f"{V1}/town/{a.cid}/challenge", headers=a.D, json={"to": pid(b), "kind": "essay"})).status_code == 400
    ok = await client.post(f"{V1}/town/{a.cid}/challenge", headers=a.D, json={"to": pid(b), "kind": "pattern", "level": "hard"})
    assert ok.json()["level"] == "medium"                                                          # grade 4 taker: capped
    assert (await client.post(f"{V1}/town/{a.cid}/challenge", headers=a.D, json={"to": pid(b), "kind": "maths"})).status_code == 409   # one at a time
    for _ in range(20):
        for kind in ("maths", "pattern"):
            for level in ("easy", "medium", "hard"):
                assert len(town.ch.make(kind, level, _)) == 3


@pytest.mark.asyncio
async def test_a_challenge_vanishes_when_the_friendship_ends(client: AsyncClient, db: AsyncSession):
    a, b = await friends_in_street(client, db)
    cid = (await client.post(f"{V1}/town/{a.cid}/challenge", headers=a.D, json={"to": pid(b), "kind": "maths"})).json()["id"]
    fid = (await client.get(f"{V1}/town/friends", headers=a.G)).json()["children"][0]["friends"][0]["id"]
    assert (await client.delete(f"{V1}/town/friendships/{fid}", headers=a.G)).status_code == 204
    assert (await client.post(f"{V1}/town/{b.cid}/challenge/{cid}/answer", headers=b.D, json={"answers": [1, 2, 3]})).status_code == 404


@pytest.mark.asyncio
async def test_the_teacher_voice_is_an_accepted_way_of_speaking(client, db):
    """The learning page asks for the "teacher" style when reading questions aloud; an unknown style is still refused."""
    from app.routers.buddy import SpeakIn
    assert SpeakIn(text="Write the balanced equation.", mood="teacher").mood == "teacher"
    with pytest.raises(Exception):
        SpeakIn(text="x", mood="sarcastic")
