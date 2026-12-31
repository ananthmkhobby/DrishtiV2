"""
Shared OpenAI-compatible AsyncOpenAI client pool and provider switch.

Keeps HTTP connections warm across calls (saving TCP/TLS setup per request) while staying safe
across pytest event loops and monkeypatched AsyncOpenAI classes:
  - openai.AsyncOpenAI is resolved at call time (so unit tests patching openai.AsyncOpenAI work).
  - Clients are cached in a WeakKeyDictionary keyed by the running event loop object itself, so
    closed loops are garbage-collected cleanly and never collide on reused memory addresses.
  - Key isolation is decided by the RESOLVED BASE URL (not just provider name): OPENAI_API_KEY
    is only ever sent to empty base_url or api.openai.com, never to another host.
  - Moderation, Whisper and TTS stay pinned to OpenAI via get_openai_client().
"""
from __future__ import annotations

import asyncio
import logging
import weakref
from typing import Any
from urllib.parse import urlparse

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
_GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
CLI_LLM_PROVIDERS = frozenset({"claude-cli", "codex-cli"})

# WeakKeyDictionary keyed by AbstractEventLoop -> {(client_cls, api_key, base_url): client}
_loop_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[tuple[type, str, str], Any]] = (
    weakref.WeakKeyDictionary()
)


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def is_openai_base_url(base_url: str) -> bool:
    """True only when `base_url` is empty (SDK default) or targets https://api.openai.com."""
    url = (base_url or "").strip()
    if not url:
        return True
    parsed = urlparse(url)
    return parsed.scheme.lower() == "https" and (parsed.hostname or "").lower() == "api.openai.com"


def _chat_base_url(settings: Settings) -> str:
    provider = (getattr(settings, "llm_provider", "openai") or "openai").strip().lower()
    base = (getattr(settings, "llm_base_url", "") or "").strip()
    if base:
        return base
    if provider == "ollama":
        return (getattr(settings, "ollama_base_url", "http://localhost:11434") or "").rstrip("/") + "/v1"
    if provider == "gemini":
        return _GEMINI_OPENAI_BASE_URL
    return ""


def effective_chat_api_key(settings: Settings | None = None, *, base_url: str | None = None) -> str:
    """
    Key passed into chat/vision pipelines. Returns empty string when the selected provider/URL is
    unconfigured. NEVER falls back to OPENAI_API_KEY when the resolved URL is not api.openai.com.
    """
    s = settings if settings is not None else get_settings()
    provider = (getattr(s, "llm_provider", "openai") or "openai").strip().lower()
    llm_key = getattr(s, "llm_api_key", "") or ""
    default_url = _chat_base_url(s)
    resolved_url = default_url if base_url is None else base_url

    if is_openai_base_url(resolved_url) and provider == "openai":
        return llm_key or getattr(s, "openai_api_key", "") or ""
    if provider in CLI_LLM_PROVIDERS:
        if not (s.is_development or s.is_test):
            return ""
        # Only return the local CLI marker when no explicit external base_url was forced.
        if base_url is None and not (getattr(s, "llm_base_url", "") or "").strip():
            return "cli-local"
        return ""
    # Non-OpenAI providers must declare explicit models so weak defaults never slip through.
    if provider != "openai" and not (
        (getattr(s, "llm_vision_model", "") or "").strip()
        and (getattr(s, "llm_text_model", "") or "").strip()
    ):
        return ""
    if provider == "ollama" and (base_url is None or base_url == default_url):
        return llm_key or "ollama"
    return llm_key or ""


def resolve_chat_model(default_model: str, *, vision: bool = False, settings: Settings | None = None) -> str:
    """
    Return the model id for a chat/vision call. For OpenAI (default) this returns default_model
    unchanged unless an explicit override is set. For local CLI subscription providers, defaults
    to "sonnet" (claude-cli) or the CLI's own default model (codex-cli) unless overridden. For
    other non-OpenAI providers, requires explicit LLM_VISION_MODEL / LLM_TEXT_MODEL.
    """
    s = settings if settings is not None else get_settings()
    provider = (getattr(s, "llm_provider", "openai") or "openai").strip().lower()
    override = ((getattr(s, "llm_vision_model", "") if vision else getattr(s, "llm_text_model", "")) or "").strip()
    if provider == "openai":
        return override or default_model
    if provider == "claude-cli":
        return override or "sonnet"
    if provider == "codex-cli":
        return override
    if not override:
        need = "LLM_VISION_MODEL" if vision else "LLM_TEXT_MODEL"
        raise RuntimeError(f"{need} must be set explicitly when LLM_PROVIDER={provider}")
    return override


def _get_cached_client(api_key: str, base_url: str) -> Any:
    import openai

    cls = openai.AsyncOpenAI
    is_real_openai = isinstance(cls, type) and cls.__module__.startswith("openai")
    # Pin real AsyncOpenAI clients explicitly to api.openai.com when base_url is empty so a
    # process-level OPENAI_BASE_URL env var can never silently redirect OPENAI_API_KEY elsewhere.
    effective_url = base_url or (_OPENAI_DEFAULT_BASE_URL if is_real_openai else "")
    loop = _running_loop()
    can_cache = loop is not None and not loop.is_closed() and is_real_openai
    cache_key = (cls, api_key, effective_url)
    if can_cache and loop is not None:
        bucket = _loop_clients.get(loop)
        if bucket is not None and cache_key in bucket:
            return bucket[cache_key]
    kwargs: dict[str, Any] = {"api_key": api_key}
    if effective_url:
        kwargs["base_url"] = effective_url
    client = cls(**kwargs)
    if can_cache and loop is not None:
        _loop_clients.setdefault(loop, {})[cache_key] = client
    return client


def get_chat_client(api_key: str = "", *, base_url: str | None = None, settings: Settings | None = None) -> Any:
    """
    Pooled AsyncOpenAI client for chat/vision completions (honors LLM_PROVIDER/LLM_BASE_URL).
    Key selection is governed by the resolved base URL: OPENAI_API_KEY is NEVER sent to any
    host other than api.openai.com. Local dev CLI providers (`claude-cli`, `codex-cli`) return
    a subprocess-backed adapter and are strictly blocked outside development/test environments.
    """
    s = settings if settings is not None else get_settings()
    provider = (getattr(s, "llm_provider", "openai") or "openai").strip().lower()
    if provider in CLI_LLM_PROVIDERS and base_url is None and not (getattr(s, "llm_base_url", "") or "").strip():
        if not (s.is_development or s.is_test):
            raise RuntimeError(f"LLM_PROVIDER={provider} is for local dev/test only and cannot run in {s.environment}")
        from app.cli_llm_adapter import CLILLMClient

        return CLILLMClient(provider)
    resolved_url = _chat_base_url(s) if base_url is None else base_url
    if is_openai_base_url(resolved_url):
        resolved_key = api_key or effective_chat_api_key(s, base_url=resolved_url)
    else:
        resolved_key = effective_chat_api_key(s, base_url=resolved_url)
        if not resolved_key:
            raise RuntimeError(
                f"LLM_API_KEY must be configured when targeting non-OpenAI endpoint ({resolved_url})"
            )
    return _get_cached_client(resolved_key, resolved_url)


def get_openai_client(api_key: str = "", *, settings: Settings | None = None) -> Any:
    """
    Pooled AsyncOpenAI client pinned strictly to OpenAI (for moderation, Whisper and TTS).
    Always prefers settings.openai_api_key when configured so a non-OpenAI LLM_API_KEY is
    never accidentally sent to OpenAI moderation/Whisper/TTS.
    """
    s = settings if settings is not None else get_settings()
    provider = (getattr(s, "llm_provider", "openai") or "openai").strip().lower()
    openai_key = getattr(s, "openai_api_key", "") or ""
    if openai_key:
        resolved_key = openai_key
    elif provider == "openai" and is_openai_base_url(_chat_base_url(s)):
        resolved_key = api_key or ""
    else:
        resolved_key = ""
    return _get_cached_client(resolved_key, "")


async def close_all() -> None:
    """Close cached clients cleanly on app shutdown."""
    clients: list[Any] = []
    for bucket in list(_loop_clients.values()):
        clients.extend(bucket.values())
    _loop_clients.clear()
    for client in clients:
        close = getattr(client, "close", None)
        if callable(close):
            try:
                await close()
            except Exception as exc:
                logger.debug("llm_client: close failed (%s)", exc)
