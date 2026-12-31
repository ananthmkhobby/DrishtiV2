"""
What the second screen may be told, and how it turns into the picture the screen draws. Pure functions: no database, no network.

Every event is checked against a fixed shape before it is stored (no extra fields, capped lengths, text only: the receiver never renders
HTML). The picture ("state") is rebuilt from events one at a time, so a screen that joins late or reconnects only needs the latest state.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.exceptions import ACIError

MODES = ("homework", "guided", "challenge", "assessment", "revision")
SCHEMA_VERSION = 1


class _P(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ShowQuestion(_P):
    question_id: str | None = Field(None, max_length=64)
    text: str = Field(min_length=1, max_length=1000)
    position: int | None = Field(None, ge=0, le=999)
    total: int | None = Field(None, ge=0, le=999)


class ShowHint(_P):
    text: str = Field(min_length=1, max_length=1500)
    round: int | None = Field(None, ge=0, le=9)
    of: int | None = Field(None, ge=0, le=9)


class ShowFeedback(_P):
    text: str = Field(min_length=1, max_length=600)
    tone: Literal["good", "check", "done", "help", "wrong"] = "good"


class ShowAnswer(_P):
    answer: str = Field(min_length=1, max_length=600)
    steps: list[str] = Field(default_factory=list, max_length=8)


class ShowMark(_P):
    """The child's own page with the wrong spot circled: a small JPEG, sent as a data URL (the receiver draws it as a picture, never as HTML)."""
    image: str = Field(min_length=40, max_length=150000, pattern=r"^data:image/jpeg;base64,[A-Za-z0-9+/=]+$")
    caption: str | None = Field(None, max_length=120)


class ModeChange(_P):
    mode: Literal["homework", "guided", "challenge", "assessment", "revision"]


class Empty(_P):
    pass


EVENT_TYPES: dict[str, type[_P]] = {
    "SHOW_QUESTION": ShowQuestion, "SHOW_HINT": ShowHint, "SHOW_FEEDBACK": ShowFeedback, "SHOW_ANSWER": ShowAnswer, "SHOW_MARK": ShowMark,
    "FOCUS_MODE": Empty, "WAIT_FOR_ANSWER": Empty, "MODE_CHANGE": ModeChange, "SESSION_END": Empty,
}
# While a child is being assessed the screen never shows help, whatever the phone sends.
BLOCKED_IN_ASSESSMENT = {"SHOW_HINT", "SHOW_ANSWER", "SHOW_MARK"}


def initial_state() -> dict:
    return {"mode": "homework", "view": "waiting", "question": None, "hint": None, "feedback": None, "answer": None, "mark": None}


def validate(type_: str, payload: dict) -> dict:
    model = EVENT_TYPES.get(type_)
    if model is None:
        raise ACIError("BAD_EVENT", "Unknown display event.", 422)
    try:
        return model.model_validate(payload or {}).model_dump()
    except Exception as exc:
        raise ACIError("BAD_EVENT", f"That display event is not valid: {str(exc).splitlines()[0][:120]}", 422) from exc


def apply(state: dict, type_: str, payload: dict) -> dict:
    """The next picture after one event. Raises if the event is not allowed in the current mode."""
    s = {**initial_state(), **(state or {})}
    if s["mode"] == "assessment" and type_ in BLOCKED_IN_ASSESSMENT:
        raise ACIError("NOT_ALLOWED_IN_ASSESSMENT", "Hints and answers are not shown during an assessment.", 409)
    if type_ == "SHOW_QUESTION":
        s.update(view="question", question=payload, hint=None, feedback=None, answer=None, mark=None)
    elif type_ == "SHOW_HINT":
        s.update(view="question", hint=payload)
    elif type_ == "SHOW_MARK":
        s["mark"] = payload
    elif type_ == "SHOW_FEEDBACK":
        s["feedback"] = payload
    elif type_ == "SHOW_ANSWER":
        s["answer"] = payload
    elif type_ == "FOCUS_MODE":
        s.update(view="focus", hint=None, feedback=None, answer=None, mark=None)
    elif type_ == "WAIT_FOR_ANSWER":
        s.update(view="question", hint=None, feedback=None, answer=None, mark=None)
    elif type_ == "MODE_CHANGE":
        s["mode"] = payload["mode"]
        if s["mode"] == "assessment":      # whatever help was already on screen goes: an assessment shows the question only
            s.update(hint=None, feedback=None, answer=None, mark=None)
    elif type_ == "SESSION_END":
        s = {**initial_state(), "mode": s["mode"], "view": "ended"}
    return s
