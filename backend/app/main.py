"""
Project Cura - FastAPI Application Entry Point.

Creates the FastAPI app with CORS middleware, rate limiting,
router registration, lifespan management for Whisper model
pre-loading and admin user bootstrap, and health check.
"""

import asyncio
import contextlib
import hmac
import logging
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes_auth import router as auth_router
from app.api.routes_consultation import router as consultation_router
from app.api.routes_database import router as database_router
from app.api.routes_fhir import router as fhir_router
from app.api.routes_patients import router as patients_router
from app.api.ws_audio import router as ws_router
from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import DatabaseUnavailable, QuotaExceeded
from app.core.logging import configure_logging
from app.core.metrics import snapshot_metrics
from app.core.sentry import init_sentry
from app.middleware import auth as auth_middleware
from app.middleware.auth import require_role
from app.middleware.rate_limiter import RateLimiterMiddleware
from app.middleware.request_id import RequestIDMiddleware
from app.models.schemas import HealthResponse
from app.services import transcriber
from app.services.quota import get_quota_usage
from app.worker import process_one_pending_job, run_worker_loop

_TICK_MAX_PER_MINUTE = 6
_TICK_WINDOW_SECONDS = 60.0
_tick_calls: list[float] = []

_READINESS_CACHE_TTL_SECONDS = 30.0
_readiness_cache: dict[str, object] = {"expires_at": 0.0, "status_code": 503, "payload": None}


def reset_readiness_cache() -> None:
    """Clear cached /api/v1/ready result (used between readiness unit tests)."""
    _readiness_cache["expires_at"] = 0.0
    _readiness_cache["status_code"] = 503
    _readiness_cache["payload"] = None


async def _check_deepgram_reachable(api_key: str) -> bool:
    """Verify Deepgram Cloud REST API reachability within a short readiness timeout."""
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                "https://api.deepgram.com/v1/projects",
                headers={"Authorization": f"Token {api_key}"},
                timeout=3.0,
            )
            return resp.status_code == 200
    except Exception:
        return False


logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.

    Pre-loads the Whisper model and bootstraps the admin user at startup.
    """
    logger.info("Project Cura API v2.0.0 starting up...")

    # Validate required configuration immediately on startup
    settings = get_settings()

    # Verify Postgres database connectivity and record readiness flag
    from app.models.database import check_db_connection

    app.state.db_ready = await check_db_connection()

    # Pre-load Whisper model only if Deepgram is NOT configured (Whisper is the fallback)
    has_deepgram = bool(settings.DEEPGRAM_API_KEY and len(settings.DEEPGRAM_API_KEY.strip()) > 0)

    if has_deepgram:
        logger.info("Deepgram API key detected — using Deepgram as primary STT engine.")
        logger.info("Whisper model will lazy-load only if Deepgram fails (fallback mode).")
    else:
        try:
            logger.info("No Deepgram API key — pre-loading local Whisper model...")
            transcriber.load_model()
            logger.info("Whisper model pre-loaded successfully.")
        except Exception as e:
            logger.error("Failed to pre-load Whisper model: %s", e)
            logger.warning("Whisper model will be loaded on first transcription request.")

    # Bootstrap admin user
    try:
        await auth_middleware.bootstrap_admin_user()
    except Exception as e:
        logger.error("Failed to bootstrap admin user: %s", e)

    stop_event = asyncio.Event()
    worker_task: asyncio.Task[None] | None = None
    if settings.WORKER_ENABLED:
        worker_task = asyncio.create_task(run_worker_loop(stop_event))

    try:
        yield
    finally:
        stop_event.set()
        if worker_task is not None:
            if not worker_task.done():
                worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker_task

    logger.info("Project Cura API shutting down...")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application based on current settings."""
    settings = get_settings()
    configure_logging(level=settings.LOG_LEVEL, service_name="cura-api")
    init_sentry()
    is_production = settings.APP_ENV.strip().lower() == "production"

    application = FastAPI(
        title="Project Cura API",
        description=(
            "Healthcare AI Documentation Platform — "
            "Real-time medical consultation transcription, "
            "SOAP note generation, clinical auditing, billing code extraction, "
            "and FHIR bundle management."
        ),
        version="2.0.0",
        lifespan=lifespan,
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(RateLimiterMiddleware)
    application.add_middleware(RequestIDMiddleware)

    @application.exception_handler(DatabaseUnavailable)
    async def database_unavailable_handler(_request: Request, _exc: DatabaseUnavailable):
        return JSONResponse(
            status_code=503,
            content={"detail": "Database is temporarily unavailable"},
        )

    @application.exception_handler(QuotaExceeded)
    async def quota_exceeded_handler(_request: Request, exc: QuotaExceeded):
        return JSONResponse(
            status_code=429,
            content={
                "code": "quota_exceeded",
                "detail": str(exc),
                "reset_at": getattr(exc, "reset_at", ""),
            },
        )

    application.include_router(auth_router)
    application.include_router(consultation_router)
    if not is_production:
        application.include_router(database_router)
    application.include_router(patients_router)
    application.include_router(fhir_router)
    application.include_router(ws_router)

    @application.get("/", tags=["Root"])
    async def root() -> dict:
        """Root endpoint returning a welcome message."""
        return {
            "message": "Welcome to Project Cura API",
            "version": "2.0.0",
            "api_prefix": "/api/v1",
            "docs": None if is_production else "/docs",
            "health": "/api/v1/health",
        }

    @application.get("/api/v1/health", response_model=HealthResponse, tags=["Health"])
    async def health_check(request: Request) -> HealthResponse:
        """
        Lightweight liveness probe (no live DB or external network round trips).
        For dependency readiness (Postgres, Groq, Deepgram), use GET /api/v1/ready.
        """
        current_settings = get_settings()

        groq_configured = bool(
            current_settings.GROQ_API_KEY and len(current_settings.GROQ_API_KEY.strip()) > 0
        )
        supabase_connected = bool(getattr(request.app.state, "db_ready", False))
        deepgram_configured = bool(
            current_settings.DEEPGRAM_API_KEY and len(current_settings.DEEPGRAM_API_KEY.strip()) > 0
        )

        whisper_status = transcriber.is_model_loaded() or deepgram_configured

        return HealthResponse(
            status="healthy",
            whisper_loaded=whisper_status,
            groq_configured=groq_configured,
            supabase_connected=supabase_connected,
            deepgram_configured=deepgram_configured,
            version="2.0.0",
        )

    @application.get("/api/v1/ready", tags=["Health"])
    async def readiness_check(request: Request) -> JSONResponse:
        """
        Readiness probe checking Postgres connectivity, Groq API key presence,
        and Deepgram reachability (when configured). Cached for 30 seconds.
        """
        now = time.monotonic()
        cached_payload = _readiness_cache.get("payload")
        expires_at = float(_readiness_cache.get("expires_at") or 0.0)
        if cached_payload is not None and now < expires_at:
            payload = dict(cached_payload)  # type: ignore[arg-type]
            payload["cached"] = True
            return JSONResponse(
                status_code=int(_readiness_cache.get("status_code") or 503),  # type: ignore[arg-type]
                content=payload,
            )

        from app.models.database import check_db_connection

        current_settings = get_settings()
        db_ok = await check_db_connection()
        request.app.state.db_ready = db_ok

        groq_ok = bool(current_settings.GROQ_API_KEY and current_settings.GROQ_API_KEY.strip())
        dg_key = (current_settings.DEEPGRAM_API_KEY or "").strip()
        deepgram_reachable: bool | None = None
        if dg_key:
            deepgram_reachable = await _check_deepgram_reachable(dg_key)

        is_ready = db_ok and groq_ok and (deepgram_reachable is not False)
        status_code = 200 if is_ready else 503
        payload = {
            "status": "ready" if is_ready else "not_ready",
            "cached": False,
            "checked_at": datetime.now(UTC).isoformat(),
            "checks": {
                "database": db_ok,
                "groq_configured": groq_ok,
                "deepgram": (
                    {"configured": True, "reachable": bool(deepgram_reachable)}
                    if dg_key
                    else {"configured": False, "reachable": None}
                ),
            },
        }
        _readiness_cache["expires_at"] = now + _READINESS_CACHE_TTL_SECONDS
        _readiness_cache["status_code"] = status_code
        _readiness_cache["payload"] = payload
        return JSONResponse(status_code=status_code, content=payload)

    @application.get("/api/v1/metrics", tags=["Observability"])
    async def get_metrics(
        _admin: dict = Depends(auth_middleware.require_role("admin")),
    ) -> dict:
        """Expose in-process counters and stage timing summaries (admin role only)."""
        return snapshot_metrics()

    @application.get(
        "/api/health",
        response_model=HealthResponse,
        tags=["Health"],
        include_in_schema=False,
    )
    async def health_check_legacy(request: Request) -> HealthResponse:
        """Legacy health check endpoint for backward compatibility."""
        return await health_check(request)

    @application.post("/internal/tick", tags=["Internal"], include_in_schema=False)
    async def internal_tick(
        request: Request,
        x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    ) -> dict:
        """
        Keepalive + single job tick endpoint triggered by scheduled GitHub Action.
        Requires a configured INTERNAL_TICK_SECRET and enforces a strict rate cap.
        """
        if not x_internal_secret:
            raise HTTPException(status_code=401, detail="Internal authentication required")

        current_settings = get_settings()
        expected = (current_settings.INTERNAL_TICK_SECRET or "").strip()
        if not expected:
            raise HTTPException(status_code=503, detail="Internal tick not configured")

        if not hmac.compare_digest(x_internal_secret.strip(), expected):
            raise HTTPException(status_code=401, detail="Invalid internal secret")

        now = time.monotonic()
        cutoff = now - _TICK_WINDOW_SECONDS
        recent = [ts for ts in _tick_calls if ts > cutoff]
        if len(recent) >= _TICK_MAX_PER_MINUTE:
            _tick_calls[:] = recent
            raise HTTPException(
                status_code=429,
                detail="Internal tick rate limit exceeded",
                headers={"Retry-After": str(int(_TICK_WINDOW_SECONDS))},
            )
        recent.append(now)
        _tick_calls[:] = recent

        from app.models.database import check_db_connection

        db_ok = await check_db_connection()
        request.app.state.db_ready = db_ok
        processed = await process_one_pending_job() if db_ok else False
        return {"status": "ok", "db_ready": db_ok, "processed_job": processed}

    @application.get("/api/v1/admin/quota", tags=["Admin"])
    async def get_admin_quota(
        org_id: str | None = None,
        user: dict = Depends(require_role("admin")),
    ) -> dict:
        """Return today's UTC LLM call and Deepgram audio usage for an organization."""
        target_org = (org_id or user.get("org_id") or DEFAULT_ORG_ID).strip() or DEFAULT_ORG_ID
        return await get_quota_usage(org_id=target_org)

    return application


app = create_app()
