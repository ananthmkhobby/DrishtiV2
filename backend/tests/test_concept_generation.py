"""generate_concept: needs both a lesson and questions, trims to count, passes the grade on."""
import pytest

from app.services import practice_service


@pytest.mark.asyncio
async def test_generate_concept(monkeypatch):
    prompts = []

    async def fake_llm(system, user, key, timeout):
        prompts.append(user)
        return replies.pop(0)

    monkeypatch.setattr(practice_service, "_call_generate_llm", fake_llm)
    q = {"text": "Name the parts of a plant.", "answer_domain": "weird"}
    replies = [
        {"lesson": "  Plants make food.  ", "questions": [q, q, q]},
        {"lesson": "", "questions": [q]},  # no lesson: nothing
        {"lesson": "Plants.", "questions": [{"text": ""}]},  # no usable question: nothing
    ]
    lesson, qs = await practice_service.generate_concept("Science", "Plants", 3, 2, "k")
    assert lesson == "Plants make food." and len(qs) == 2
    assert qs[0]["answer_domain"] == "other" and qs[0]["subject"] == "Science"
    assert "grade 3" in prompts[0]
    assert await practice_service.generate_concept("Science", "Plants", None, 2, "k") == ("", [])
    assert await practice_service.generate_concept("Science", "Plants", None, 2, "k") == ("", [])
    assert await practice_service.generate_concept(" ", "Plants", None, 2, "k") == ("", [])  # no call
    assert len(prompts) == 3
