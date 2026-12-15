"""
Parent onboarding, in the order the parent lives it:

  1. POST /register              the QR in the box opens the web form; this saves the parent and children and
                                 returns the one-time code to type on the Drishti device.
  2. POST /auth/link             (auth.py) the device swaps that code for its token. Until step 3 the token is
                                 accepted only by GET /auth/device-status (see dependencies.get_principal).
  3. POST /whatsapp/webhook      the parent's first WhatsApp message to the Drishti number arrives from their
                                 registered phone; that marks the family verified and unlocks everything else.
"""
import base64
import hashlib
import secrets
import hmac
import re
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, Query, Request
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.config import Settings, get_settings
from app.dependencies import DB, AnyPrincipal, family_id
from app.exceptions import ACIError
from app.models.child import Child
from app.models.teacher import Teacher
from app.security import create_guardian_token, hash_link_code, new_link_code

log = logging.getLogger(__name__)
router = APIRouter(tags=["Onboarding"])

_AVATARS = ["star", "rocket", "fox", "owl", "turtle", "robot", "cat", "dino"]
_LOGIN_CODES: dict[str, list] = {}  # phone -> [code hash, expires (monotonic), wrong tries]; per-process, 10 minutes, one use
_LAST_ADDED: dict[str, list] = {}  # phone -> homework ids from their latest message, for "undo"
_LOGIN_WORDS = {"login", "log in", "signin", "sign in", "code", "otp"}
_SIGNUPS: dict[str, list[float]] = defaultdict(list)  # per-process; one IP may register 10 families an hour


def wa_link(settings: Settings) -> str:
    """The tap-to-chat link that opens WhatsApp with the first message already typed."""
    return f"https://wa.me/{settings.whatsapp_number}?text={quote(settings.whatsapp_prefill or 'Hi')}" if settings.whatsapp_number else ""


def normalise_phone(raw: str, default_cc: str) -> str:
    """Digits only with country code (what WhatsApp sends as `from`). A bare 10-digit number gets the default code."""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if raw.strip().startswith("00"):
        digits = digits[2:]
    if len(digits) == 10:
        digits = default_cc + digits
    if not 11 <= len(digits) <= 15:
        raise ACIError("INVALID_PHONE", "Enter a valid phone number with country code", 422)
    return digits


class ChildReg(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    age: int = Field(ge=2, le=19)
    grade: str = Field(min_length=1, max_length=20)
    school: str = Field(min_length=1, max_length=160)

    @field_validator("name", "grade", "school")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("required")
        return v


class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    place: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=7, max_length=24)
    accepted_terms: bool
    accepted_privacy: bool
    children: list[ChildReg] = Field(min_length=1, max_length=8)

    @field_validator("name", "place")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("required")
        return v


class RegisterOut(BaseModel):
    code: str
    expires_at: str
    whatsapp_number: str
    whatsapp_link: str


@router.post("/register", status_code=201, response_model=RegisterOut)
async def register(body: RegisterIn, request: Request, db: DB, settings: Settings = Depends(get_settings)):
    """Public. Creates the family and returns the code to type on the device."""
    if not (body.accepted_terms and body.accepted_privacy):
        raise ACIError("CONSENT_REQUIRED", "Please accept the Terms and Conditions and the Privacy Policy", 422)
    ip = request.client.host if request.client else "?"
    now = time.monotonic()
    _SIGNUPS[ip] = [t for t in _SIGNUPS[ip] if now - t < 3600]
    if len(_SIGNUPS[ip]) >= 10:
        raise ACIError("TOO_MANY_REQUESTS", "Too many sign-ups from here. Try again later.", 429)
    phone = normalise_phone(body.phone, settings.default_country_code)
    if (await db.execute(select(Teacher.id).where(Teacher.phone == phone))).first():
        raise ACIError("PHONE_REGISTERED", "This phone number is already registered", 409)

    when = datetime.now(timezone.utc)
    code = new_link_code()
    expires = when + timedelta(hours=settings.registration_code_ttl_hours)
    parent = Teacher(
        name=body.name, phone=phone, place=body.place, accepted_terms_at=when, accepted_privacy_at=when,
        link_code_hash=hash_link_code(code), link_code_expires_at=expires,
    )
    db.add(parent)
    await db.flush()
    for i, c in enumerate(body.children):
        db.add(Child(parent_id=parent.id, name=c.name, age=c.age, grade=c.grade, school=c.school,
                     avatar=_AVATARS[i % len(_AVATARS)]))
    await db.commit()
    _SIGNUPS[ip].append(now)
    number = settings.whatsapp_number
    return RegisterOut(
        code=code, expires_at=expires.isoformat(), whatsapp_number=number,
        whatsapp_link=wa_link(settings),
    )


@router.get("/auth/device-status")
async def device_status(db: DB, p: AnyPrincipal, settings: Settings = Depends(get_settings)):
    """The linked device polls this on the 'send Hi on WhatsApp' screen. The one call open to an unverified family."""
    parent = await db.get(Teacher, family_id(p))
    return {
        "verified": parent is None or parent.phone is None or parent.whatsapp_verified_at is not None,
        "whatsapp_number": settings.whatsapp_number,
        "whatsapp_link": wa_link(settings),
    }


# ─── WhatsApp (Meta Cloud API) ────────────────────────────────────────────────

@router.get("/whatsapp/webhook", response_class=PlainTextResponse)
async def whatsapp_verify(
    mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge"), settings: Settings = Depends(get_settings),
):
    """Meta calls this once when you save the webhook URL."""
    if mode == "subscribe" and settings.whatsapp_verify_token and hmac.compare_digest(token, settings.whatsapp_verify_token):
        return challenge
    raise ACIError("FORBIDDEN", "Verify token does not match", 403)


def _signature_ok(secret: str, raw: bytes, header: str) -> bool:
    want = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header or "")


async def _reply(settings: Settings, to: str, text: str) -> None:
    if not (settings.whatsapp_access_token and settings.whatsapp_phone_number_id):
        return
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(
                f"https://graph.facebook.com/v20.0/{settings.whatsapp_phone_number_id}/messages",
                headers={"Authorization": f"Bearer {settings.whatsapp_access_token}"},
                json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}},
            )
            r.raise_for_status()
    except Exception as exc:  # the unlock already happened; a lost greeting must not fail the webhook
        log.warning("WhatsApp reply failed: %s", exc)


async def decide_sender(db, phone: str) -> tuple[bool, str]:
    """Mark the family with this phone verified. Returns (found, the reply to send them)."""
    parent = (await db.execute(select(Teacher).where(Teacher.phone == phone))).scalars().first()
    if parent is None or not parent.is_active:
        return False, ("Hi! We couldn't find a Drishti registration for this number. "
                       "Scan the QR code in your Drishti box to register first.")
    first = parent.whatsapp_verified_at is None
    if first:
        parent.whatsapp_verified_at = datetime.now(timezone.utc)
        await db.commit()
    names = ", ".join(c for c in (await db.execute(select(Child.name).where(Child.parent_id == parent.id))).scalars())
    return True, (f"Hi {parent.name}! You're all set. Drishti is ready for {names}. It builds independent thinkers: it asks before it tells, and each week "
                  f"you'll see how much less help your child needed." if first
                  else f"Hi {parent.name}! Drishti is already set up for {names}. To add homework, forward the school's note, or send a line like "
                       f"\"Maths: chapter 5 fractions\" or \"Science: exercise 3 A, questions 1 to 5\".")


async def verify_sender(db, settings: Settings, phone: str) -> bool:
    """Meta Cloud API and the dev simulator: unlock the family, then send the reply as a separate message."""
    ok, text = await decide_sender(db, phone)
    await _reply(settings, phone, text)
    return ok


@router.post("/whatsapp/webhook")
async def whatsapp_incoming(request: Request, db: DB, settings: Settings = Depends(get_settings)):
    raw = await request.body()
    if settings.whatsapp_app_secret:
        if not _signature_ok(settings.whatsapp_app_secret, raw, request.headers.get("X-Hub-Signature-256", "")):
            raise ACIError("FORBIDDEN", "Bad signature", 403)
    elif not settings.is_development:
        raise ACIError("FORBIDDEN", "WHATSAPP_APP_SECRET is not configured", 403)
    try:
        payload = await request.json()
    except ValueError:
        raise ACIError("BAD_REQUEST", "Not JSON", 400)
    senders = {
        m.get("from") for e in payload.get("entry", []) for ch in e.get("changes", [])
        for m in ch.get("value", {}).get("messages", []) if m.get("from")
    }
    for phone in senders:
        await verify_sender(db, settings, phone)
    return {"ok": True}


# ─── WhatsApp through Twilio (sandbox or a real sender) ───────────────────────

def twilio_signature(token: str, url: str, params: dict[str, str]) -> str:
    """Twilio signs the full public URL followed by every POST field as name+value, sorted by name (HMAC-SHA1, base64)."""
    data = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()


def _public_url(request: Request, settings: Settings) -> str:
    if settings.twilio_webhook_url:
        return settings.twilio_webhook_url
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}{request.url.path}"


def _twiml(text: str = "") -> Response:
    body = f"<Response><Message>{escape(text)}</Message></Response>" if text else "<Response/>"
    return Response(content=f'<?xml version="1.0" encoding="UTF-8"?>{body}', media_type="application/xml")


@router.post("/whatsapp/twilio")
async def whatsapp_twilio(request: Request, db: DB, settings: Settings = Depends(get_settings)):
    """
    Twilio calls this for every WhatsApp message sent to our number. The first message from a registered parent's phone
    unlocks their tablet, and the answer goes back in this response, so no outbound call or credentials are needed.
    """
    form = {k: str(v) for k, v in (await request.form()).items()}
    if settings.twilio_auth_token:
        want = twilio_signature(settings.twilio_auth_token, _public_url(request, settings), form)
        if not hmac.compare_digest(want, request.headers.get("X-Twilio-Signature", "")):
            raise ACIError("FORBIDDEN", "Bad signature", 403)
    elif not settings.is_development:
        raise ACIError("FORBIDDEN", "TWILIO_AUTH_TOKEN is not configured", 403)
    sender = form.get("From", "")
    if not sender.startswith("whatsapp:"):
        return _twiml()  # SMS or anything else: not ours to answer
    try:
        phone = normalise_phone(sender.removeprefix("whatsapp:"), settings.default_country_code)
    except ACIError:
        return _twiml()
    ok, text = await decide_sender(db, phone)
    if not ok:
        return _twiml(text)
    parent = (await db.execute(select(Teacher).where(Teacher.phone == phone))).scalars().first()
    if (form.get("Body") or "").strip().lower().rstrip(".!") in _LOGIN_WORDS:
        code = f"{secrets.randbelow(10**6):06d}"
        _LOGIN_CODES[phone] = [hash_link_code(code), time.monotonic() + 600, 0]
        return _twiml(f"Your Drishti sign-in code is {code}. It works once, for 10 minutes. Don't share it.")
    if (form.get("Body") or "").strip().lower().rstrip(".!") in {"undo", "cancel", "remove"}:
        return _twiml(await _undo_last(db, parent))
    try:
        added = await _homework_from_message(db, settings, parent, form)
    except ACIError as exc:
        return _twiml(f"I couldn't add that: {exc.message}")
    return _twiml(added or text)


async def _undo_last(db, parent: Teacher) -> str:
    """Take back the homework added by this parent's latest message, as long as no child has started it."""
    from sqlalchemy import delete

    from app.models.practice_attempt import PracticeAttempt
    from app.models.practice_question import PracticeQuestion
    from app.models.practice_station import PracticeStation
    from app.models.session import Session

    ids = _LAST_ADDED.pop(parent.phone, [])
    if not ids:
        return "There's nothing to undo."
    started = (await db.execute(select(PracticeAttempt.id).where(PracticeAttempt.session_id.in_(ids)).limit(1))).first()
    if started:
        return "A child has already started that homework, so I've left it. You can remove it from the parent area."
    for model in (PracticeStation, PracticeQuestion):
        await db.execute(delete(model).where(model.session_id.in_(ids)))
    await db.execute(delete(Session).where(Session.id.in_(ids), Session.teacher_id == parent.id))
    await db.commit()
    return f"Done. I removed the {len(ids)} homework I just added."


async def _fetch_media(settings: Settings, form: dict[str, str]) -> tuple[bytes, str] | None:
    """The first attachment Twilio saw (photo or PDF). Twilio keeps it behind the account login."""
    if int(form.get("NumMedia", "0") or 0) < 1 or not form.get("MediaUrl0", "").startswith("https://api.twilio.com/"):
        return None
    if not settings.twilio_account_sid:
        raise ACIError("PHOTO_NEEDS_SETUP", "Photos need TWILIO_ACCOUNT_SID set on the Drishti box. Send the questions as text for now.", 400)
    async with httpx.AsyncClient(timeout=12, follow_redirects=True) as c:
        r = await c.get(form["MediaUrl0"], auth=(settings.twilio_account_sid, settings.twilio_auth_token))
        r.raise_for_status()
    if len(r.content) > 15 * 1024 * 1024:
        raise ACIError("FILE_TOO_LARGE", "That file is too big.", 400)
    return r.content, form.get("MediaContentType0", "")


async def _homework_from_message(db, settings: Settings, parent: Teacher, form: dict[str, str]) -> str | None:
    """A verified parent's message that looks like homework (text, photo or PDF) becomes homework. None = just a hello."""
    import asyncio

    from app.homework_text import guess_meta, non_homework_reason, pdf_text, split_questions
    from app.homework_from_note import build as build_from_note
    from app.school_note import parse_note
    from app.routers import family

    raw = (form.get("Body") or "").strip()
    from app import worksheet as ws_mod

    if ws_mod.looks_like_request(raw):   # "make a worksheet for Science chapter 2": written in the background, we say so now
        return await _worksheet_from_message(db, settings, parent, form, raw)
    media = await _fetch_media(settings, form)
    if media:
        data, _ctype = media
        if data[:5] == b"%PDF-":
            raw += "\n" + await asyncio.to_thread(pdf_text, data)
        elif data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
            raw += "\n" + (await family._scan_photo(data, settings)).text
        else:
            raise ACIError("UNSUPPORTED_FILE", "Send a photo (JPG or PNG), a PDF, or paste the text.", 400)
    kids = (await db.execute(select(Child).where(Child.parent_id == parent.id).order_by(Child.created_at))).scalars().all()
    child_id = kids[0].id if len(kids) == 1 else None
    who = kids[0].name if len(kids) == 1 else "all your children"
    note = parse_note(raw)
    if note.tasks:  # a school note: one homework per subject, questions pulled from the child's textbook when it is uploaded
        _, _, due = guess_meta(raw)
        built = await build_from_note(db, parent.id, kids, note.tasks, due, family)
        _LAST_ADDED[parent.phone] = built.homework_ids
        lines = "\n".join(f"• {m}" for m in built.lines)
        return f"Added {len(built.homework_ids)} homework for {who}:\n{lines}\nIt's on the tablet now. Reply UNDO to take it back."
    if (why := non_homework_reason(raw)):
        raise ACIError("NOT_HOMEWORK", why, 400)
    questions = split_questions(raw)
    if not media and len(questions) < 2 and len(raw) < 40:
        return None  # "Hi", "thanks": not homework
    if not questions:
        raise ACIError("NO_QUESTIONS", "I couldn't find any questions in that.", 400)
    title, subject, due = guess_meta(raw)
    body = family.HomeworkIn(
        child_id=child_id, title=title, subject=subject, due_on=due,
        questions=[family.QuestionIn(text=q) for q in questions],
    )
    await family._create_homework(db, parent.id, body)
    return (f"Added \"{title}\" ({subject}, {len(questions)} questions) for {who}"
            + (f", due {due.strftime('%a %d %b')}" if due else "") + ". It's on the tablet now.")


async def _worksheet_from_message(db, settings: Settings, parent: Teacher, form: dict[str, str], raw: str) -> str:
    """A worksheet request: from the named chapter of an uploaded book, or (with a photo or PDF attached) modelled on that paper."""
    from app import worksheet as ws_mod
    from app.routers import family
    from app.whatsapp_out import send_whatsapp

    kids = await ws_mod.kids_of(db, parent.id)
    req = ws_mod.parse_request(raw, [k.name for k in kids])

    async def tell(ws) -> None:
        if ws.status == "ready":
            await send_whatsapp(settings, parent.phone, f"Your worksheet is ready: \"{ws.title}\", {ws.question_count} questions with answers. "
                                "Open the parent area, Books, Worksheets to read it or print it.")
        else:
            await send_whatsapp(settings, parent.phone, f"I couldn't finish that worksheet. {ws.error or ''} Try again in a minute.")

    media = await _fetch_media(settings, form)
    if media:
        async def scan(b: bytes) -> str:
            return (await family._scan_photo(b, settings)).text

        ws = await ws_mod.start_model(db, settings, parent.id, [media], scan, req.subject, kids[0].grade if len(kids) == 1 and kids[0].grade else "",
                                      req.count if _COUNT_GIVEN.search(raw) else None, "Practice paper", kids[0].id if len(kids) == 1 else None, tell)
        return "Got your sample paper. I'm writing a similar one with different questions. I'll message you when it's ready, usually within a minute."
    ws = await ws_mod.start_chapter(db, settings, parent.id, req, None, tell)
    return (f"Writing {req.count} questions for {ws.chapter or 'that chapter'} ({ws.subject}): objective, written, reasoning and application, "
            "each tagged with its Bloom's level. I'll message you when it's ready, usually within a minute.")


_COUNT_GIVEN = re.compile(r"\d{1,2}\s*(?:questions?|qs?\b)", re.IGNORECASE)


class WhatsAppLoginIn(BaseModel):
    phone: str = Field(min_length=7, max_length=24)
    code: str = Field(min_length=4, max_length=8)


@router.post("/auth/whatsapp-login")
async def whatsapp_login(body: WhatsAppLoginIn, db: DB, settings: Settings = Depends(get_settings)):
    """The parent area for families registered by QR (no email or password): message "login" to the WhatsApp number, type the code."""
    phone = normalise_phone(body.phone, settings.default_country_code)
    entry = _LOGIN_CODES.get(phone)
    bad = ACIError("INVALID_CODE", "That code is wrong or has expired. Send \"login\" on WhatsApp for a new one.", 401)
    if not entry or entry[1] < time.monotonic() or entry[2] >= 5:
        _LOGIN_CODES.pop(phone, None)
        raise bad
    if not hmac.compare_digest(entry[0], hash_link_code(body.code.strip())):
        entry[2] += 1
        raise bad
    _LOGIN_CODES.pop(phone, None)
    parent = (await db.execute(select(Teacher).where(Teacher.phone == phone))).scalars().first()
    if parent is None or not parent.is_active or parent.whatsapp_verified_at is None:
        raise bad
    parent.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return {"access_token": create_guardian_token(parent.id)}


class SimulateIn(BaseModel):
    phone: str


@router.post("/whatsapp/dev-simulate")
async def whatsapp_simulate(body: SimulateIn, request: Request, db: DB, settings: Settings = Depends(get_settings)):
    """Development only: act as if this phone just sent "Hi", so the flow can be tried without a WhatsApp number."""
    # A tunnel (ngrok, cloudflared) adds forwarding headers. This unlocks any phone, so it must never answer from outside.
    if not settings.is_development or any(h in request.headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded")):
        raise ACIError("NOT_FOUND", "Not found", 404)
    ok = await verify_sender(db, settings, normalise_phone(body.phone, settings.default_country_code))
    return {"verified": ok}
