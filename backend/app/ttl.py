"""
A very small shared cache for reads that many children ask for at once and that need not be exact to the second.

Thirty children polling the same Street Showdown would each recompute the same school-wide counts. With this, the first one computes it
and the rest, for the next second or so, reuse it. Properties that matter:

  * per process and in memory: it only ever holds derived numbers that can be rebuilt from the database, so a restart or a second
    instance simply recomputes. Nothing here is a source of truth;
  * one computation at a time per key (a lock), so a burst of identical requests makes one query, not a stampede;
  * switched off in tests and by TTL_CACHE=false, so tests stay exact and it is easy to see what it is worth.
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, TypeVar

from app.config import get_settings

T = TypeVar("T")
_MAX_KEYS = 20_000


class TTLCache:
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, object]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def _on() -> bool:
        s = get_settings()
        return s.ttl_cache and not s.is_test

    async def get(self, key: str, ttl: float, compute: Callable[[], Awaitable[T]]) -> T:
        if ttl <= 0 or not self._on():
            return await compute()
        hit = self._data.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]  # type: ignore[return-value]
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._data.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1]  # type: ignore[return-value]
            value = await compute()
            self._data[key] = (time.monotonic() + ttl, value)
            self._purge()
            return value

    def invalidate(self, key: str) -> None:
        self._data.pop(key, None)

    def clear(self) -> None:
        self._data.clear()
        self._locks.clear()

    def _purge(self) -> None:
        if len(self._data) > _MAX_KEYS:
            now = time.monotonic()
            self._data = {k: v for k, v in self._data.items() if v[0] > now}
            self._locks = {k: l for k, l in self._locks.items() if k in self._data}


cache = TTLCache()
