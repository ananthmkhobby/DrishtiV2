"""QR registration, the code -> device link, the WhatsApp lock and webhook, and the dev simulator."""
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.exceptions import ACIError
from app.main import app
from app.models.child import Child
from app.models.teacher import Teacher
from app.routers import onboarding
from app.security import create_device_token, hash_link_code

V1 = "/v1"
SECRET = "whatsapp-app-secret"


def use_settings(**kw):
    kw.setdefault("skip_auth", False)
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **kw)


@pytest.fixture(autouse=True)
def reset():
    onboarding._SIGNUPS.clear()
    use_settings()
    yield
    app.dependency_overrides.pop(get_settings, None)


def new_phone() -> str:
    return "9" + str(uuid.uuid4().int)[:9]  # 10 digits, unique per test


def body(phone: str | None = None, **over) -> dict:
    b = {
        "name": "Priya Raman", "place": "Chennai", "phone": phone or new_phone(),
        "accepted_terms": True, "accepted_privacy": True,
        "children": [{"name": "Asha", "age": 8, "grade": "3", "school": "Demo School"}],
    }
    b.update(over)
    return b


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def wa_payload(sender: str) -> dict:
    return {"entry": [{"changes": [{"value": {"messages": [{"from": sender, "text": {"body": "Hi"}}]}}]}]}


def signed(payload: dict, secret: str = SECRET) -> tuple[bytes, dict]:
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {"X-Hub-Signature-256": sig, "Content-Type": "application/json"}


async def register_and_link(client: AsyncClient, phone: str | None = None):
    phone = phone or new_phone()
    r = await client.post(f"{V1}/register", json=body(phone))
    assert r.status_code == 201, r.text
    code = r.json()["code"]
    link = await client.post(f"{V1}/auth/link", json={"code": code})
    assert link.status_code == 200, link.text
    return "91" + phone, code, link.json()["access_token"]


# ─── phone normalising ────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("98765 43210", "919876543210"),
    ("+91 98765-43210", "919876543210"),
    ("0091 9876543210", "919876543210"),
    ("919876543210", "919876543210"),
    ("+1 (415) 555-2671", "14155552671"),
])
def test_normalise_phone(raw, want):
    assert onboarding.normalise_phone(raw, "91") == want


@pytest.mark.parametrize("raw", ["12345", "abc", "", "1" * 16])
def test_normalise_phone_rejects_bad_numbers(raw):
    with pytest.raises(ACIError) as e:
        onboarding.normalise_phone(raw, "91")
    assert e.value.error == "INVALID_PHONE"


# ─── POST /register ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_register_creates_family_and_returns_code(client: AsyncClient, db: AsyncSession):
    use_settings(whatsapp_number="919000000000")
    phone = new_phone()
    r = await client.post(f"{V1}/register", json=body(phone, children=[
        {"name": "Asha", "age": 8, "grade": "3", "school": "DPS"},
        {"name": "Ben", "age": 11, "grade": "6", "school": "DPS"},
    ]))
    assert r.status_code == 201
    out = r.json()
    assert len(out["code"]) == 8
    assert out["whatsapp_number"] == "919000000000"
    assert out["whatsapp_link"] == "https://wa.me/919000000000?text=Hi"

    parent = (await db.execute(select(Teacher).where(Teacher.phone == "91" + phone))).scalar_one()
    assert parent.email is None and parent.password_hash is None
    assert parent.place == "Chennai"
    assert parent.accepted_terms_at and parent.accepted_privacy_at
    assert parent.whatsapp_verified_at is None
    assert parent.link_code_hash == hash_link_code(out["code"])  # only the hash is stored
    kids = (await db.execute(select(Child).where(Child.parent_id == parent.id).order_by(Child.name))).scalars().all()
    assert [(k.name, k.age, k.grade, k.school) for k in kids] == [("Asha", 8, "3", "DPS"), ("Ben", 11, "6", "DPS")]
    assert kids[0].avatar != kids[1].avatar


@pytest.mark.asyncio
async def test_register_without_whatsapp_number_has_no_link(client: AsyncClient):
    r = await client.post(f"{V1}/register", json=body())
    assert r.json()["whatsapp_link"] == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("flags", [(False, True), (True, False), (False, False)])
async def test_register_requires_both_consents(client: AsyncClient, flags):
    r = await client.post(f"{V1}/register", json=body(accepted_terms=flags[0], accepted_privacy=flags[1]))
    assert r.status_code == 422 and r.json()["error"] == "CONSENT_REQUIRED"


@pytest.mark.asyncio
async def test_register_rejects_duplicate_phone_in_any_format(client: AsyncClient):
    phone = new_phone()
    assert (await client.post(f"{V1}/register", json=body(phone))).status_code == 201
    for again in (phone, f"+91 {phone[:5]} {phone[5:]}", "91" + phone):
        r = await client.post(f"{V1}/register", json=body(again))
        assert r.status_code == 409 and r.json()["error"] == "PHONE_REGISTERED"


@pytest.mark.asyncio
async def test_register_rejects_bad_phone(client: AsyncClient):
    r = await client.post(f"{V1}/register", json=body("12345678"))  # 8 digits: no country code, too short
    assert r.status_code == 422 and r.json()["error"] == "INVALID_PHONE"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    {"children": []},
    {"children": [{"name": "A", "age": 1, "grade": "1", "school": "S"}]},
    {"children": [{"name": "A", "age": 20, "grade": "1", "school": "S"}]},
    {"children": [{"name": "  ", "age": 8, "grade": "1", "school": "S"}]},
    {"children": [{"name": "A", "age": 8, "grade": "1", "school": ""}]},
    {"children": [{"name": "A", "age": 8, "grade": "1", "school": "S"}] * 9},
    {"name": "   "},
    {"place": ""},
])
async def test_register_validates_input(client: AsyncClient, bad):
    assert (await client.post(f"{V1}/register", json=body(**bad))).status_code == 422


@pytest.mark.asyncio
async def test_register_is_rate_limited_per_ip(client: AsyncClient):
    for _ in range(10):
        assert (await client.post(f"{V1}/register", json=body())).status_code == 201
    r = await client.post(f"{V1}/register", json=body())
    assert r.status_code == 429 and r.json()["error"] == "TOO_MANY_REQUESTS"


@pytest.mark.asyncio
async def test_failed_registration_does_not_use_up_the_rate_limit(client: AsyncClient):
    for _ in range(12):
        await client.post(f"{V1}/register", json=body(accepted_terms=False))
    assert (await client.post(f"{V1}/register", json=body())).status_code == 201


@pytest.mark.asyncio
async def test_register_code_lifetime_follows_settings(client: AsyncClient):
    use_settings(registration_code_ttl_hours=2)
    r = await client.post(f"{V1}/register", json=body())
    left = datetime.fromisoformat(r.json()["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(hours=1, minutes=55) < left <= timedelta(hours=2)


# ─── the code, and the lock until WhatsApp ────────────────────────────────────

@pytest.mark.asyncio
async def test_code_links_a_device_once(client: AsyncClient):
    _, code, _ = await register_and_link(client)
    again = await client.post(f"{V1}/auth/link", json={"code": code})
    assert again.status_code == 401 and again.json()["error"] == "INVALID_LINK_CODE"


@pytest.mark.asyncio
async def test_code_is_case_insensitive(client: AsyncClient):
    phone = new_phone()
    code = (await client.post(f"{V1}/register", json=body(phone))).json()["code"]
    assert (await client.post(f"{V1}/auth/link", json={"code": code.lower()})).status_code == 200


@pytest.mark.asyncio
async def test_expired_code_is_refused(client: AsyncClient, db: AsyncSession):
    phone = new_phone()
    code = (await client.post(f"{V1}/register", json=body(phone))).json()["code"]
    parent = (await db.execute(select(Teacher).where(Teacher.phone == "91" + phone))).scalar_one()
    parent.link_code_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await db.commit()
    r = await client.post(f"{V1}/auth/link", json={"code": code})
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_unverified_device_is_locked_out_of_everything_but_status(client: AsyncClient):
    _, _, token = await register_and_link(client)
    locked = await client.get(f"{V1}/children", headers=auth(token))
    assert locked.status_code == 403 and locked.json()["error"] == "WHATSAPP_REQUIRED"
    st = await client.get(f"{V1}/auth/device-status", headers=auth(token))
    assert st.status_code == 200 and st.json()["verified"] is False


@pytest.mark.asyncio
async def test_device_status_needs_a_token(client: AsyncClient):
    assert (await client.get(f"{V1}/auth/device-status")).status_code == 401


@pytest.mark.asyncio
async def test_whatsapp_hi_unlocks_the_device(client: AsyncClient, monkeypatch):
    use_settings(whatsapp_app_secret=SECRET)
    sent = []

    async def fake_reply(settings, to, text):
        sent.append((to, text))

    monkeypatch.setattr(onboarding, "_reply", fake_reply)
    sender, _, token = await register_and_link(client)

    raw, headers = signed(wa_payload(sender))
    assert (await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)).status_code == 200

    assert (await client.get(f"{V1}/auth/device-status", headers=auth(token))).json()["verified"] is True
    kids = await client.get(f"{V1}/children", headers=auth(token))
    assert kids.status_code == 200
    assert [(k["name"], k["age"], k["school"]) for k in kids.json()] == [("Asha", 8, "Demo School")]
    assert len(sent) == 1 and sent[0][0] == sender and "Asha" in sent[0][1] and "all set" in sent[0][1]


@pytest.mark.asyncio
async def test_second_hi_is_harmless_and_does_not_reset_the_time(client: AsyncClient, db: AsyncSession, monkeypatch):
    use_settings(whatsapp_app_secret=SECRET)
    replies = []

    async def fake_reply(settings, to, text):
        replies.append(text)

    monkeypatch.setattr(onboarding, "_reply", fake_reply)
    sender, _, _ = await register_and_link(client)
    for _ in range(2):
        raw, headers = signed(wa_payload(sender))
        await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)
    parent = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    first = parent.whatsapp_verified_at
    assert first is not None
    raw, headers = signed(wa_payload(sender))
    await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)
    await db.refresh(parent)
    assert parent.whatsapp_verified_at == first
    assert "already set up" in replies[-1]


@pytest.mark.asyncio
async def test_message_from_another_number_does_not_unlock(client: AsyncClient, monkeypatch):
    use_settings(whatsapp_app_secret=SECRET)
    replies = []

    async def fake_reply(settings, to, text):
        replies.append((to, text))

    monkeypatch.setattr(onboarding, "_reply", fake_reply)
    _, _, token = await register_and_link(client)
    stranger = "919" + str(uuid.uuid4().int)[:9]
    raw, headers = signed(wa_payload(stranger))
    assert (await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)).status_code == 200
    assert (await client.get(f"{V1}/auth/device-status", headers=auth(token))).json()["verified"] is False
    assert replies and replies[0][0] == stranger and "couldn't find" in replies[0][1]


@pytest.mark.asyncio
async def test_deactivated_family_cannot_be_unlocked(client: AsyncClient, db: AsyncSession):
    use_settings(whatsapp_app_secret=SECRET)
    sender, _, _ = await register_and_link(client)
    parent = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    parent.is_active = False
    await db.commit()
    raw, headers = signed(wa_payload(sender))
    await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)
    await db.refresh(parent)
    assert parent.whatsapp_verified_at is None


@pytest.mark.asyncio
async def test_family_without_phone_is_never_locked(client: AsyncClient, db: AsyncSession):
    """A guardian who was created the old way (email + password, no phone) keeps working."""
    t = Teacher(name="Old", email=f"{uuid.uuid4().hex[:8]}@example.com", password_hash="x", is_active=True)
    db.add(t)
    await db.commit()
    token = create_device_token(t.id)
    assert (await client.get(f"{V1}/children", headers=auth(token))).status_code == 200
    assert (await client.get(f"{V1}/auth/device-status", headers=auth(token))).json()["verified"] is True


# ─── webhook security ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_webhook_rejects_missing_and_wrong_signatures(client: AsyncClient):
    use_settings(whatsapp_app_secret=SECRET)
    sender, _, token = await register_and_link(client)
    raw = json.dumps(wa_payload(sender)).encode()
    assert (await client.post(f"{V1}/whatsapp/webhook", content=raw)).status_code == 403
    _, bad = signed(wa_payload(sender), secret="not-the-secret")
    assert (await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=bad)).status_code == 403
    tampered, headers = signed(wa_payload(sender))
    assert (await client.post(f"{V1}/whatsapp/webhook", content=tampered + b" ", headers=headers)).status_code == 403
    assert (await client.get(f"{V1}/auth/device-status", headers=auth(token))).json()["verified"] is False


@pytest.mark.asyncio
async def test_webhook_refuses_unsigned_calls_outside_development(client: AsyncClient):
    use_settings(environment="production", whatsapp_app_secret="")
    r = await client.post(f"{V1}/whatsapp/webhook", json=wa_payload("919999999999"))
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_webhook_in_development_accepts_unsigned_calls(client: AsyncClient):
    use_settings(environment="development", whatsapp_app_secret="")
    assert (await client.post(f"{V1}/whatsapp/webhook", json=wa_payload("919999999999"))).status_code == 200


@pytest.mark.asyncio
async def test_webhook_ignores_payloads_that_are_not_messages(client: AsyncClient):
    use_settings(whatsapp_app_secret=SECRET)
    for payload in ({}, {"entry": []}, {"entry": [{"changes": [{"value": {"statuses": [{"id": "x"}]}}]}]}):
        raw, headers = signed(payload)
        r = await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)
        assert r.status_code == 200


@pytest.mark.asyncio
async def test_webhook_rejects_non_json(client: AsyncClient):
    use_settings(whatsapp_app_secret=SECRET)
    raw = b"not json"
    sig = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    r = await client.post(f"{V1}/whatsapp/webhook", content=raw, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_webhook_verification_handshake(client: AsyncClient):
    use_settings(whatsapp_verify_token="my-token")
    ok = await client.get(f"{V1}/whatsapp/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "my-token", "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    for params in (
        {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"},
        {"hub.mode": "other", "hub.verify_token": "my-token", "hub.challenge": "1"},
        {},
    ):
        assert (await client.get(f"{V1}/whatsapp/webhook", params=params)).status_code == 403


@pytest.mark.asyncio
async def test_webhook_verification_refused_when_no_token_configured(client: AsyncClient):
    use_settings(whatsapp_verify_token="")
    r = await client.get(f"{V1}/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_failed_whatsapp_reply_does_not_break_the_unlock(client: AsyncClient, db: AsyncSession, monkeypatch):
    """The reply goes out over the network; if Meta is down the parent must still be verified."""
    use_settings(whatsapp_app_secret=SECRET, whatsapp_access_token="t", whatsapp_phone_number_id="1")

    class Boom:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): raise RuntimeError("network down")

    monkeypatch.setattr(onboarding.httpx, "AsyncClient", Boom)
    sender, _, _ = await register_and_link(client)
    raw, headers = signed(wa_payload(sender))
    assert (await client.post(f"{V1}/whatsapp/webhook", content=raw, headers=headers)).status_code == 200
    parent = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    assert parent.whatsapp_verified_at is not None


@pytest.mark.asyncio
async def test_reply_is_sent_to_the_graph_api_with_the_bearer_token(monkeypatch):
    calls = []

    class Resp:
        def raise_for_status(self): ...

    class Fake:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, headers=None, json=None):
            calls.append((url, headers, json))
            return Resp()

    monkeypatch.setattr(onboarding.httpx, "AsyncClient", Fake)
    s = Settings(_env_file=None, whatsapp_access_token="tok", whatsapp_phone_number_id="555")
    await onboarding._reply(s, "919876543210", "hello")
    url, headers, payload = calls[0]
    assert url.endswith("/555/messages") and headers["Authorization"] == "Bearer tok"
    assert payload["to"] == "919876543210" and payload["text"]["body"] == "hello"


@pytest.mark.asyncio
async def test_reply_is_skipped_without_credentials(monkeypatch):
    class Never:
        def __init__(self, *a, **k): raise AssertionError("must not call the network")

    monkeypatch.setattr(onboarding.httpx, "AsyncClient", Never)
    await onboarding._reply(Settings(_env_file=None), "919876543210", "hello")


# ─── dev simulator ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dev_simulate_unlocks_in_development(client: AsyncClient):
    use_settings(environment="development")
    sender, _, token = await register_and_link(client)
    r = await client.post(f"{V1}/whatsapp/dev-simulate", json={"phone": f"+{sender[:2]} {sender[2:]}"})
    assert r.json() == {"verified": True}
    assert (await client.get(f"{V1}/children", headers=auth(token))).status_code == 200


@pytest.mark.asyncio
async def test_dev_simulate_unknown_number_is_not_verified(client: AsyncClient):
    use_settings(environment="development")
    r = await client.post(f"{V1}/whatsapp/dev-simulate", json={"phone": "9812345678"})
    assert r.json() == {"verified": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("env", ["production", "staging", "test"])
async def test_dev_simulate_is_hidden_outside_development(client: AsyncClient, env):
    use_settings(environment=env)
    r = await client.post(f"{V1}/whatsapp/dev-simulate", json={"phone": "9812345678"})
    assert r.status_code == 404


# ─── Twilio (WhatsApp sandbox) ────────────────────────────────────────────────

TW_TOKEN = "twilio-auth-token"
TW_URL = "https://abc123.ngrok-free.app/v1/whatsapp/twilio"


def twilio_call(sender_digits: str, text: str = "Hi", token: str = TW_TOKEN, url: str = TW_URL) -> tuple[dict, dict]:
    """A form post signed the way Twilio signs it."""
    form = {"From": f"whatsapp:+{sender_digits}", "To": "whatsapp:+14155238886", "Body": text, "MessageSid": "SM1", "NumMedia": "0"}
    return form, {"X-Twilio-Signature": onboarding.twilio_signature(token, url, form)}


@pytest.mark.asyncio
async def test_twilio_hi_unlocks_the_device_and_replies_in_the_response(client: AsyncClient):
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL)
    sender, _, token = await register_and_link(client)
    form, headers = twilio_call(sender)
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert "<Message>" in r.text and "Asha" in r.text and "all set" in r.text
    assert (await client.get(f"{V1}/auth/device-status", headers=auth(token))).json()["verified"] is True


@pytest.mark.asyncio
async def test_twilio_rejects_a_bad_or_missing_signature(client: AsyncClient, db: AsyncSession):
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL)
    sender, _, _ = await register_and_link(client)
    form, headers = twilio_call(sender)
    assert (await client.post(f"{V1}/whatsapp/twilio", data=form)).status_code == 403
    assert (await client.post(f"{V1}/whatsapp/twilio", data=form, headers={"X-Twilio-Signature": "nope"})).status_code == 403
    form2, h2 = twilio_call(sender, token="someone-elses-token")
    assert (await client.post(f"{V1}/whatsapp/twilio", data=form2, headers=h2)).status_code == 403
    form3, h3 = twilio_call(sender, url="https://evil.example/v1/whatsapp/twilio")
    assert (await client.post(f"{V1}/whatsapp/twilio", data=form3, headers=h3)).status_code == 403
    tampered = {**form, "Body": "changed"}
    assert (await client.post(f"{V1}/whatsapp/twilio", data=tampered, headers=headers)).status_code == 403
    parent = (await db.execute(select(Teacher).where(Teacher.phone == sender))).scalar_one()
    await db.refresh(parent)
    assert parent.whatsapp_verified_at is None


@pytest.mark.asyncio
async def test_twilio_without_a_token_is_refused_outside_development(client: AsyncClient):
    use_settings(environment="production")
    form, _ = twilio_call("919000000001")
    assert (await client.post(f"{V1}/whatsapp/twilio", data=form)).status_code == 403


@pytest.mark.asyncio
async def test_twilio_unknown_number_is_told_to_register(client: AsyncClient):
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL)
    form, headers = twilio_call("919888877776")
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert r.status_code == 200 and "couldn't find a Drishti registration" in r.text


@pytest.mark.asyncio
async def test_twilio_ignores_sms_and_escapes_the_reply(client: AsyncClient):
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL)
    form = {"From": "+919000000002", "Body": "Hi"}
    sig = {"X-Twilio-Signature": onboarding.twilio_signature(TW_TOKEN, TW_URL, form)}
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=sig)
    assert r.status_code == 200 and "<Message>" not in r.text
    assert "&amp;" in onboarding._twiml("Tom & Jerry's").body.decode()


@pytest.mark.asyncio
async def test_twilio_url_is_rebuilt_from_forwarded_headers_when_not_configured(client: AsyncClient):
    use_settings(twilio_auth_token=TW_TOKEN)  # no TWILIO_WEBHOOK_URL
    sender, _, _ = await register_and_link(client)
    form, headers = twilio_call(sender, url="https://abc123.ngrok-free.app/v1/whatsapp/twilio")
    headers.update({"X-Forwarded-Proto": "https", "X-Forwarded-Host": "abc123.ngrok-free.app"})
    assert (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_prefill_text_goes_into_the_whatsapp_link(client: AsyncClient):
    use_settings(whatsapp_number="14155238886", whatsapp_prefill="join happy-tiger")
    r = await client.post(f"{V1}/register", json=body())
    assert r.json()["whatsapp_link"] == "https://wa.me/14155238886?text=join%20happy-tiger"


@pytest.mark.asyncio
async def test_dev_simulator_refuses_calls_that_came_through_a_tunnel(client: AsyncClient):
    sender, _, _ = await register_and_link(client)
    use_settings(environment="development")
    ok = await client.post(f"{V1}/whatsapp/dev-simulate", json={"phone": sender})
    assert ok.status_code == 200
    via_tunnel = await client.post(f"{V1}/whatsapp/dev-simulate", json={"phone": sender}, headers={"X-Forwarded-For": "203.0.113.9"})
    assert via_tunnel.status_code == 404


# ─── Homework forwarded on WhatsApp ───────────────────────────────────────────

HW_TEXT = "Maths homework, due tomorrow\n1. 3/4 + 1/8\n2. Find the area of a 5 cm by 7 cm rectangle\n3. Solve 2x + 3 = 11"


async def verified_parent(client: AsyncClient):
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL)
    sender, _, token = await register_and_link(client)
    form, headers = twilio_call(sender)
    await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    return sender, token


@pytest.mark.asyncio
async def test_forwarded_homework_text_is_added_for_the_child(client: AsyncClient):
    sender, token = await verified_parent(client)
    form, headers = twilio_call(sender, text=HW_TEXT)
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert r.status_code == 200 and "Added" in r.text and "3 questions" in r.text and "Asha" in r.text
    # the child's tablet now has it
    kid = (await client.get(f"{V1}/children", headers=auth(token))).json()[0]["id"]
    hw = (await client.get(f"{V1}/kid/children/{kid}/homework", headers=auth(token))).json()["homework"]
    assert len(hw) == 1 and hw[0]["subject"] == "Maths"


@pytest.mark.asyncio
async def test_a_hello_is_not_homework(client: AsyncClient):
    sender, token = await verified_parent(client)
    form, headers = twilio_call(sender, text="thanks!")
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert "Added" not in r.text and "already set up" in r.text


@pytest.mark.asyncio
async def test_unverified_parent_cannot_add_homework_by_message(client: AsyncClient):
    use_settings(twilio_auth_token=TW_TOKEN, twilio_webhook_url=TW_URL)
    sender, _, _ = await register_and_link(client)
    form, headers = twilio_call(sender, text=HW_TEXT)  # their very first message is the homework
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert "Added" in r.text  # first message verifies AND is accepted: the phone is the registered one
    form2, h2 = twilio_call("919777766665", text=HW_TEXT)
    r2 = await client.post(f"{V1}/whatsapp/twilio", data=form2, headers=h2)
    assert "Added" not in r2.text and "couldn't find" in r2.text


@pytest.mark.asyncio
async def test_photo_without_account_sid_explains_what_is_missing(client: AsyncClient):
    sender, _ = await verified_parent(client)
    form, _ = twilio_call(sender, text="")
    form.update({"NumMedia": "1", "MediaUrl0": "https://api.twilio.com/2010-04-01/Accounts/AC1/Messages/MM1/Media/ME1", "MediaContentType0": "image/jpeg"})
    headers = {"X-Twilio-Signature": onboarding.twilio_signature(TW_TOKEN, TW_URL, form)}
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert "TWILIO_ACCOUNT_SID" in r.text


# ─── Parent-area sign-in with a WhatsApp code ─────────────────────────────────

@pytest.mark.asyncio
async def test_whatsapp_code_signs_the_parent_in_once(client: AsyncClient):
    import re
    sender, _ = await verified_parent(client)
    form, headers = twilio_call(sender, text="login")
    msg = (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).text
    code = re.search(r"code is (\d{6})", msg).group(1)
    wrong = "000000" if code != "000000" else "111111"
    assert (await client.post(f"{V1}/auth/whatsapp-login", json={"phone": sender, "code": wrong})).status_code == 401
    ok = await client.post(f"{V1}/auth/whatsapp-login", json={"phone": sender, "code": code})
    assert ok.status_code == 200
    kids = await client.get(f"{V1}/children", headers=auth(ok.json()["access_token"]))
    assert kids.status_code == 200 and kids.json()[0]["name"] == "Asha"
    assert (await client.get(f"{V1}/homework", headers=auth(ok.json()["access_token"]))).status_code == 200
    assert (await client.post(f"{V1}/auth/whatsapp-login", json={"phone": sender, "code": code})).status_code == 401  # one use


@pytest.mark.asyncio
async def test_login_code_is_locked_after_five_wrong_tries_and_needs_a_real_request(client: AsyncClient):
    import re
    sender, _ = await verified_parent(client)
    assert (await client.post(f"{V1}/auth/whatsapp-login", json={"phone": sender, "code": "123456"})).status_code == 401  # none issued
    form, headers = twilio_call(sender, text="login")
    code = re.search(r"code is (\d{6})", (await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)).text).group(1)
    for _ in range(5):
        await client.post(f"{V1}/auth/whatsapp-login", json={"phone": sender, "code": "999999" if code != "999999" else "888888"})
    assert (await client.post(f"{V1}/auth/whatsapp-login", json={"phone": sender, "code": code})).status_code == 401


@pytest.mark.asyncio
async def test_a_forwarded_school_note_becomes_one_homework_per_subject(client: AsyncClient):
    sender, token = await verified_parent(client)
    note = ("Dear Parent, HW (10-Dec-2026): (VI-A) - BIOLOGY : Read the chapter no - 7 and Hygiene (pg - 85 - 86) Disease. "
            "MATHS : Solve the odd number from Question 2, 3, 5 and 6 from exercise - 12 B. Regards, LITTLE FLOWER PUBLIC SCHOOL")
    form, headers = twilio_call(sender, text=note)
    r = await client.post(f"{V1}/whatsapp/twilio", data=form, headers=headers)
    assert "Added 2 homework" in r.text and "Biology" in r.text and "Exercise 12 B" in r.text
    kid = (await client.get(f"{V1}/children", headers=auth(token))).json()[0]["id"]
    hw = (await client.get(f"{V1}/kid/children/{kid}/homework", headers=auth(token))).json()["homework"]
    assert sorted(h["title"] for h in hw) == ["Biology: Chapter 7", "Maths: Exercise 12 B"]
