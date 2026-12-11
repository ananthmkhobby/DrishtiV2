"""
A hard, no-AI rule against giving answers away. The AI leak check is good at spotting paraphrases but misses a hint that
simply NAMES the answer when the key has several parts ("The Nile; it gives water..."): in a test it let through hints
that literally said "the Nile River" for "Which river...?". So the answer's distinctive words are checked first.

Words that already appear in the question are not secrets and are ignored, so "Add 1/2 and 1/3" can still talk about fractions.
"""
from __future__ import annotations

import re

_STOP = frozenset("a an the is are was were be of to it its in on at and or for with by as this that these those his her their".split())
_TOKEN = re.compile(r"[a-z0-9]+(?:[/.\-][a-z0-9]+)*")


def _norm(text: str) -> str:
    return " ".join(_TOKEN.findall((text or "").lower()))


def answer_phrases(answer: str | None, question: str | None) -> list[str]:
    """Distinctive words and phrases of the answer key that a hint must never contain."""
    if not answer:
        return []
    q_tokens = set(_TOKEN.findall((question or "").lower()))
    segments = [s for s in re.split(r"[;\n]", answer) if s.strip()]
    phrases: list[str] = []
    for i, seg in enumerate(segments):
        n = _norm(seg)
        toks = n.split()
        if not toks or len(n) > 80:
            continue
        if i == 0:
            # A short answer ("Nile", "goes", "5/6"): each word that is not already in the question IS the giveaway.
            # A long explanatory answer ("Buoyant force equals the weight of displaced water") is different: its words
            # are the very concepts a good hint is allowed to point at, so only the whole phrase is protected.
            distinctive = [t for t in toks if t not in _STOP and t not in q_tokens and (len(t) >= 3 or any(ch.isdigit() for ch in t))]
            if len(distinctive) <= 3:
                phrases.extend(distinctive)
        if len(toks) >= 2 and not all(t in q_tokens for t in toks):
            phrases.append(" ".join(toks))  # the whole phrase, e.g. "not wanting to"
    # keep order, drop repeats
    return list(dict.fromkeys(phrases))


def mentions(text: str, phrases: list[str]) -> bool:
    """True if the text contains any phrase as whole words, or a longer form of a distinctive single word
    (the answer 'unwilling' is also given away by 'unwillingness')."""
    n = " " + _norm(text) + " "
    if any(f" {p} " in n for p in phrases):
        return True
    words = set(n.split())
    return any(" " not in p and len(p) >= 6 and any(w.startswith(p) for w in words) for p in phrases)
