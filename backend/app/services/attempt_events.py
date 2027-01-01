"""
Lightweight in-process wakeup broadcaster for long-polling practice attempts.

On a single-worker server (such as dev/minipc), `notify(attempt_id)` wakes any waiting
`GET /practice-attempts/{id}?wait=20` request in <1 ms as soon as grading or mistake marking
commits. On multi-worker deployments (e.g. 2 uvicorn workers on Fly.io), callers pair this with
a short DB refresh interval so cross-worker completions still return promptly.
"""
from __future__ import annotations

import asyncio
import uuid

_waiters: dict[str, set[asyncio.Event]] = {}


def _key(attempt_id: uuid.UUID | str) -> str:
    return str(attempt_id)


def notify(attempt_id: uuid.UUID | str) -> None:
    """Wake all in-process long-pollers waiting on `attempt_id`."""
    events = _waiters.get(_key(attempt_id))
    if not events:
        return
    for ev in list(events):
        ev.set()


async def wait_for_change(attempt_id: uuid.UUID | str, timeout_sec: float) -> bool:
    """Wait up to `timeout_sec` for a notification on `attempt_id`. Returns True if notified."""
    k = _key(attempt_id)
    ev = asyncio.Event()
    _waiters.setdefault(k, set()).add(ev)
    try:
        await asyncio.wait_for(ev.wait(), timeout=timeout_sec)
        return True
    except asyncio.TimeoutError:
        return False
    finally:
        bucket = _waiters.get(k)
        if bucket is not None:
            bucket.discard(ev)
            if not bucket:
                _waiters.pop(k, None)
