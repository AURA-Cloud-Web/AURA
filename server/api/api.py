import os
import sys
import tempfile
import asyncio
import logging
from typing import Annotated, List, Optional
from pathlib import Path

server_dir = Path(__file__).resolve().parent.parent
rag_dir    = server_dir / "rag"
for p in (str(server_dir), str(rag_dir)):
    if p not in sys.path:
        sys.path.insert(0, p)

logger = logging.getLogger(__name__)

# Load dotenv before route modules that read GOOGLE_CALENDAR_* / JWT secrets
# at import time. Prefer server/.env, then server/rag/.env, then repo-root .env
# (common local layout — docker injects env vars directly in production).
from dotenv import load_dotenv
load_dotenv(server_dir / ".env")
load_dotenv(rag_dir / ".env")
load_dotenv(server_dir.parent / ".env")

from fastapi import UploadFile, File, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from api.upload_checks import is_audio
from api.auth import require_identity, Identity
from api.middleware.security_headers import SecurityHeadersMiddleware
from api.routes.identity_routes import router as identity_router
from api.routes.feature_routes import router as feature_router
from api.routes.pulse_admin_routes import router as pulse_admin_router
from api.routes.pulse_routes import router as pulse_router
from api.routes.admin_log_routes import router as admin_log_router
from api.routes.llm_key_routes import router as llm_key_router
from api.routes.two_factor_routes import router as two_factor_router
from api.routes.device_routes import router as device_router
from api.routes.platform_key_routes import router as platform_key_router
from api.routes.admin_routes import router as admin_router
from api.routes.calendar_routes import router as calendar_router
from api.routes.timetable_routes import router as timetable_router, push_router, profile_router
from api.routes.chat_routes import router as chat_router
from api.routes.memory_routes import router as memory_router
from api.routes.history_routes import router as history_router
from api.routes.personal_profile_routes import router as personal_profile_router
from api.routes.calendar_failure_routes import router as calendar_failure_router
from api.routes.error_routes import router as error_router
from api.routes.bug_report_routes import router as bug_report_router

from api.deps import speech_slot, warm_aura
from pipeline import feature_switches
from api.middleware.public_api import cors_origins, create_public_api, is_production

app = create_public_api()
_database_startup = None
if os.getenv("AURA_PREPARE_DATABASE") == "1":
    from api.database_startup import DatabaseStartup, StartupGate
    _database_startup = DatabaseStartup()
    app.add_middleware(StartupGate, bootstrap=_database_startup)

ALLOWED_ORIGINS = cors_origins()


# ── Latency & Prometheus Middleware (pure ASGI — safe for SSE streams) ───
import time
from fastapi import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from api.metrics import REQUEST_COUNT, REQUEST_LATENCY, metrics_response
from api.middleware.latency import register_latency_middleware

# ── Prometheus scrape endpoint (architecture doc: aura-prometheus) ────────
async def metrics():
    body, content_type = metrics_response()
    return Response(content=body, media_type=content_type)


if not is_production():
    app.add_api_route("/metrics", metrics, methods=["GET"])


class _PrometheusASGIMiddleware:
    def __init__(self, asgi_app: ASGIApp) -> None:
        self.app = asgi_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == "/metrics":
            await self.app(scope, receive, send)
            return
        t0 = time.time()
        status_code = 500

        async def _send(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            duration = time.time() - t0
            route = scope.get("route")
            path = getattr(route, "path", "unmatched")
            method = scope.get("method", "GET")
            REQUEST_LATENCY.labels(method=method, path=path).observe(duration)
            REQUEST_COUNT.labels(method=method, path=path, status=status_code).inc()


app.add_middleware(_PrometheusASGIMiddleware)
register_latency_middleware(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Defense-in-depth security headers on every backend response (the backend is
# also reachable directly at /backend/ through nginx). Pure-ASGI so it never
# buffers streaming responses.
app.add_middleware(SecurityHeadersMiddleware)

# ── Routers ──────────────────────────────────────────────────────────────
# identity_router: /internal/resolve-identity (called by Next.js at login)
# admin_router:    /admin/* (role_bindings management)
# No auth_router — login/refresh/logout are handled entirely by NextAuth.js
app.include_router(identity_router)
app.include_router(admin_router)
app.include_router(error_router)
app.include_router(calendar_failure_router)
app.include_router(calendar_router)
app.include_router(feature_router)
app.include_router(pulse_router)
app.include_router(pulse_admin_router)
app.include_router(admin_log_router)
app.include_router(timetable_router)
app.include_router(push_router)
app.include_router(profile_router)
# chat_router: /chat (blocking) + /chat/stream (SSE) — the Next.js proxy at
# app/api/chat/route.ts calls /chat/stream. Must be registered here or the
# frontend gets 502 "Backend error" ("AURA temporarily unavailable").
app.include_router(chat_router)
app.include_router(memory_router)
app.include_router(history_router)
app.include_router(personal_profile_router)
app.include_router(llm_key_router)
app.include_router(two_factor_router)
app.include_router(device_router)
app.include_router(platform_key_router)
app.include_router(bug_report_router)


@app.on_event("startup")
async def _start_timetable_scheduler():
    """Kicks off the '10 minutes before class' push-notification background
    job. See pipeline/timetable/notifier.py for the tick logic."""
    # Fail closed on production-critical config when serving via api.api:app
    # (gunicorn entrypoint). Mirror api.app._validate_production_config.
    if is_production():
        missing: list[str] = []
        if not os.getenv("PROD_FRONTEND_ORIGIN"):
            missing.append("PROD_FRONTEND_ORIGIN")
        if not os.getenv("INTERNAL_JWT_SECRET"):
            missing.append("INTERNAL_JWT_SECRET")
        if not os.getenv("INTERNAL_RESOLVE_SECRET"):
            missing.append("INTERNAL_RESOLVE_SECRET")
        if not os.getenv("REDIS_URL", "").strip():
            missing.append("REDIS_URL")
        if missing:
            raise RuntimeError(
                "Production config incomplete — set: " + ", ".join(missing)
            )

    # One line per worker naming the metrics mode — during an incident this is
    # how you tell whether /metrics is aggregated or per-worker (OBS-01).
    from api.metrics_multiproc import status as _metrics_status
    logging.getLogger("aura.startup").info("[metrics] pid %s: %s", os.getpid(), _metrics_status())

    if _database_startup is not None:
        _database_startup.task = asyncio.create_task(_database_startup.start(_warm_and_start_services))
        return
    await _warm_and_start_services()


async def _warm_and_start_services():
    if os.getenv("AURA_WARMUP", "1") != "0":
        await warm_aura()

    from api.deps import start_background_services
    start_background_services()


@app.on_event("shutdown")
async def _stop_timetable_scheduler():
    if _database_startup is not None:
        await _database_startup.stop()
    from api.deps import stop_background_services
    stop_background_services()

# ── Whisper concurrency lock ──────────────────────────────────────────────
# Cap concurrent RAG/LLM asks (same policy as api.deps.chat_queue_lock).
_chat_limit = max(1, int(os.getenv("CHAT_CONCURRENCY", "4")))
chat_queue_lock = asyncio.Semaphore(_chat_limit)

ffmpeg_path = os.getenv("FFMPEG_BINARY_PATH")
if ffmpeg_path and os.path.exists(ffmpeg_path):
    if ffmpeg_path not in os.environ.get("PATH", ""):
        os.environ["PATH"] += os.pathsep + ffmpeg_path

UNIVERSITY_PROMPT = (
    "Dhirubhai Ambani University, DAU, DA-IICT, Gandhinagar. "
    "B.Tech ICT, B.Tech CS AI, B.Tech ECE, BS-MS, M.Tech, M.Sc, M.Des, Ph.D. "
    "AURA, CGPA, semester, admissions, fees, hostel, scholarship, placement."
)

# ── Request models ────────────────────────────────────────────────────────
class HistoryTurn(BaseModel):
    role:    str = Field(..., max_length=32)
    content: str = Field(..., max_length=20_000)

class UserProfile(BaseModel):
    # Display/personalisation only — role and identity come from the
    # Next.js-minted internal JWT verified by require_identity(), never here.
    name:      Optional[str]       = Field(None, max_length=200)
    branch:    Optional[str]       = Field(None, max_length=200)
    year:      Optional[str]       = Field(None, max_length=50)
    semester:  Optional[str]       = Field(None, max_length=50)
    interests: Optional[str]       = Field(None, max_length=1000)
    subjects:  Optional[List[Annotated[str, Field(max_length=100)]]] = Field(None, max_length=50)

class ChatRequest(BaseModel):
    question:       str                         = Field(..., min_length=1, max_length=2000)
    history:        Optional[List[HistoryTurn]] = Field(None, max_length=20)
    userProfile:    Optional[UserProfile]       = None
    studentProfile: Optional[UserProfile]       = None

    def resolved_profile(self) -> Optional[UserProfile]:
        return self.studentProfile or self.userProfile

ALLOWED_AUDIO   = {".wav", ".mp3", ".m4a", ".mp4", ".webm", ".ogg", ".flac"}
MAX_AUDIO_BYTES = 25 * 1024 * 1024

# ── /speech ───────────────────────────────────────────────────────────────
@app.post("/speech", dependencies=[Depends(feature_switches.require("voice"))])
async def speech(
    file:     UploadFile = File(...),
    identity: Identity   = Depends(require_identity),
):
    temp_path = None
    try:
        if not file.filename:
            raise HTTPException(status_code=400, detail="No filename provided")
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in ALLOWED_AUDIO:
            raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}")

        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            # Capture the path immediately so the finally block always cleans up,
            # including when the size cap trips mid-write (delete=False otherwise
            # leaks the partial file to disk — a disk-fill DoS vector).
            temp_path = tmp.name
            size = 0
            while chunk := await file.read(1024 * 1024):
                if size == 0 and not is_audio(chunk):
                    raise HTTPException(status_code=400, detail="This file is not a sound recording")
                size += len(chunk)
                if size > MAX_AUDIO_BYTES:
                    raise HTTPException(status_code=413, detail="Audio file too large")
                tmp.write(chunk)

        async with speech_slot(identity):
            # Defer Whisper import/load until first /speech call so /health can boot.
            from pipeline.speech import transcribe_audio

            question = await run_in_threadpool(
                transcribe_audio, temp_path, initial_prompt=UNIVERSITY_PROMPT
            )
        return {"text": question}

    except HTTPException:
        raise
    except Exception as e:
        logger.error("[speech] transcription failed: %s", e)
        raise HTTPException(status_code=500, detail="Transcription failed. Please try again.")
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)

from api.routes.document_routes import DATA_ROOT, get_document, router as document_router
from api.routes.health_routes import health_detail, router as health_router

app.include_router(document_router)
app.include_router(health_router)
