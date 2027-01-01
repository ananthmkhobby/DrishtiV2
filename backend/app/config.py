import uuid
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator


def _normalise_db_url(url: str) -> str:
    """
    Map bare postgres:// / postgresql:// connection strings (as returned by
    Supabase, Railway, Render, Heroku, etc.) to the asyncpg driver URL that
    SQLAlchemy requires.  Also handles the sqlite+aiosqlite dev case.
    """
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://"):]
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        return "postgresql+asyncpg://" + url[len("postgresql://"):]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_name: str = "Drishti Backend"
    environment: str = "development"
    debug: bool = False
    api_prefix: str = "/v1"

    # CORS — comma-separated list of allowed origins for production.
    # Defaults to "*" in development; set explicitly in staging/prod.
    # Example: ALLOWED_ORIGINS=https://app.example.com,https://www.example.com
    allowed_origins: str = ""

    # Database — supports postgres://, postgresql://, postgresql+asyncpg://, sqlite+aiosqlite://
    database_url: str = "postgresql+asyncpg://aci:aci@localhost:5432/aci"

    @field_validator("database_url", mode="before")
    @classmethod
    def normalise_database_url(cls, v: str) -> str:
        return _normalise_db_url(v)

    # JWT
    jwt_secret_key: str = "change-me-before-production"
    jwt_algorithm: str = "HS256"
    jwt_expiry_minutes: int = 1440

    # Auth
    skip_auth: bool = False
    dev_teacher_id: uuid.UUID = uuid.UUID("00000000-0000-0000-0000-000000000001")

    # Storage
    use_s3: bool = False
    upload_dir: str = "./uploads"

    # AWS S3
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_region: str = "ap-south-1"
    s3_bucket: str = "aci-uploads"

    # OpenAI — set OPENAI_API_KEY in .env to enable real AI generation.
    openai_api_key: str = ""
    # Chat/vision provider switch: "openai" (default, live server) | "ollama" (local free vision/text)
    # | "gemini" (Google AI Studio OpenAI-compatible free tier) | "custom" (requires LLM_BASE_URL).
    # Moderation, Whisper and TTS stay pinned to OpenAI. Non-OpenAI providers require explicit
    # LLM_VISION_MODEL and LLM_TEXT_MODEL so a weak local model never silently replaces grading defaults.
    llm_provider: str = "openai"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_vision_model: str = ""
    llm_text_model: str = ""
    # Whisper language hint (ISO-639-1, e.g. "en", "hi", "ta"). Empty = auto-detect.
    # Auto-detect misreads Indian-accented English as Hindi and transcribes it in
    # Devanagari, so homes speaking English should set WHISPER_LANGUAGE=en.
    whisper_language: str = ""

    # DEMO: scripted grading with no AI key (see app/demo.py). Honoured only in
    # development/test. Remove with app/demo.py once OPENAI_API_KEY is available.
    demo_mode: bool = False
    # Read homework frames in memory using the offline handwriting reader.
    local_homework_scan: bool = False
    # Requires local scanning. Allow automatic and manual numeric grading.
    local_homework_grading: bool = False

    # Local Ollama for hints and checks, with OpenAI as the fallback.
    ollama_base_url: str = "http://localhost:11434"
    ollama_brain_model: str = "qwen2.5:3b"
    # ThinkStep guided-practice Gates E-H (solution-path validation,
    # misconception classification, hint generation, answer-leakage guard)
    # are a harder reasoning task than intent classification or Q&A — a
    # controlled test (12 real attempts across calculus/physics/chemistry,
    # 2026-09-10) found qwen2.5:3b produced 3/3 false "you have a
    # misconception" accusations on fully correct work, each of which came
    # back correct when the SAME input was re-run against gpt-4o. The PRD's
    # own accuracy bar treats a false accusation as far worse than a missed
    # one, so this defaults to cloud-only unless proven otherwise on
    # specific hardware — flip to true only after re-running that same kind
    # of test against the model actually deployed.
    practice_local_llm_enabled: bool = False

    # Models for reading the page (vision) and judging the steps. Swap in a newer model here after running evals/.
    practice_vision_model: str = "gpt-4o"
    practice_validate_model: str = "gpt-4.1-mini"
    # The reads that decide what the child wrote stay on a strong model. gpt-4.1-mini was tried for the blind second reading and for the reads that place
    # the circle: on clean synthetic pages it matched, but on a real photo (red marker on wood) it disagreed with the first reading more often (two extra
    # reads) and failed to place the circle, so it is NOT the default there. Change these only after running evals on real photos.
    practice_verify_model: str = "gpt-4o"
    practice_aux_vision_model: str = "gpt-4o"
    # Judging is cheap and mostly text: a small model judges first, and a verdict of "this is a mistake" is re-judged by the stronger model below
    # before a child is told so, so a false accusation needs both to agree. (On the 24 JEE pages: 12/12 correct work left alone, 12/12 mistakes caught.)
    practice_validate_confirm_model: str = "gpt-4o"
    # Model for the tutor's hints (text only, no photo): a hint is a few short sentences, and this model writes them as well at about a sixth of the cost.
    # Answer keys and grading stay on the stronger models above: a wrong key or verdict is far worse than a plain hint.
    practice_tutor_model: str = "gpt-4.1-mini"
    # Also send two magnified halves of the page with the full photo. The API shrinks every image to 768 px on its
    # short side, so small handwriting on a whole page loses detail; the halves keep it. Costs about 3x the image
    # tokens of a read. Turn off to save money once evals show it is not needed.
    practice_vision_zoom: bool = True
    # Circle the exact wrong number or sign on the child's photo (two extra vision calls per mistake; run beside the tutor reply).
    practice_mark_mistakes: bool = True
    # Hybrid offline OCR (RapidOCR) in the live practice loop: runs in parallel with extraction to verify
    # digits/signs locally (skipping the blind gpt-4o full-page read) and supplies grounded pixel boxes for
    # mistake circling. Falls back to the model whenever RapidOCR is absent, slow, or disagrees.
    practice_hybrid_ocr_enabled: bool = True
    practice_hybrid_ocr_timeout_sec: float = 2.0
    # Read-aloud for the lamp (POST /practice-stations/{id}/speech).
    practice_tts_model: str = "gpt-4o-mini-tts"
    practice_tts_voice: str = "nova"

    # The kid-facing buddy (routers/buddy.py). A small fast model is plenty for friendly chat.
    buddy_model: str = "gpt-4o-mini"
    # The buddy's spoken voice for live replies (POST /kid/children/{id}/buddy/speak). Each distinct line is made
    # once, then served from this folder, so repeats are free and work without internet.
    buddy_tts_model: str = "gpt-4o-mini-tts"
    buddy_tts_voice: str = "coral"
    buddy_voice_cache_dir: str = "voice_cache"
    buddy_voice_cache_max_files: int = 3000

    # Local Whisper (whisper.cpp's whisper-server, kept warm as its own
    # process — same "don't pay model-load cost per request" fix as
    # local_llm_enabled/Ollama's keep-alive) for the VOICE COMMAND path
    # only (/voice/transcribe, /voice/command). Measured on a Mac: ~40ms
    # per short command with a warm server vs 5-8s round-tripping to
    # OpenAI's Whisper API from a Pi. Falls back to the OpenAI path
    # automatically if the local server is unreachable.
    #
    # Deliberately NOT used for the long-form lecture-recording pipeline
    # (POST /sessions/{id}/audio in audio.py) — that path leans on
    # OpenAI's per-segment no_speech_prob/avg_logprob confidence scores
    # for hallucination filtering, which whisper.cpp's basic /inference
    # response doesn't provide. Short, deliberate command utterances
    # don't need that same guard; long recordings still do.
    local_whisper_enabled: bool = True
    local_whisper_url: str = "http://localhost:8080"

    # ── Used by the street (rides, quests, races, duels, market) ported from the ACI project ───────────────
    redis_url: str = "redis://localhost:6379/0"
    rate_limit_redis: bool = False  # share rate-limit counters between instances through REDIS_URL
    display_nearby: bool = True  # let a phone list second screens on its own network (needs trustworthy addresses: see TRUSTED_PROXY_HOPS)
    trusted_proxy_hops: int = 0  # reverse proxies in front; only then is X-Forwarded-For believed
    # A tiny in-process cache for reads many children ask for at once (a showdown's team bar, the street fair meter). Off = always exact.
    ttl_cache: bool = True
    # Classmates on Neighbourhood Lane (presence only: avatars and positions, never any text).
    presence_max_room: int = 30
    presence_tick_sec: float = 0.2
    presence_idle_sec: int = 120
    # Privacy: homework photos are deleted after this many days (0 = keep forever). The text of what was read is kept.
    photo_retention_days: int = 30
    openai_model_default: str = "gpt-4o"
    openai_model_mini: str = "gpt-4o-mini"
    ai_max_retries: int = 3
    ai_request_timeout_sec: int = 60

    # Parent onboarding (QR in the box -> /register -> code on the tablet -> first WhatsApp message).
    # How long the code shown after registering stays valid (the box may sit a while before it is opened).
    registration_code_ttl_hours: int = 72
    # Added in front of a 10-digit phone number typed without a country code.
    default_country_code: str = "91"
    # The WhatsApp Business number parents message "Hi" to, digits only (shown to the parent), and the wa.me link text.
    whatsapp_number: str = ""
    # Meta WhatsApp Cloud API. verify_token: the string you type in Meta's webhook setup. app_secret: signs each
    # webhook call (required outside development). access_token + phone_number_id: only needed to send the welcome reply.
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    # What the parent's first message says, and what the wa.me link pre-fills. "Hi" for a real number. For the Twilio
    # sandbox set it to "join <your-two-word-code>", which the sandbox requires before it will talk to a phone.
    whatsapp_prefill: str = "Hi"
    # Twilio (WhatsApp sandbox or a real sender). The webhook is POST /v1/whatsapp/twilio. auth_token signs every call;
    # webhook_url is the exact public address you typed into Twilio (it is part of what is signed), for example
    # https://abc123.ngrok-free.app/v1/whatsapp/twilio. Leave it empty only if the proxy forwards the real host.
    twilio_auth_token: str = ""
    twilio_webhook_url: str = ""
    # Needed only to download PHOTOS a parent sends (Twilio keeps them behind your account login). Text homework works without it.
    twilio_account_sid: str = ""
    # The number replies are sent from when we message first (for example "your worksheet is ready"). The sandbox number by default.
    twilio_whatsapp_from: str = "whatsapp:+14155238886"

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @property
    def is_test(self) -> bool:
        return self.environment == "test"

    @property
    def cors_origins(self) -> list[str]:
        """Parsed list of allowed CORS origins."""
        if self.allowed_origins:
            return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        if self.is_development:
            return ["*"]
        return []  # deny all in production unless ALLOWED_ORIGINS is set


@lru_cache
def get_settings() -> Settings:
    # Cached: Settings() re-reads .env and re-validates on every construction,
    # and get_settings() is called on hot request paths. Tests that change env
    # vars must call get_settings.cache_clear().
    return Settings()


_INSECURE_JWT_SECRETS = {"change-me-before-production", "test-secret-key-do-not-use-in-production"}
_VALID_LLM_PROVIDERS = {"openai", "ollama", "gemini", "custom", "claude-cli", "codex-cli"}


def validate_runtime_settings(settings: Settings) -> None:
    """Refuse to boot with invalid LLM provider config or unsafe non-dev/test auth config."""
    from urllib.parse import urlparse

    provider = (settings.llm_provider or "openai").strip().lower()
    if provider not in _VALID_LLM_PROVIDERS:
        raise RuntimeError(f"Unsafe configuration: LLM_PROVIDER must be one of {sorted(_VALID_LLM_PROVIDERS)}")
    if provider in {"claude-cli", "codex-cli"}:
        if not (settings.is_development or settings.is_test):
            raise RuntimeError(
                f"Unsafe configuration: LLM_PROVIDER={provider} is for local development/test only"
            )
        if settings.llm_base_url.strip():
            raise RuntimeError(
                f"Unsafe configuration: LLM_BASE_URL cannot be set when LLM_PROVIDER={provider}"
            )
        from app.cli_llm_adapter import find_cli_binary

        binary = "claude" if provider == "claude-cli" else "codex"
        if settings.is_development and not find_cli_binary(binary):
            raise RuntimeError(
                f"Unsafe configuration: `{binary}` CLI not found on PATH for LLM_PROVIDER={provider}"
            )
    if provider == "custom" and not settings.llm_base_url.strip():
        raise RuntimeError("Unsafe configuration: LLM_BASE_URL must be set when LLM_PROVIDER=custom")
    if provider == "gemini" and not settings.llm_api_key.strip():
        raise RuntimeError("Unsafe configuration: LLM_API_KEY must be set when LLM_PROVIDER=gemini")
    base = settings.llm_base_url.strip()
    if base and (urlparse(base).hostname or "").lower() != "api.openai.com" and provider != "ollama" and not settings.llm_api_key.strip():
        raise RuntimeError("Unsafe configuration: LLM_API_KEY must be set when LLM_BASE_URL points to a non-OpenAI host")
    if settings.is_development or settings.is_test:
        return
    problems = []
    if provider == "ollama":
        problems.append("LLM_PROVIDER=ollama is not allowed in staging/production")
    if settings.skip_auth:
        problems.append("SKIP_AUTH must be false outside development/test")
    if settings.jwt_secret_key in _INSECURE_JWT_SECRETS or len(settings.jwt_secret_key) < 32:
        problems.append("JWT_SECRET_KEY must be a unique secret of at least 32 characters")
    if "*" in settings.cors_origins:
        problems.append("ALLOWED_ORIGINS must not contain '*'")
    if problems:
        raise RuntimeError("Unsafe configuration: " + "; ".join(problems))
