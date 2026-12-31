"""
What each AI call costs, per scan. Every chat call made through the OpenAI SDK is wrapped once at startup: its token usage (image tokens are
part of the input count) is added to the tracker of the scan that is running, with the model and the function that asked. A scan's tracker is
stored on the attempt (latency_ms_breakdown["ai"]) and logged as one line, so "what does a scan cost, and which call is the expensive one" is
answered from real numbers, never from a guess. Prices are dollars per million tokens and can be corrected here.
"""
import contextvars
import logging
import sys
import time

log = logging.getLogger(__name__)

# (input, output) dollars per 1M tokens. Unknown models are priced like gpt-4o so a cost is never under-reported.
PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
}
_DEFAULT = PRICES["gpt-4o"]

_current: contextvars.ContextVar["Tracker | None"] = contextvars.ContextVar("ai_usage_tracker", default=None)


def price(model: str, tokens_in: int, tokens_out: int) -> float:
    name = (model or "").lower()
    rate = next((PRICES[k] for k in sorted(PRICES, key=len, reverse=True) if name == k or name.startswith(k + "-")), _DEFAULT)
    return (tokens_in * rate[0] + tokens_out * rate[1]) / 1_000_000


class Tracker:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        # Hold references to response objects for the lifetime of this scan so Python never
        # reuses their object ids and distinct calls are never collapsed into one.
        self._seen_resps: list[object] = []

    def _mark_seen(self, resp: object) -> bool:
        """Return True if `resp` was already recorded on this tracker, else mark it seen."""
        if any(seen is resp for seen in self._seen_resps):
            return True
        self._seen_resps.append(resp)
        return False

    def add(
        self,
        label: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        *,
        images: int = 0,
        image_bytes: int = 0,
        duration_ms: float = 0.0,
    ) -> None:
        self.calls.append({
            "label": label,
            "model": model,
            "in": tokens_in,
            "out": tokens_out,
            "images": images,
            "image_bytes": image_bytes,
            "ms": round(float(duration_ms or 0.0), 1),
            "usd": price(model, tokens_in, tokens_out),
        })

    @property
    def usd(self) -> float:
        return sum(c["usd"] for c in self.calls)

    def summary(self) -> dict:
        """Compact, JSON-safe: totals plus per-call-site totals, biggest cost first."""
        by: dict[str, dict] = {}
        for c in self.calls:
            row = by.setdefault(
                c["label"],
                {"calls": 0, "model": c["model"], "in": 0, "out": 0, "images": 0, "image_bytes": 0, "ms": 0.0, "usd": 0.0},
            )
            row["calls"] += 1
            row["in"] += c["in"]
            row["out"] += c["out"]
            row["images"] += c.get("images", 0)
            row["image_bytes"] += c.get("image_bytes", 0)
            row["ms"] += c.get("ms", 0.0)
            row["usd"] += c["usd"]
        rows = sorted(by.items(), key=lambda kv: -kv[1]["usd"])
        return {
            "usd": round(self.usd, 5),
            "calls": len(self.calls),
            "in": sum(c["in"] for c in self.calls),
            "out": sum(c["out"] for c in self.calls),
            "images": sum(c.get("images", 0) for c in self.calls),
            "image_bytes": sum(c.get("image_bytes", 0) for c in self.calls),
            "ms": round(sum(c.get("ms", 0.0) for c in self.calls), 1),
            "by": {k: {**v, "ms": round(v["ms"], 1), "usd": round(v["usd"], 5)} for k, v in rows},
        }


def _count_images(messages) -> tuple[int, int]:
    """Count inline data-URL images and approximate decoded bytes in a chat request."""
    images = 0
    total_bytes = 0
    if not isinstance(messages, (list, tuple)):
        return 0, 0
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, (list, tuple)):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            url = (part.get("image_url") or {}).get("url") if isinstance(part.get("image_url"), dict) else ""
            if isinstance(url, str) and url.startswith("data:image/"):
                images += 1
                _, _, b64 = url.partition(",")
                if b64:
                    pad = 2 if b64.endswith("==") else 1 if b64.endswith("=") else 0
                    total_bytes += max(0, (len(b64) * 3) // 4 - pad)
    return images, total_bytes


def start() -> Tracker:
    """Begin tracking for the work that follows (and the tasks it starts). Returns the tracker."""
    t = Tracker()
    _current.set(t)
    return t


def current() -> Tracker | None:
    return _current.get()


def caller_label(depth: int = 2, default: str = "chat") -> str:
    """Best-effort `module.function` label for the caller that initiated an AI request."""
    try:
        f = sys._getframe(depth)
        label = f"{f.f_globals.get('__name__', '?').replace('app.', '')}.{f.f_code.co_name}"
        if f.f_code.co_name in _GENERIC and f.f_back is not None:
            label += f"<{f.f_back.f_code.co_name}"
        return label
    except Exception:
        return default


def record(
    purpose: str,
    model: str,
    resp,
    *,
    images: int = 0,
    image_bytes: int = 0,
    duration_ms: float = 0.0,
) -> None:
    """
    Record usage from an explicit call site (such as study_service or cli_llm_adapter). Safe no-op
    when no tracker is active or when install()'s wrapper already recorded this exact response object.
    """
    try:
        t = _current.get()
        if t is None or resp is None:
            return
        if t._mark_seen(resp):
            return
        u = getattr(resp, "usage", None)
        if u is None:
            return
        t.add(
            purpose,
            str(model or getattr(resp, "model", "")),
            int(getattr(u, "prompt_tokens", 0) or 0),
            int(getattr(u, "completion_tokens", 0) or 0),
            images=images,
            image_bytes=image_bytes,
            duration_ms=duration_ms,
        )
    except Exception as exc:  # pragma: no cover
        log.debug("ai_usage: record failed (%s)", exc)


def log_line(tag: str, t: Tracker) -> None:
    s = t.summary()
    top = ", ".join(f"{k.split('.')[-1]} x{v['calls']} ${v['usd']:.4f}" for k, v in list(s["by"].items())[:4])
    log.info(
        "ai_usage %s total=$%.4f calls=%d images=%d image_kb=%.1f tokens_in=%d tokens_out=%d | %s",
        tag, s["usd"], s["calls"], s["images"], s["image_bytes"] / 1024.0, s["in"], s["out"], top,
    )


_installed = False
_GENERIC = {"_call_generate_llm", "_ask", "pick", "once", "one", "_call", "_chat"}


def install() -> None:
    """Wrap the SDK's async chat call once, so every call site is counted without being edited. Safe to call again."""
    global _installed
    if _installed:
        return
    try:
        from openai.resources.chat.completions import AsyncCompletions
    except Exception:           # SDK missing or reshaped: tracking is an extra, never a reason to fail
        return
    original = AsyncCompletions.create

    async def create(self, *args, **kwargs):
        t0 = time.monotonic()
        resp = await original(self, *args, **kwargs)
        duration_ms = (time.monotonic() - t0) * 1000.0
        try:
            t = _current.get()
            u = getattr(resp, "usage", None)
            if t is not None and u is not None:
                if not t._mark_seen(resp):
                    label = caller_label(depth=2)
                    images, image_bytes = _count_images(kwargs.get("messages"))
                    t.add(
                        label,
                        str(kwargs.get("model") or getattr(resp, "model", "")),
                        int(u.prompt_tokens or 0),
                        int(u.completion_tokens or 0),
                        images=images,
                        image_bytes=image_bytes,
                        duration_ms=duration_ms,
                    )
        except Exception as exc:  # pragma: no cover
            log.debug("ai_usage: could not record a call (%s)", exc)
        return resp

    AsyncCompletions.create = create
    _installed = True
