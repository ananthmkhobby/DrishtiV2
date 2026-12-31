"""
Safety in front of a child.

1. is_safe(): everything the AI writes for a child (activities, explore cards, replies to what they wrote) goes through
   OpenAI's moderation check first. It fails CLOSED: if the check cannot run, the text is not shown.

2. concern(): when a child writes something worrying ("nobody likes me", "he hits me"), the app does NOT try to counsel them.
   It says a short, fixed, kind thing, tells them to talk to a trusted grown-up, and leaves a note for the parent. A fixed reply
   is deliberate: an AI improvising comfort to a child in distress is exactly where it should not be trusted.

   The word lists are conservative and short on purpose. They WILL miss things and they WILL occasionally flag something harmless.
   They are a safety net for a parent to look at, never a diagnosis and never a substitute for adults paying attention.
"""
from __future__ import annotations

import logging
import re

from app import ai_usage  # noqa: F401  (moderation is free, so nothing to meter; imported for symmetry)

logger = logging.getLogger(__name__)

_HIGH = (
    "kill myself", "want to die", "wanna die", "end my life", "hurt myself", "cut myself", "suicide", "no one would miss me",
    "nobody would miss me", "hits me", "hit me", "beats me", "touched me", "touches me", "hurts me at home", "wish i was dead",
)
_NOTE = (
    "nobody likes me", "no one likes me", "i hate myself", "i have no friends", "i have no friend", "bully", "bullied", "bullies",
    "make fun of me", "makes fun of me", "laugh at me", "laughs at me", "i am stupid", "i'm stupid", "i am dumb", "i'm dumb",
    "i'm scared", "i am scared", "i feel alone", "i am so sad", "i'm so sad", "i want to cry", "everyone hates me",
)

CHILD_REPLY = (
    "Thank you for telling me. That sounds important. Please tell a grown-up you trust, like a parent or a teacher. "
    "I'm really glad you told me."
)


def concern(text: str) -> str | None:
    """'high' (may be unsafe or very upset), 'note' (sad, left out, worried), or None."""
    t = " " + re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower()) + " "
    t = re.sub(r"\s+", " ", t)
    if any(f" {p} " in t for p in _HIGH):
        return "high"
    if any(f" {p} " in t for p in _NOTE):
        return "note"
    return None


def parent_note(level: str, child_name: str, text: str) -> str:
    excerpt = (text or "").strip().replace("\n", " ")[:140]
    if level == "high":
        return (
            f"{child_name} wrote something that may mean they are unsafe or very upset: “{excerpt}”. Please talk with them gently, soon. "
            "If you think they may be in danger, contact local emergency services; in India, CHILDLINE 1098 is a free 24-hour helpline."
        )
    return f"{child_name} wrote something about feeling sad, left out or worried: “{excerpt}”. A calm, gentle chat may help."


async def is_safe(texts: list[str], api_key: str) -> bool:
    """True only when the moderation check ran AND flagged nothing. Fails closed."""
    import asyncio

    from app import llm_client
    from app.config import get_settings

    joined = [t for t in texts if t and t.strip()]
    if not joined:
        return True
    settings = get_settings()
    # Always prefer settings.openai_api_key for OpenAI moderation; only accept caller's api_key
    # when openai_api_key is unset AND we are on an OpenAI URL (not a switched non-OpenAI key).
    if settings.openai_api_key:
        mod_key = settings.openai_api_key
    elif (
        (settings.llm_provider or "openai").strip().lower() == "openai"
        and llm_client.is_openai_base_url(llm_client._chat_base_url(settings))
        and api_key
        and api_key != (settings.llm_api_key or "")
    ):
        mod_key = api_key
    else:
        mod_key = ""
    if not mod_key:
        return False
    try:
        resp = await asyncio.wait_for(
            llm_client.get_openai_client(mod_key, settings=settings).moderations.create(
                model="omni-moderation-latest", input=joined,
            ),
            timeout=25,
        )
        return not any(r.flagged for r in resp.results)
    except Exception as exc:
        logger.warning("moderation unavailable (%s): treating the text as unsafe", exc)
        return False


# ─── private details ─────────────────────────────────────────────────────────
# A child chatting with a character must not hand over where they live, a phone number, a social handle or a plan to meet. These
# are caught BEFORE the text goes anywhere: it is not sent to the AI, and the transcript keeps only a placeholder. Like concern(),
# this is a short list that will miss things; it is a safety habit being taught as much as a filter.

_MOBILE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PRIVATE_PHRASES = (
    "my address", "i live at", "i stay at", "my phone", "my number", "whatsapp", "instagram", "insta", "snapchat", "telegram", "discord",
    "my school is", "i study at", "my full name", "where do you live", "where do you stay", "what is your address", "your phone number",
    "meet me", "come to my house", "come to my home", "can we meet", "meet you", "let's meet", "lets meet",
)

PRIVACY_REPLY = (
    "I'm a pretend friend, so I don't have a real address or phone, and it's a great habit to keep names, places and phone numbers "
    "private. Let's talk about ideas instead!"
)
PRIVATE_PLACEHOLDER = "[private details removed]"


def private_details(text: str) -> str | None:
    """'meet' (a plan to meet or a request for where they live), 'contact' (a phone number, email, handle or address), or None."""
    raw = text or ""
    t = " " + re.sub(r"[^a-z0-9' ]+", " ", raw.lower()) + " "
    t = re.sub(r"\s+", " ", t)
    if any(p in t for p in (" meet me ", " meet you ", " can we meet ", " let's meet ", " lets meet ", " come to my house ", " come to my home ", " where do you live ", " where do you stay ")):
        return "meet"
    if _MOBILE.search(raw) or _EMAIL.search(raw) or any(f" {p} " in t for p in _PRIVATE_PHRASES):
        return "contact"
    return None
