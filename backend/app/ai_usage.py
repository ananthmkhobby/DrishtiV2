"""
What the AI costs. Every OpenAI call on a child's path reports its token usage here, tagged with WHY it was made
("read_page", "grade", "hint", ...). Totals live in memory (they reset when the server restarts) and are shown to the
parent, so "it is costing tokens" can be answered with numbers instead of a guess.

Prices are estimates in US dollars per million tokens and will drift; update PRICES when OpenAI's price list changes.
Cached prompt tokens are billed at roughly half the normal input price.
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict

logger = logging.getLogger(__name__)

# (input, cached input, output) USD per 1M tokens: estimates, check the provider's current price list
PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-4o": (2.50, 1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
}
_DEFAULT = PRICES["gpt-4o"]

_lock = threading.Lock()
_totals: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"calls": 0, "input": 0, "cached": 0, "output": 0, "usd": 0.0})


def cost_usd(model: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> float:
    pin, pcached, pout = PRICES.get(model, _DEFAULT)
    fresh = max(0, input_tokens - cached_tokens)
    return (fresh * pin + cached_tokens * pcached + output_tokens * pout) / 1_000_000


def record(purpose: str, model: str, response) -> None:
    """Call right after an OpenAI chat completion. Never raises: metering must not break a child's session."""
    try:
        u = getattr(response, "usage", None)
        if u is None:
            return
        pin = int(getattr(u, "prompt_tokens", 0) or 0)
        pout = int(getattr(u, "completion_tokens", 0) or 0)
        details = getattr(u, "prompt_tokens_details", None)
        cached = int(getattr(details, "cached_tokens", 0) or 0) if details is not None else 0
        usd = cost_usd(model, pin, cached, pout)
        with _lock:
            t = _totals[(purpose, model)]
            t["calls"] += 1
            t["input"] += pin
            t["cached"] += cached
            t["output"] += pout
            t["usd"] += usd
        logger.info("ai_usage purpose=%s model=%s in=%d cached=%d out=%d usd=%.5f", purpose, model, pin, cached, pout, usd)
    except Exception:  # pragma: no cover - defensive
        logger.debug("ai_usage.record failed", exc_info=True)


def summary() -> dict:
    with _lock:
        rows = [
            {"purpose": p, "model": m, "calls": int(t["calls"]), "input_tokens": int(t["input"]), "cached_tokens": int(t["cached"]),
             "output_tokens": int(t["output"]), "usd": round(t["usd"], 4)}
            for (p, m), t in sorted(_totals.items())
        ]
    return {
        "calls": sum(r["calls"] for r in rows),
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
        "usd": round(sum(r["usd"] for r in rows), 4),
        "by_purpose": rows,
        "note": "Estimated from token counts; resets when the server restarts.",
    }


def reset() -> None:
    with _lock:
        _totals.clear()
