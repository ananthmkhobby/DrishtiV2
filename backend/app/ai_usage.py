"""
What each AI call costs, per scan. Every chat call made through the OpenAI SDK is wrapped once at startup: its token usage (image tokens are
part of the input count) is added to the tracker of the scan that is running, with the model and the function that asked. A scan's tracker is
stored on the attempt (latency_ms_breakdown["ai"]) and logged as one line, so "what does a scan cost, and which call is the expensive one" is
answered from real numbers, never from a guess. Prices are dollars per million tokens and can be corrected here.
"""
import contextvars
import logging
import sys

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

    def add(self, label: str, model: str, tokens_in: int, tokens_out: int) -> None:
        self.calls.append({"label": label, "model": model, "in": tokens_in, "out": tokens_out, "usd": price(model, tokens_in, tokens_out)})

    @property
    def usd(self) -> float:
        return sum(c["usd"] for c in self.calls)

    def summary(self) -> dict:
        """Compact, JSON-safe: totals plus per-call-site totals, biggest cost first."""
        by: dict[str, dict] = {}
        for c in self.calls:
            row = by.setdefault(c["label"], {"calls": 0, "model": c["model"], "in": 0, "out": 0, "usd": 0.0})
            row["calls"] += 1
            row["in"] += c["in"]
            row["out"] += c["out"]
            row["usd"] += c["usd"]
        rows = sorted(by.items(), key=lambda kv: -kv[1]["usd"])
        return {"usd": round(self.usd, 5), "calls": len(self.calls), "in": sum(c["in"] for c in self.calls), "out": sum(c["out"] for c in self.calls),
                "by": {k: {**v, "usd": round(v["usd"], 5)} for k, v in rows}}


def start() -> Tracker:
    """Begin tracking for the work that follows (and the tasks it starts). Returns the tracker."""
    t = Tracker()
    _current.set(t)
    return t


def current() -> Tracker | None:
    return _current.get()


def log_line(tag: str, t: Tracker) -> None:
    s = t.summary()
    top = ", ".join(f"{k.split('.')[-1]} x{v['calls']} ${v['usd']:.4f}" for k, v in list(s["by"].items())[:4])
    log.info("ai_usage %s total=$%.4f calls=%d tokens_in=%d tokens_out=%d | %s", tag, s["usd"], s["calls"], s["in"], s["out"], top)


_installed = False
_GENERIC = {"_call_generate_llm", "_ask", "pick", "once", "one", "_call"}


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
        resp = await original(self, *args, **kwargs)
        try:
            t = _current.get()
            u = getattr(resp, "usage", None)
            if t is not None and u is not None:
                f = sys._getframe(1)
                label = f"{f.f_globals.get('__name__', '?').replace('app.', '')}.{f.f_code.co_name}"
                if f.f_code.co_name in _GENERIC and f.f_back is not None:   # a shared helper: say who asked it
                    label += f"<{f.f_back.f_code.co_name}"
                t.add(label, str(kwargs.get("model") or getattr(resp, "model", "")), int(u.prompt_tokens or 0), int(u.completion_tokens or 0))
        except Exception as exc:  # pragma: no cover
            log.debug("ai_usage: could not record a call (%s)", exc)
        return resp

    AsyncCompletions.create = create
    _installed = True
