"""Connect: a TV or laptop shows what the phone-on-a-stand is working on. Pairing, isolation, recovery and revocation."""
import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.display import DisplayEvent, DisplayReceiver, DisplayState
from tests.test_family import H, V1, _four_question_world, real_auth  # noqa: F401  (real_auth: tests run with real auth)


async def _pair(client: AsyncClient) -> tuple[str, dict, str]:
    r = await client.post(f"{V1}/display/pairing")
    assert r.status_code == 200, r.text
    j = r.json()
    return j["code"], H(j["secret"]), j["receiver_id"]


async def _connected(client: AsyncClient, db: AsyncSession):
    """A family world with one station and a claimed receiver. Returns (station headers, station id, receiver headers)."""
    P, kid, st, qs, S = await _four_question_world(client, db)
    code, R, _ = await _pair(client)
    assert (await client.post(f"{V1}/practice-stations/{st.id}/display/claim", headers=S, json={"code": code})).json() == {"connected": True}
    return S, st.id, R


def pub(client, sid, S, type_, **payload):
    return client.post(f"{V1}/practice-stations/{sid}/display/events", headers=S, json={"type": type_, "payload": payload})


@pytest.mark.asyncio
async def test_pairing_code_is_six_digits_and_waits_until_claimed(client: AsyncClient):
    code, R, _ = await _pair(client)
    assert len(code) == 6 and code.isdigit()
    r = (await client.get(f"{V1}/display/events", headers=R)).json()
    assert r["status"] == "waiting" and 0 < r["expires_in"] <= 300
    assert "state" not in r                       # nothing about any child before a phone claims it
    assert (await client.get(f"{V1}/display/events")).status_code == 401
    assert (await client.get(f"{V1}/display/events", headers=H("not-a-secret"))).status_code == 401


@pytest.mark.asyncio
async def test_claim_binds_once_and_rejects_wrong_reused_and_expired_codes(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    url = f"{V1}/practice-stations/{st.id}/display/claim"
    wrong = await client.post(url, headers=S, json={"code": "000000"})
    assert wrong.status_code == 400 and wrong.json()["error"] == "BAD_CODE"
    assert (await client.post(url, headers=S, json={"code": "12"})).status_code == 422          # not six digits

    code, R, rid = await _pair(client)
    assert (await client.post(url, headers=S, json={"code": code})).status_code == 200
    assert (await client.get(f"{V1}/display/events", headers=R)).json()["status"] == "active"
    again = await client.post(url, headers=S, json={"code": code})                              # a code works once
    assert again.status_code == 400 and again.json()["error"] == "BAD_CODE"

    code2, R2, rid2 = await _pair(client)
    row = await db.get(DisplayReceiver, uuid.UUID(rid2))
    row.code_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db.commit()
    assert (await client.post(url, headers=S, json={"code": code2})).status_code == 400          # expired
    assert (await client.get(f"{V1}/display/events", headers=R2)).json()["status"] == "expired"


@pytest.mark.asyncio
async def test_wrong_codes_are_rate_limited(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    url = f"{V1}/practice-stations/{st.id}/display/claim"
    codes = [await client.post(url, headers=S, json={"code": "000000"}) for _ in range(9)]
    assert [r.status_code for r in codes[:8]] == [400] * 8 and codes[8].status_code == 429


@pytest.mark.asyncio
async def test_phone_events_reach_the_receiver_in_order_and_the_screen_is_rebuilt_from_state(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    assert (await pub(client, sid, S, "SHOW_QUESTION", question_id="q1", text="12 + 15 = ?", position=1, total=4)).json() == {"seq": 1}
    assert (await pub(client, sid, S, "SHOW_HINT", text="Add the ones first.", round=1, of=4)).json() == {"seq": 2}
    r = (await client.get(f"{V1}/display/events?after=0", headers=R)).json()
    assert r["status"] == "active" and r["seq"] == 2 and [e["type"] for e in r["events"]] == ["SHOW_QUESTION", "SHOW_HINT"]
    assert r["state"]["question"]["text"] == "12 + 15 = ?" and r["state"]["hint"]["round"] == 1 and r["state"]["view"] == "question"
    assert r["stale"] is False and r["phone_age_s"] <= 2
    # a screen that reconnects later still gets the whole picture from `state`, whatever it missed
    assert (await client.get(f"{V1}/display/events?after=2", headers=R)).json()["events"] == []
    await pub(client, sid, S, "FOCUS_MODE")
    s = (await client.get(f"{V1}/display/events?after=2", headers=R)).json()["state"]
    assert s["view"] == "focus" and s["hint"] is None and s["question"]["text"] == "12 + 15 = ?"     # focus keeps the question, drops the rest
    await pub(client, sid, S, "SHOW_QUESTION", text="Next one")
    s = (await client.get(f"{V1}/display/events", headers=R)).json()["state"]
    assert s["question"]["text"] == "Next one" and s["hint"] is None and s["view"] == "question"


@pytest.mark.asyncio
async def test_events_are_checked_against_a_fixed_shape(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    for type_, payload in [("DROP_TABLE", {}), ("SHOW_QUESTION", {"text": ""}), ("SHOW_QUESTION", {"text": "x" * 1001}),
                           ("SHOW_QUESTION", {"text": "ok", "html": "<script>"}), ("MODE_CHANGE", {"mode": "exam"}), ("SHOW_HINT", {})]:
        r = await pub(client, sid, S, type_, **payload)
        assert r.status_code == 422 and r.json()["error"] == "BAD_EVENT", (type_, payload)
    assert (await client.get(f"{V1}/display/events", headers=R)).json()["seq"] == 0         # none of them got through


@pytest.mark.asyncio
async def test_assessment_never_shows_hints_or_answers(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    await pub(client, sid, S, "SHOW_QUESTION", text="Q")
    await pub(client, sid, S, "SHOW_HINT", text="a clue already on screen")
    await pub(client, sid, S, "SHOW_ANSWER", answer="27")
    await pub(client, sid, S, "MODE_CHANGE", mode="assessment")
    s0 = (await client.get(f"{V1}/display/events", headers=R)).json()["state"]
    assert s0["hint"] is None and s0["answer"] is None and s0["question"]["text"] == "Q"      # switching to an assessment clears help already shown
    for type_, payload in [("SHOW_HINT", {"text": "a clue"}), ("SHOW_ANSWER", {"answer": "27"})]:
        r = await pub(client, sid, S, type_, **payload)
        assert r.status_code == 409 and r.json()["error"] == "NOT_ALLOWED_IN_ASSESSMENT"
    s = (await client.get(f"{V1}/display/events", headers=R)).json()["state"]
    assert s["hint"] is None and s["answer"] is None and s["mode"] == "assessment"
    await pub(client, sid, S, "MODE_CHANGE", mode="homework")
    assert (await pub(client, sid, S, "SHOW_HINT", text="a clue")).status_code == 200


@pytest.mark.asyncio
async def test_another_household_cannot_read_or_write_this_screen(client: AsyncClient, db: AsyncSession):
    S1, sid1, R1 = await _connected(client, db)
    S2, sid2, R2 = await _connected(client, db)
    await pub(client, sid1, S1, "SHOW_QUESTION", text="Family one's private question")
    await pub(client, sid2, S2, "SHOW_QUESTION", text="Family two's question")
    r1 = (await client.get(f"{V1}/display/events", headers=R1)).json()
    r2 = (await client.get(f"{V1}/display/events", headers=R2)).json()
    assert r1["state"]["question"]["text"] == "Family one's private question" and r2["state"]["question"]["text"] == "Family two's question"
    assert "Family one" not in str(r2)
    # a phone credential only works on its own station, and a receiver secret is no phone credential
    assert (await pub(client, sid1, S2, "SHOW_QUESTION", text="intruder")).status_code == 404
    assert (await client.get(f"{V1}/practice-stations/{sid1}/display", headers=S2)).status_code == 404
    assert (await client.post(f"{V1}/practice-stations/{sid1}/display/events", headers=R2, json={"type": "FOCUS_MODE"})).status_code in (401, 403, 404)
    assert (await client.post(f"{V1}/practice-stations/{sid1}/display/disconnect", headers=S2)).status_code == 404
    assert (await client.get(f"{V1}/display/events", headers=R1)).json()["state"]["question"]["text"] == "Family one's private question"


@pytest.mark.asyncio
async def test_a_new_claim_replaces_the_old_screen(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    url = f"{V1}/practice-stations/{st.id}/display/claim"
    c1, R1, _ = await _pair(client)
    await client.post(url, headers=S, json={"code": c1})
    c2, R2, _ = await _pair(client)
    await client.post(url, headers=S, json={"code": c2})
    assert (await client.get(f"{V1}/display/events", headers=R1)).status_code == 401        # the old screen is cut off
    assert (await client.get(f"{V1}/display/events", headers=R2)).json()["status"] == "active"


@pytest.mark.asyncio
async def test_disconnect_clears_the_picture_and_cuts_the_screen_off(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    await pub(client, sid, S, "SHOW_QUESTION", text="Private homework text")
    assert (await client.post(f"{V1}/practice-stations/{sid}/display/disconnect", headers=S)).json() == {"connected": False}
    r = await client.get(f"{V1}/display/events", headers=R)
    assert r.status_code == 401 and r.json()["error"] == "RECEIVER_REVOKED"
    st = await db.get(DisplayState, sid, populate_existing=True)
    assert st.state["view"] == "ended" and st.state["question"] is None                      # nothing of the child's work stays behind
    assert (await client.get(f"{V1}/practice-stations/{sid}/display", headers=S)).json()["claimed"] is False


@pytest.mark.asyncio
async def test_the_receiver_clears_when_the_phone_goes_quiet(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    await pub(client, sid, S, "SHOW_QUESTION", text="Q")
    st = await db.get(DisplayState, sid, populate_existing=True)
    st.phone_seen_at = datetime.now(timezone.utc) - timedelta(seconds=45)
    await db.commit()
    r = (await client.get(f"{V1}/display/events", headers=R)).json()
    assert r["stale"] is True and r["phone_age_s"] >= 45
    await client.post(f"{V1}/practice-stations/{sid}/display/ping", headers=S)               # the phone comes back
    assert (await client.get(f"{V1}/display/events", headers=R)).json()["stale"] is False


@pytest.mark.asyncio
async def test_phone_sees_whether_a_screen_is_connected(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    url = f"{V1}/practice-stations/{st.id}/display"
    assert (await client.get(url, headers=S)).json() == {"claimed": False, "connected": False, "receiver_age_s": None}
    code, R, _ = await _pair(client)
    await client.post(f"{url}/claim", headers=S, json={"code": code})
    j = (await client.get(url, headers=S)).json()
    assert j["claimed"] is True and j["connected"] is True


@pytest.mark.asyncio
async def test_long_poll_waits_then_returns_the_moment_an_event_arrives(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    t0 = time.monotonic()
    quiet = (await client.get(f"{V1}/display/events?after=0&wait=1", headers=R)).json()
    assert quiet["events"] == [] and quiet["seq"] == 0 and time.monotonic() - t0 >= 0.9        # held for the wait, then an unchanged answer

    async def later():
        await asyncio.sleep(0.6)
        await pub(client, sid, S, "SHOW_QUESTION", text="Hello")

    t0 = time.monotonic()
    poll, _ = await asyncio.gather(client.get(f"{V1}/display/events?after=0&wait=10", headers=R), later())
    j = poll.json()
    assert j["seq"] == 1 and j["state"]["question"]["text"] == "Hello" and time.monotonic() - t0 < 5   # did not wait the full ten seconds


@pytest.mark.asyncio
async def test_old_events_are_dropped_and_the_screen_still_catches_up(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    await pub(client, sid, S, "SHOW_QUESTION", text="First")
    old = (await db.execute(select(DisplayEvent).where(DisplayEvent.station_id == sid))).scalars().one()
    old.created_at = datetime.now(timezone.utc) - timedelta(minutes=11)
    await db.commit()
    await pub(client, sid, S, "SHOW_HINT", text="A clue")
    left = (await db.execute(select(DisplayEvent).where(DisplayEvent.station_id == sid))).scalars().all()
    assert [e.seq for e in left] == [2]                                                     # the 11-minute-old event is gone
    r = (await client.get(f"{V1}/display/events?after=0", headers=R)).json()
    assert r["state"]["question"]["text"] == "First" and r["state"]["hint"]["text"] == "A clue"   # but the picture is complete


@pytest.mark.asyncio
async def test_a_waiting_receiver_is_told_the_moment_the_phone_goes_stale(client: AsyncClient, db: AsyncSession):
    S, sid, R = await _connected(client, db)
    await pub(client, sid, S, "SHOW_QUESTION", text="Q")
    seq = (await client.get(f"{V1}/display/events", headers=R)).json()["seq"]
    st = await db.get(DisplayState, sid, populate_existing=True)
    st.phone_seen_at = datetime.now(timezone.utc) - timedelta(seconds=28)          # 3 seconds from being stale
    await db.commit()
    t0 = time.monotonic()
    j = (await client.get(f"{V1}/display/events?after={seq}&wait=20", headers=R)).json()
    assert j["stale"] is True and time.monotonic() - t0 < 8                         # not held for the full 20 seconds


# ─── The child's page with the wrong spot circled ────────────────────────────

from app import display_events as _ev  # noqa: E402
from app.exceptions import ACIError  # noqa: E402

_JPEG = "data:image/jpeg;base64," + "A" * 200


def test_the_marked_picture_is_only_a_small_jpeg_data_url():
    assert _ev.validate("SHOW_MARK", {"image": _JPEG, "caption": "Check: 65"})["caption"] == "Check: 65"
    for bad in ("http://example.com/x.jpg", "data:text/html;base64," + "A" * 200, "data:image/jpeg;base64,<script>" + "A" * 50,
                "data:image/jpeg;base64," + "A" * 150001, "javascript:alert(1)"):
        with pytest.raises(ACIError):
            _ev.validate("SHOW_MARK", {"image": bad})
    with pytest.raises(ACIError):
        _ev.validate("SHOW_MARK", {"image": _JPEG, "extra": 1})


def test_the_picture_goes_away_with_the_question_and_never_shows_in_an_assessment():
    s = _ev.apply(None, "SHOW_QUESTION", {"text": "q"})
    s = _ev.apply(s, "SHOW_MARK", {"image": _JPEG, "caption": None})
    assert s["mark"]["image"] == _JPEG
    assert _ev.apply(s, "SHOW_QUESTION", {"text": "next"})["mark"] is None
    assert _ev.apply(s, "FOCUS_MODE", {})["mark"] is None
    assert _ev.apply(s, "WAIT_FOR_ANSWER", {})["mark"] is None
    assert _ev.apply(s, "SESSION_END", {})["mark"] is None
    assert _ev.apply(s, "MODE_CHANGE", {"mode": "assessment"})["mark"] is None
    with pytest.raises(ACIError):
        _ev.apply(_ev.apply(None, "MODE_CHANGE", {"mode": "assessment"}), "SHOW_MARK", {"image": _JPEG})


# ─── Nearby screens: pick a screen from a list instead of typing its code ──────


async def _no_screens(db: AsyncSession) -> None:
    """Earlier tests leave screens waiting on the same (test) network: start these from a clean list."""
    await db.execute(delete(DisplayReceiver))
    await db.commit()

@pytest.mark.asyncio
async def test_a_phone_sees_screens_on_its_network_and_claims_one_by_pick(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _no_screens(db)
    pair = (await client.post(f"{V1}/display/pairing")).json()
    assert pair["label"]                                                    # the screen shows a friendly name
    near = (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json()["screens"]
    assert [n["id"] for n in near] == [pair["receiver_id"]] and near[0]["label"] == pair["label"]
    assert "code" not in near[0] and "secret" not in near[0]                # the list never leaks the code or the secret
    r = await client.post(f"{V1}/practice-stations/{st.id}/display/claim", headers=S, json={"receiver_id": near[0]["id"]})
    assert r.json() == {"connected": True}
    assert (await client.get(f"{V1}/display/events", headers=H(pair["secret"]))).json()["status"] == "active"
    assert (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json()["screens"] == []   # taken: no longer offered


@pytest.mark.asyncio
async def test_a_screen_on_another_network_is_not_offered_or_claimable(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _no_screens(db)
    pair = (await client.post(f"{V1}/display/pairing")).json()
    row = (await db.execute(select(DisplayReceiver).where(DisplayReceiver.id == uuid.UUID(pair["receiver_id"])))).scalar_one()
    row.net_hash = "someone-elses-network"
    await db.commit()
    assert (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json()["screens"] == []
    r = await client.post(f"{V1}/practice-stations/{st.id}/display/claim", headers=S, json={"receiver_id": pair["receiver_id"]})
    assert r.status_code == 400 and r.json()["error"] == "BAD_CODE"
    # the code still works from anywhere, which is the fallback
    assert (await client.post(f"{V1}/practice-stations/{st.id}/display/claim", headers=S, json={"code": pair["code"]})).status_code == 200


@pytest.mark.asyncio
async def test_claim_needs_exactly_one_of_code_or_pick_and_nearby_can_be_switched_off(client: AsyncClient, db: AsyncSession, monkeypatch):
    P, kid, st, qs, S = await _four_question_world(client, db)
    url = f"{V1}/practice-stations/{st.id}/display/claim"
    pair = (await client.post(f"{V1}/display/pairing")).json()
    assert (await client.post(url, headers=S, json={})).status_code == 400
    assert (await client.post(url, headers=S, json={"code": pair["code"], "receiver_id": pair["receiver_id"]})).status_code == 400
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "display_nearby", False)
    assert (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json()["screens"] == []
    assert (await client.post(url, headers=S, json={"receiver_id": pair["receiver_id"]})).status_code == 400
    assert (await client.post(url, headers=S, json={"code": pair["code"]})).status_code == 200


@pytest.mark.asyncio
async def test_nearby_is_off_behind_an_untrusted_proxy(client: AsyncClient, db: AsyncSession, monkeypatch):
    """In production with no trusted proxy hops, every family would look like it shares one address: so nothing is offered."""
    P, kid, st, qs, S = await _four_question_world(client, db)
    await client.post(f"{V1}/display/pairing")
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "environment", "production")
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 0)
    assert (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json()["screens"] == []


def test_ipv6_devices_in_one_home_share_a_network_key_and_ipv4_is_untouched():
    from app.routers.display import _net_key
    assert _net_key("2401:4900:883a:5262:f097:2763:17a8:d4a3") == _net_key("2401:4900:883a:5262:1111:2222:3333:4444")   # same /64
    assert _net_key("2401:4900:883a:5263::1") != _net_key("2401:4900:883a:5262::1")                                      # another block
    assert _net_key("49.37.1.2") == "49.37.1.2" and _net_key("::ffff:49.37.1.2") == "49.37.1.2"
    assert _net_key("unknown") == "unknown"


@pytest.mark.asyncio
async def test_nearby_says_when_a_screen_is_waiting_on_another_network(client: AsyncClient, db: AsyncSession):
    P, kid, st, qs, S = await _four_question_world(client, db)
    await _no_screens(db)
    assert (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json() == {"elsewhere": False, "screens": []}
    pair = (await client.post(f"{V1}/display/pairing")).json()
    row = (await db.execute(select(DisplayReceiver).where(DisplayReceiver.id == uuid.UUID(pair["receiver_id"])))).scalar_one()
    row.net_hash = "another-network"
    await db.commit()
    j = (await client.get(f"{V1}/practice-stations/{st.id}/display/nearby", headers=S)).json()
    assert j["screens"] == [] and j["elsewhere"] is True                    # a hint only: no name, id or code of that screen
