import asyncio

from app import answer_keys
from app.models.practice_question import PracticeQuestion


def _k(final):
    return {"domain": "numeric", "steps": ["s"], "final": final, "mistakes": []}


def test_competitive_levels():
    assert answer_keys.competitive("JEE")
    assert answer_keys.competitive("12")
    assert answer_keys.competitive("Class 11")
    assert not answer_keys.competitive("6")
    assert not answer_keys.competitive(None)


def test_same_answer_compares_numbers_and_words():
    assert answer_keys._same("35", "(C) 35")
    assert answer_keys._same("13/5 (2.6)", "13/5")
    assert not answer_keys._same("75", "35")
    assert answer_keys._same("sp3, trigonal pyramidal", "SP3 Trigonal-Pyramidal")


def _run(monkeypatch, per_run):
    runs = iter(per_run)

    async def fake(system, user, key, timeout):
        return {"keys": [{"index": i, "answer_domain": "numeric", "solution_steps": ["s"], "final_answer": f} for i, f in next(runs).items()]}

    import app.services.practice_service as ps
    monkeypatch.setattr(ps, "_call_generate_llm", fake)
    return asyncio.run(answer_keys.generate_keys(["q1", "q2"], "Maths", "JEE", "", "key", votes=3))


def test_majority_key_is_kept_with_agreement(monkeypatch):
    out = _run(monkeypatch, [{1: "4", 2: "5"}, {1: "-8", 2: "5"}, {1: "4", 2: "5"}])
    assert out[1]["final"] == "4" and out[1]["agreement"] == "2/3"
    assert out[2]["agreement"] == "3/3"


def test_no_majority_means_no_key(monkeypatch):
    out = _run(monkeypatch, [{1: "1", 2: "5"}, {1: "2", 2: "5"}, {1: "3", 2: "5"}])
    assert 1 not in out and 2 in out


def test_competitive_key_is_stored_unverified_but_school_key_is_not():
    k = {**_k("75"), "agreement": "2/3"}
    jee = answer_keys.final_dict(k, "JEE", "Maths")
    assert jee == {"text": "75", "verified": False, "agreement": "2/3"}
    assert answer_keys.final_dict(_k("75"), "6", "Maths") == {"text": "75"}
    q = PracticeQuestion(text="x", final_answer=jee)
    assert answer_keys.is_unverified(q)
    assert not answer_keys.is_unverified(PracticeQuestion(text="x", final_answer={"text": "75"}))


def test_ai_usage_prices_and_tracks_calls():
    from app import ai_usage

    assert abs(ai_usage.price("gpt-4o", 1_000_000, 0) - 2.50) < 1e-9
    assert abs(ai_usage.price("gpt-4.1-mini", 1_000_000, 1_000_000) - 2.00) < 1e-9
    assert ai_usage.price("some-new-model", 1_000_000, 0) == 2.50            # unknown models are priced high, never low
    t = ai_usage.start()
    t.add("a.x", "gpt-4o", 2000, 100)
    t.add("a.x", "gpt-4o", 1000, 0)
    t.add("b.y", "gpt-4.1-mini", 5000, 50)
    s = t.summary()
    assert s["calls"] == 3 and s["in"] == 8000 and s["by"]["a.x"]["calls"] == 2 and list(s["by"])[0] == "a.x"   # biggest spender first
    assert ai_usage.current() is t
