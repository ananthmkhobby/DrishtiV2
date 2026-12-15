"""Telling "the AI is unavailable" (no credits, bad key, provider down) apart from a one-off hiccup, so a child hears something kind and true."""
from __future__ import annotations

RESTING = "My helper is resting for a little while. Let's do your homework or take a walk down the street, and I'll be back soon!"
RESTING_CODE = "AI_RESTING"

_WORDS = ("insufficient_quota", "no credits", "credit_balance", "billing", "incorrect api key", "invalid_api_key", "authentication",
          "permission", "connection error", "connect", "timed out", "timeout", "service unavailable", "overloaded", "bad gateway", "no_api_key")


def is_ai_down(exc: BaseException | str | None) -> bool:
    """True when the failure is about the AI service itself (quota, key, outage), not about one bad request."""
    if exc is None:
        return False
    try:
        import openai

        if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError, openai.APIConnectionError, openai.InternalServerError)):
            return True
        if isinstance(exc, openai.RateLimitError):
            return "quota" in str(exc).lower() or "credit" in str(exc).lower()
    except ImportError:
        pass
    text = str(exc).lower()
    return any(w in text for w in _WORDS)
