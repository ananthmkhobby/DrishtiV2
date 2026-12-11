"""
Rate limiting that survives more than one server process.

By default the counters live in this process's memory (fine for one instance). Set RATE_LIMIT_REDIS=true (and REDIS_URL) to share them
between instances, so a login flood or a wrong-PIN streak is counted once however the requests are spread. If Redis is unreachable the
limiter falls back to memory instead of blocking everybody: a limiter must never be the reason the app goes down.

Windows are FIXED windows: the first hit starts the clock, the count resets when it ends. Simple, cheap, and good enough for
"no more than 10 password tries in 5 minutes".
"""
from __future__ import annotations

import logging
import time

from fastapi import Request

from app.config import Settings, get_settings
from app.exceptions import ACIError

logger = logging.getLogger(__name__)

_MAX_KEYS = 50_000


class _Memory:
    def __init__(self):
        self.data: dict[str, tuple[int, float]] = {}  # key -> (count, window ends at)

    def _purge(self, now: float) -> None:
        if len(self.data) > _MAX_KEYS:
            self.data = {k: v for k, v in self.data.items() if v[1] > now}
            if len(self.data) > _MAX_KEYS:  # still too many live keys: drop the oldest half rather than grow without bound
                for k in sorted(self.data, key=lambda k: self.data[k][1])[: _MAX_KEYS // 2]:
                    del self.data[k]

    async def hit(self, key: str, window: int) -> int:
        now = time.monotonic()
        count, ends = self.data.get(key, (0, 0.0))
        if ends <= now:
            count, ends = 0, now + window
        self.data[key] = (count + 1, ends)
        self._purge(now)
        return count + 1

    async def count(self, key: str) -> int:
        count, ends = self.data.get(key, (0, 0.0))
        return count if ends > time.monotonic() else 0

    async def reset(self, key: str) -> None:
        self.data.pop(key, None)


class _Redis:
    def __init__(self, url: str):
        import redis.asyncio as redis

        self.r = redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)

    async def hit(self, key: str, window: int) -> int:
        n = await self.r.incr(f"rl:{key}")
        if n == 1:
            await self.r.expire(f"rl:{key}", window)
        return int(n)

    async def count(self, key: str) -> int:
        v = await self.r.get(f"rl:{key}")
        return int(v) if v else 0

    async def reset(self, key: str) -> None:
        await self.r.delete(f"rl:{key}")


class Limiter:
    def __init__(self):
        self.memory = _Memory()
        self._redis: _Redis | None = None

    def _backend(self, settings: Settings):
        if not settings.rate_limit_redis:
            return self.memory
        if self._redis is None:
            try:
                self._redis = _Redis(settings.redis_url)
            except Exception as exc:
                logger.warning("rate limiter: Redis unavailable (%s), using memory", exc)
                return self.memory
        return self._redis

    async def _run(self, op: str, *args):
        settings = get_settings()
        backend = self._backend(settings)
        try:
            return await getattr(backend, op)(*args)
        except Exception as exc:
            if backend is not self.memory:
                logger.warning("rate limiter: Redis failed (%s), using memory", exc)
                return await getattr(self.memory, op)(*args)
            raise

    async def hit(self, key: str, window: int) -> int:
        return await self._run("hit", key, window)

    async def count(self, key: str) -> int:
        return await self._run("count", key)

    async def reset(self, key: str) -> None:
        await self._run("reset", key)


limiter = Limiter()


def client_ip(request: Request, settings: Settings | None = None) -> str:
    """The caller's address. X-Forwarded-For is believed only for as many proxy hops as TRUSTED_PROXY_HOPS says: anyone can send that header."""
    settings = settings or get_settings()
    hops = settings.trusted_proxy_hops
    if hops > 0:
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops]
    return request.client.host if request.client else "unknown"


async def enforce(key: str, limit: int, window: int, what: str = "Too many tries. Wait a little and try again.") -> None:
    """Count one attempt against `key`; refuse with 429 once it goes over `limit` in `window` seconds."""
    if await limiter.hit(key, window) > limit:
        raise ACIError("RATE_LIMITED", what, 429)
