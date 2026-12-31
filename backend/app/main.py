import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings, validate_runtime_settings
from app.exceptions import ACIError, aci_error_handler, generic_exception_handler, validation_error_handler
from app.routers import (learning, display, adventure, auth, buddies, buddy, delivery_jobs, device, duel, family, health, history, market, neighbourhood, onboarding,
                         practice, presence, race, ride, showdown, textbooks, town, wifi, worksheets)

# Without this, the root logger defaults to WARNING and every logger.info(...)
# call across the app (grading pipeline, etc.) is silently
# dropped — only warnings/errors reach the console/journal.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

logger = logging.getLogger(__name__)


async def _recover_stuck_processing() -> None:
    """
    On startup, re-queue any PracticeAttempt left at 'processing'. Grading runs in
    FastAPI BackgroundTasks (in-process, not persisted), so a restart mid-grade would
    otherwise leave the attempt stuck forever. Nothing from a previous process can
    still be running, so every such row is re-queued.
    """
    from sqlalchemy import select as sa_select

    from app.database import _get_session_factory
    from app.models.practice_attempt import PracticeAttempt

    factory = _get_session_factory()
    async with factory() as db:
        try:
            stuck = (
                await db.execute(sa_select(PracticeAttempt.id).where(PracticeAttempt.status == "processing"))
            ).scalars().all()
        except Exception as exc:
            logger.warning("Stuck-processing recovery scan failed (non-fatal): %s", exc)
            return

    if stuck:
        logger.info("Recovering %d practice attempt(s) stuck at 'processing' from a prior process", len(stuck))
        from app.routers.practice import _run_attempt_background
        for attempt_id in stuck:
            asyncio.create_task(_run_attempt_background(attempt_id))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    validate_runtime_settings(settings)
    import pathlib
    pathlib.Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    await _recover_stuck_processing()
    try:
        yield
    finally:
        from app import llm_client

        await llm_client.close_all()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="Drishti Backend",
        description="Drishti – homework and concept learning for children, set by their guardian",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        # Credentials + wildcard origin is rejected by browsers and unsafe; only
        # allow credentials when origins are an explicit allow-list.
        allow_credentials="*" not in settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_exception_handler(ACIError, aci_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, generic_exception_handler)

    prefix = settings.api_prefix

    app.include_router(health.router)
    app.include_router(auth.router, prefix=prefix)
    app.include_router(family.router, prefix=prefix)
    app.include_router(practice.router, prefix=prefix)
    app.include_router(device.router, prefix=prefix)
    app.include_router(buddy.router, prefix=prefix)
    app.include_router(history.router, prefix=prefix)
    app.include_router(onboarding.router, prefix=prefix)
    app.include_router(textbooks.router, prefix=prefix)
    app.include_router(worksheets.router, prefix=prefix)
    app.include_router(town.router, prefix=prefix)
    app.include_router(wifi.router, prefix=prefix)
    app.include_router(display.router, prefix=prefix)
    for r in (learning, adventure, market, delivery_jobs, showdown, neighbourhood, presence, buddies, race, duel, ride):
        app.include_router(r.router, prefix=prefix)

    return app


app = create_app()
