"""
Project Cura - FastAPI Application Entry Point.

Creates the FastAPI app with CORS middleware, rate limiting,
router registration, lifespan management for Whisper model
pre-loading and admin user bootstrap, and health check.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes_auth import router as auth_router
from app.api.routes_consultation import router as consultation_router
from app.api.routes_database import router as database_router
from app.api.routes_fhir import router as fhir_router
from app.api.routes_patients import router as patients_router
from app.api.ws_audio import router as ws_router
from app.config import get_settings
from app.core.errors import DatabaseUnavailable
from app.middleware.auth import bootstrap_admin_user
from app.middleware.rate_limiter import RateLimiterMiddleware
from app.models.schemas import HealthResponse
from app.services.transcriber import is_model_loaded, load_model

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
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
            load_model()
            logger.info("Whisper model pre-loaded successfully.")
        except Exception as e:
            logger.error("Failed to pre-load Whisper model: %s", e)
            logger.warning("Whisper model will be loaded on first transcription request.")

    # Bootstrap admin user
    try:
        await bootstrap_admin_user()
    except Exception as e:
        logger.error("Failed to bootstrap admin user: %s", e)

    yield

    logger.info("Project Cura API shutting down...")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application based on current settings."""
    settings = get_settings()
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

    @application.exception_handler(DatabaseUnavailable)
    async def database_unavailable_handler(_request: Request, _exc: DatabaseUnavailable):
        return JSONResponse(
            status_code=503,
            content={"detail": "Database is temporarily unavailable"},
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
        API health check endpoint.

        Returns the status of critical subsystems:
        - Whisper model loading status
        - Groq API key configuration
        - Database connection readiness
        """
        from app.models.database import is_db_ready

        current_settings = get_settings()

        groq_configured = bool(
            current_settings.GROQ_API_KEY and len(current_settings.GROQ_API_KEY) > 0
        )
        supabase_connected = bool(getattr(request.app.state, "db_ready", False) or is_db_ready())
        deepgram_configured = bool(
            current_settings.DEEPGRAM_API_KEY and len(current_settings.DEEPGRAM_API_KEY.strip()) > 0
        )

        whisper_status = is_model_loaded() or deepgram_configured

        return HealthResponse(
            status="healthy",
            whisper_loaded=whisper_status,
            groq_configured=groq_configured,
            supabase_connected=supabase_connected,
            deepgram_configured=deepgram_configured,
            version="2.0.0",
        )

    @application.get(
        "/api/health",
        response_model=HealthResponse,
        tags=["Health"],
        include_in_schema=False,
    )
    async def health_check_legacy(request: Request) -> HealthResponse:
        """Legacy health check endpoint for backward compatibility."""
        return await health_check(request)

    return application


app = create_app()
