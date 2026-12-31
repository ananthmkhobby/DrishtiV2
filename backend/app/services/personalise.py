"""
Making examples fit the child, without breaking the shared content cache or the rules.

  * Interests come from a FIXED list. A parent picks tags; nobody types free text that could reach a prompt.
  * Only the tag (never a name, school or address) is given to the AI, as flavour for examples and settings.
  * Flavour never changes difficulty, the skill practised, or what the right answers are. It is also part of the cache key,
    so a "cricket" activity is made once and shared by every child who likes cricket (a small, bounded number of variants),
    instead of one per child.
  * City is used only where a place makes the content better (explore cards), and is also part of that cache key.
"""
from __future__ import annotations

import re

INTERESTS: dict[str, str] = {
    "cricket": "cricket", "football": "football", "drawing": "drawing and painting", "crafts": "making and crafts", "music": "music",
    "dance": "dance", "space": "space and stars", "animals": "animals", "nature": "plants and nature", "cooking": "cooking and food",
    "stories": "stories and books", "vehicles": "cars, trains and buses", "robots": "robots and machines", "puzzles": "puzzles and games of thinking",
    "coding": "computers and coding",
}
MAX_INTERESTS = 5
_PLACE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,39}$")
_SCHOOL = re.compile(r"^[A-Za-z0-9\-]{3,20}$")


class ProfileError(ValueError):
    """A profile value we won't store. The message is safe to show the parent."""


def clean_interests(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        tag = str(v).strip().lower()
        if tag not in INTERESTS:
            raise ProfileError(f"'{v}' isn't one of the interests to choose from.")
        if tag not in out:
            out.append(tag)
    if len(out) > MAX_INTERESTS:
        raise ProfileError(f"Choose up to {MAX_INTERESTS} interests.")
    return out


def clean_place(value: str | None, what: str) -> str | None:
    v = re.sub(r"\s+", " ", (value or "").strip())
    if not v:
        return None
    if not _PLACE.match(v):
        raise ProfileError(f"{what} can use letters, spaces and . ' - only (2 to 40 characters).")
    return v


def clean_school_code(value: str | None) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if not _SCHOOL.match(v):
        raise ProfileError("A school code is 3 to 20 letters, numbers or dashes.")
    return v.upper()


def flavour_for(interests: list | None, salt: int) -> str | None:
    """One interest tag for this piece of content: rotates through the child's interests so they don't all use the same one."""
    tags = [t for t in (interests or []) if t in INTERESTS]
    return tags[salt % len(tags)] if tags else None


def flavour_line(tag: str | None) -> str:
    """What the AI is told. Only text from our own list ever gets here."""
    if tag not in INTERESTS:
        return ""
    return (f"Flavour: where it fits naturally, set examples and scenes around {INTERESTS[tag]}. "
            "This changes only the setting and the things mentioned. It must not change the difficulty, the skill practised, or what the correct answers are.\n")
