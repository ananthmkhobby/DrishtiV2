"""A child hears "my helper is resting" when the AI service is down, not a blame on their handwriting or a vague error."""
import httpx
import openai
import pytest

from app.ai_health import RESTING, is_ai_down


def _resp(status):
    return httpx.Response(status, request=httpx.Request("POST", "https://api.openai.com/v1/x"))


def test_which_failures_mean_the_ai_is_down():
    assert is_ai_down(openai.RateLimitError("You have no credits remaining", response=_resp(429), body={"code": "insufficient_quota"}))
    assert is_ai_down(openai.AuthenticationError("Incorrect API key provided", response=_resp(401), body=None))
    assert is_ai_down(openai.APIConnectionError(request=httpx.Request("POST", "https://api.openai.com/v1/x")))
    assert is_ai_down("Error code: 429 - insufficient_quota")
    assert is_ai_down("no_api_key")
    # one bad request, or a plain busy moment, is not "resting"
    assert not is_ai_down(openai.RateLimitError("Rate limit reached, slow down", response=_resp(429), body=None))
    assert not is_ai_down(ValueError("empty reply"))
    assert not is_ai_down("invalid_json") and not is_ai_down(None)


@pytest.mark.asyncio
async def test_a_read_failing_because_the_ai_is_down_is_marked_resting_not_illegible(monkeypatch):
    from app.ocr import practice_engine

    async def down(*a, **k):
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "error", "diagram_context": None, "error": "Error code: 429 - insufficient_quota"}
    monkeypatch.setattr(practice_engine, "extract_steps", down)
    out = await practice_engine.extract_steps(None, "q", "k")
    assert out["empty_reason"] == "error" and is_ai_down(out["error"])
    assert "resting" in RESTING and "homework" in RESTING
