# FastAPI app factory — CORS, latency middleware, routers.
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

_server_dir = Path(__file__).resolve().parent.parent
_rag_dir = _server_dir / "rag"
# Load before route imports so GOOGLE_CALENDAR_* / JWT secrets are available
# when modules read os.environ (including lazily). Docker still injects env
# directly in production; these files matter for local monorepo layouts.
load_dotenv(_server_dir / ".env")
load_dotenv(_rag_dir / ".env")
load_dotenv(_server_dir.parent / ".env")
load_dotenv()  # cwd fallback

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

for _p in (str(_server_dir), str(_rag_dir)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from api.middleware.public_api import cors_origins, create_public_api, is_production
from api.deps import start_background_services, stop_background_services, warm_aura
from api.middleware.latency import register_latency_middleware
from api.middleware.security_headers import SecurityHeadersMiddleware
from api.routes.admin_routes import router as admin_router
from api.routes.calendar_routes import router as calendar_router
from api.routes.chat_routes import router as chat_router
from api.routes.document_routes import router as document_router
from api.routes.calendar_failure_routes import router as calendar_failure_router
from api.routes.error_routes import router as error_router
from api.routes.health_routes import router as health_router
from api.routes.identity_routes import router as identity_router
from api.routes.llm_key_routes import router as llm_key_router
from api.routes.two_factor_routes import router as two_factor_router
from api.routes.device_routes import router as device_router
from api.routes.platform_key_routes import router as platform_key_router
from api.routes.memory_routes import router as memory_router
from api.routes.history_routes import router as history_router
from api.routes.personal_profile_routes import router as personal_profile_router
from api.routes.speech_routes import router as speech_router
from api.routes.feature_routes import router as feature_router
from api.routes.pulse_admin_routes import router as pulse_admin_router
from api.routes.pulse_routes import router as pulse_router
from api.routes.admin_log_routes import router as admin_log_router
from api.routes.timetable_routes import router as timetable_router, push_router, profile_router
from api.routes.bug_report_routes import router as bug_report_router


def _validate_production_config() -> None:
    """Fail fast on missing production-critical configuration."""
    if not is_production():
        return
    missing: list[str] = []
    if not os.getenv("PROD_FRONTEND_ORIGIN"):
        missing.append("PROD_FRONTEND_ORIGIN")
    if not os.getenv("INTERNAL_JWT_SECRET"):
        missing.append("INTERNAL_JWT_SECRET")
    if not os.getenv("INTERNAL_RESOLVE_SECRET"):
        missing.append("INTERNAL_RESOLVE_SECRET")
    # Shared question quota across gunicorn workers — in-memory fallback is
    # worker-local and lets a botnet burn daily limits N×workers times.
    if not os.getenv("REDIS_URL", "").strip():
        missing.append("REDIS_URL")
    if missing:
        raise RuntimeError(
            "Production config incomplete — set: " + ", ".join(missing)
        )
    unsafe = [name for name in ("DISABLE_DLS_FILTER", "DISABLE_PINECONE_DLS_FILTER")
              if os.getenv(name, "").strip().lower() == "true"]
    if unsafe:
        raise RuntimeError("Only for local evaluation, remove in production: " + ", ".join(unsafe))


@asynccontextmanager
async def _lifespan(application: FastAPI):
    _validate_production_config()
    # AURA_WARMUP=0 opts out for deployments serving non-chat routes.
    if os.getenv("AURA_WARMUP", "1") != "0":
        await warm_aura()
    start_background_services()
    try:
        yield
    finally:
        stop_background_services()


def create_app() -> FastAPI:
    application = create_public_api(lifespan=_lifespan)

    # Credentials require explicit origins (browsers reject "*" with credentials).
    allowed_origins = cors_origins()

    register_latency_middleware(application)

    # Defense-in-depth security headers on every backend response. Added last
    # so it wraps outermost; pure-ASGI so it never buffers SSE responses.
    application.add_middleware(SecurityHeadersMiddleware)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Login/refresh/logout stay in NextAuth — no auth_router here.
    application.include_router(identity_router)
    application.include_router(admin_router)
    application.include_router(error_router)
    application.include_router(calendar_failure_router)
    application.include_router(calendar_router)
    application.include_router(feature_router)
    application.include_router(pulse_router)
    application.include_router(pulse_admin_router)
    application.include_router(admin_log_router)
    application.include_router(timetable_router)
    application.include_router(push_router)
    application.include_router(profile_router)
    application.include_router(chat_router)
    application.include_router(memory_router)
    application.include_router(history_router)
    application.include_router(personal_profile_router)
    application.include_router(llm_key_router)
    application.include_router(two_factor_router)
    application.include_router(device_router)
    application.include_router(platform_key_router)
    application.include_router(speech_router)
    application.include_router(document_router)
    application.include_router(health_router)
    application.include_router(bug_report_router)

    ffmpeg_path = os.getenv("FFMPEG_BINARY_PATH")
    if ffmpeg_path and os.path.exists(ffmpeg_path):
        if ffmpeg_path not in os.environ.get("PATH", ""):
            os.environ["PATH"] += os.pathsep + ffmpeg_path

    return application


app = create_app()
