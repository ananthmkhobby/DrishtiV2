"""The shared cache for reads many children ask for at once."""
import asyncio

import pytest

from app.ttl import TTLCache

pytestmark = pytest.mark.asyncio


@pytest.fixture
def cache(monkeypatch):
    c = TTLCache()
    monkeypatch.setattr(TTLCache, "_on", staticmethod(lambda: True))  # tests normally run with it off, so they stay exact
    return c


async def test_it_is_off_in_tests_so_every_read_is_exact():
    c, calls = TTLCache(), {"n": 0}

    async def compute():
        calls["n"] += 1
        return calls["n"]

    assert [await c.get("k", 5, compute) for _ in range(3)] == [1, 2, 3]


async def test_a_value_is_reused_until_it_expires(cache):
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return calls["n"]

    assert [await cache.get("k", 0.15, compute) for _ in range(3)] == [1, 1, 1]
    await asyncio.sleep(0.2)
    assert await cache.get("k", 0.15, compute) == 2


async def test_a_burst_of_identical_reads_makes_one_computation_not_a_stampede(cache):
    calls = {"n": 0}

    async def slow():
        calls["n"] += 1
        await asyncio.sleep(0.05)
        return "numbers"

    assert await asyncio.gather(*[cache.get("school", 1, slow) for _ in range(40)]) == ["numbers"] * 40
    assert calls["n"] == 1


async def test_keys_are_independent_and_can_be_dropped_at_once(cache):
    async def a():
        return "a"

    async def b():
        return "b"

    assert (await cache.get("x", 5, a), await cache.get("y", 5, b)) == ("a", "b")
    cache.invalidate("x")

    async def a2():
        return "a2"

    assert await cache.get("x", 5, a2) == "a2" and await cache.get("y", 5, a) == "b"


async def test_a_failed_computation_is_not_remembered(cache):
    async def boom():
        raise RuntimeError("database hiccup")

    async def fine():
        return 1

    with pytest.raises(RuntimeError):
        await cache.get("k", 5, boom)
    assert await cache.get("k", 5, fine) == 1


async def test_no_ttl_means_no_caching(cache):
    calls = {"n": 0}

    async def compute():
        calls["n"] += 1
        return calls["n"]

    assert [await cache.get("k", 0, compute) for _ in range(2)] == [1, 2]
