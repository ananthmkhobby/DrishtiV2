"""Registered tablets: linking records one, removing one cuts it off at once, and "sign out all" also catches tablets linked the old way."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.device import Device
from app.security import create_device_token, create_guardian_token
from tests.test_family import H, V1, _parent, real_auth  # noqa: F401


async def _link(client, P, label=None, ua="Mozilla/5.0 (iPad; CPU OS 17) AppleWebKit Safari/605"):
    code = (await client.post(f"{V1}/family/link-code", headers=P)).json()["code"]
    r = await client.post(f"{V1}/auth/link", json={"code": code, **({"label": label} if label else {})}, headers={"user-agent": ua})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


@pytest.mark.asyncio
async def test_linking_registers_a_tablet_the_parent_can_see_rename_and_remove(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    tok = await _link(client, P, label="Living room")
    kids = await client.get(f"{V1}/children", headers=H(tok))
    assert kids.status_code == 200
    listed = (await client.get(f"{V1}/family/devices", headers=P)).json()
    assert len(listed) == 1 and listed[0]["label"] == "Living room" and listed[0]["description"] == "iPad, Safari"
    did = listed[0]["id"]
    assert (await client.patch(f"{V1}/family/devices/{did}", headers=P, json={"label": "Kitchen iPad"})).json()["label"] == "Kitchen iPad"
    assert (await client.delete(f"{V1}/family/devices/{did}", headers=P)).status_code == 204
    gone = await client.get(f"{V1}/children", headers=H(tok))
    assert gone.status_code == 401 and gone.json()["error"] == "DEVICE_REMOVED"
    assert (await client.get(f"{V1}/family/devices", headers=P)).json() == []


@pytest.mark.asyncio
async def test_one_family_cannot_see_or_remove_anothers_tablet(client: AsyncClient, db: AsyncSession):
    a, b = await _parent(db), await _parent(db)
    Pa, Pb = H(create_guardian_token(a.id)), H(create_guardian_token(b.id))
    tok = await _link(client, Pa)
    did = (await client.get(f"{V1}/family/devices", headers=Pa)).json()[0]["id"]
    assert (await client.get(f"{V1}/family/devices", headers=Pb)).json() == []
    assert (await client.delete(f"{V1}/family/devices/{did}", headers=Pb)).status_code == 404
    assert (await client.patch(f"{V1}/family/devices/{did}", headers=Pb, json={"label": "x"})).status_code == 404
    assert (await client.get(f"{V1}/children", headers=H(tok))).status_code == 200          # still works for its own family
    assert (await client.get(f"{V1}/family/devices", headers=H(tok))).status_code in (401, 403)  # a tablet cannot manage tablets


@pytest.mark.asyncio
async def test_a_tablet_token_for_a_device_from_another_family_is_refused(client: AsyncClient, db: AsyncSession):
    a, b = await _parent(db), await _parent(db)
    d = Device(family_id=b.id, label="Theirs")
    db.add(d)
    await db.commit()
    forged = create_device_token(a.id, d.id)            # a's family, b's device id
    assert (await client.get(f"{V1}/children", headers=H(forged))).status_code == 401
    unknown = create_device_token(a.id, uuid.uuid4())
    assert (await client.get(f"{V1}/children", headers=H(unknown))).status_code == 401


@pytest.mark.asyncio
async def test_sign_out_all_cuts_off_old_style_and_registered_tablets_but_a_new_link_works(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    old_style = create_device_token(mum.id)              # linked before devices were registered: no device id
    registered = await _link(client, P)
    assert (await client.get(f"{V1}/children", headers=H(old_style))).status_code == 200
    await asyncio.sleep(1.1)                             # token issue time has one-second resolution
    assert (await client.post(f"{V1}/family/devices/sign-out-all", headers=P)).status_code == 204
    for t in (old_style, registered):
        r = await client.get(f"{V1}/children", headers=H(t))
        assert r.status_code == 401 and r.json()["error"] == "DEVICE_REMOVED"
    assert (await client.get(f"{V1}/family/devices", headers=P)).json() == []
    await asyncio.sleep(1.1)
    fresh = await _link(client, P, label="New tablet")
    assert (await client.get(f"{V1}/children", headers=H(fresh))).status_code == 200


@pytest.mark.asyncio
async def test_last_seen_is_kept_up_to_date_without_writing_on_every_request(client: AsyncClient, db: AsyncSession):
    mum = await _parent(db)
    P = H(create_guardian_token(mum.id))
    tok = await _link(client, P)
    d = (await db.execute(__import__("sqlalchemy").select(Device).where(Device.family_id == mum.id))).scalars().one()
    d.last_seen_at = datetime.now(timezone.utc) - timedelta(hours=2)
    await db.commit()
    assert (await client.get(f"{V1}/children", headers=H(tok))).status_code == 200
    await db.refresh(d)
    seen = d.last_seen_at if d.last_seen_at.tzinfo else d.last_seen_at.replace(tzinfo=timezone.utc)
    assert datetime.now(timezone.utc) - seen < timedelta(minutes=1)
