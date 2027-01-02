"""
api/main.py — FastAPI entry point for Hahlou.

Key architecture decisions
--------------------------
* CPU-bound work (librosa preprocessing + ONNX inference) is dispatched to a
  dedicated ThreadPoolExecutor so the asyncio event loop is NEVER blocked.
  See CRIT-04 and HIGH-08 in the audit report.

* A module-level ThreadPoolExecutor is created once at startup and shut down
  cleanly via the lifespan context manager.  We do NOT create a new executor
  per request (which would spawn uncontrolled threads).

* A Semaphore caps the number of concurrent inference jobs, preventing CPU
  saturation under burst load.

* All non-health endpoints require the X-API-Key header (see api/security.py).
  See CRIT-03, CRIT-06 in the audit report.

* CORS allow_origins is now environment-configurable (not wildcard).
  See CRIT-01 in the audit report.

* File uploads are size-limited (50 MB hard cap) and validated before
  expensive processing.  See CRIT-05, HIGH-01, CRIT-08, HIGH-19.

* WebSocket messages are size-capped (1 MB) to prevent memory exhaustion.
  See HIGH-12 in the audit report.

* Internal error details (filesystem paths, stack traces) are never surfaced
  to clients.  See HIGH-19 in the audit report.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import time as _time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Optional
from uuid import UUID

import numpy as np

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    Security,
    UploadFile,
    File,
    Form,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.auth import (
    AuthContext,
    InvalidTokenError,
    consume_ws_ticket,
    decode_access_token,
    get_current_user,
    get_optional_user,
)
from api.core.database import _ensure_sqlite_schema, get_db
from api.core.phone import try_normalize_phone_e164
from api.core.rate_limit import (
    extract_client_ip,
    get_rate_limiter,
    get_stream_tracker,
)
from api.dependencies import get_session, init_model, is_model_loaded
from api.models.models import AudioScan, Verdict
from api.repositories.scan_repository import ScanRepository
from api.repositories.telecom_repository import TelephonySessionRepository
from api.repositories.user_repository import UserRepository
from api.routes import auth_v2, health, me_v2, otp, telecom_v2, users
from api.schemas import WsTicketResponseV2
from api.security import _api_key_header, require_api_key, verify_api_key_value
from src.audio_io import FFMPEG_CONTAINER_EXTS, has_ffmpeg_decoder
from src.config import CALIBRATION_PATH
from src.features import _decode_audio_bytes
from src.pipeline import (
    preprocess_audio,
    run_inference,
    classify,
    StreamPipeline,
)
from src.risk_engine import RiskEngine
from src.context_layer import CallContextAnalyzer, CallContextTracker, ContextAnalysisResult
from src.fusion_engine import DecisionFusionEngine
from src.scoring import PlattCalibrator, score_audio_robust

# ── Configuration from environment ────────────────────────────────────────────
# CORS: restrict to explicit allowed origins (supports comma-separated
# HAHLOU_FRONTEND_ORIGINS for LAN/mobile-web testing).
_FRONTEND_ORIGIN: str = os.getenv(
    "HAHLOU_FRONTEND_ORIGIN", "http://localhost:3000"
)
_EXTRA_ORIGINS: list[str] = [
    o.strip().rstrip("/")
    for o in os.getenv("HAHLOU_FRONTEND_ORIGINS", "").split(",")
    if o.strip()
]

# Maximum upload size: 50 MB — hard ceiling before reading any bytes.
_MAX_UPLOAD_BYTES: int = int(os.getenv("HAHLOU_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))

# Maximum WebSocket message size: 1 MB  (~65 000 float32 samples, far more
# than any single 256 ms chunk needs).
_MAX_WS_MSG_BYTES: int = int(os.getenv("HAHLOU_MAX_WS_MSG_BYTES", str(1 * 1024 * 1024)))
_MAX_WS_TEXT_BYTES: int = int(os.getenv("HAHLOU_MAX_WS_TEXT_BYTES", str(16 * 1024)))

# Maximum concurrent inference jobs across all WebSocket connections.
# Prevents N simultaneous connections from saturating all CPU cores.
_MAX_CONCURRENT_INFERENCE: int = int(os.getenv("HAHLOU_MAX_CONCURRENT_INFERENCE", "4"))

# ── Rate limiting (MED-01 / R3) ──────────────────────────────────────────────
# Sliding-window rate limiter backed by api/core/rate_limit.py (in-memory or Redis).
# Default 30 req/min allows 3-second mobile chunk monitoring (20 req/min)
# without hitting HTTP 429 while still capping runaway loops.
_RATE_LIMIT_MAX_CALLS: int = int(os.getenv("HAHLOU_RATE_LIMIT_MAX", "30"))
_RATE_LIMIT_WINDOW_S: float = float(os.getenv("HAHLOU_RATE_LIMIT_WINDOW_S", "60.0"))


async def _enforce_rate_limit(request: Request, bucket_prefix: str) -> None:
    """Enforce sliding-window rate limits per extracted client IP."""
    client_ip = extract_client_ip(request)
    max_calls = int(os.getenv("HAHLOU_RATE_LIMIT_MAX", str(_RATE_LIMIT_MAX_CALLS)))
    window_s = float(os.getenv("HAHLOU_RATE_LIMIT_WINDOW_S", str(_RATE_LIMIT_WINDOW_S)))
    await get_rate_limiter().enforce(
        f"{bucket_prefix}:{client_ip}",
        max_calls=max_calls,
        window_s=window_s,
    )


async def _authenticate_analysis_request(
    api_key: Optional[str] = Security(_api_key_header),
    auth_ctx: Optional[AuthContext] = Depends(get_optional_user),
) -> Optional[AuthContext]:
    """
    Allow either v1 ``X-API-Key`` or v2 ``Authorization: Bearer <jwt>`` (or both).
    """
    if api_key is not None:
        await require_api_key(api_key)
        return auth_ctx
    if auth_ctx is not None:
        return auth_ctx
    await require_api_key(None)
    return None


async def _resolve_caller_trusted(
    caller_is_trusted: Optional[bool],
    caller_phone: Optional[str],
    auth_ctx: Optional[AuthContext],
    db: Optional[AsyncSession],
) -> Optional[bool]:
    if caller_is_trusted is not None:
        return caller_is_trusted
    if auth_ctx is not None and caller_phone and db is not None:
        normalized = try_normalize_phone_e164(caller_phone) or caller_phone.strip()
        if normalized:
            return await UserRepository(db).is_trusted_phone_for_user(
                auth_ctx.user_id, normalized
            )
    return None


# ── Executor (module-level, shared across all requests) ───────────────────────
# CPU-bound work (librosa + ONNX) must NOT run on the asyncio event loop.
# A dedicated executor with a bounded worker count is created once and reused.
_executor: ThreadPoolExecutor | None = None

# Semaphore to bound concurrent inference jobs (set in lifespan).
_inference_semaphore: asyncio.Semaphore | None = None


@asynccontextmanager
async def lifespan(application: FastAPI):
    """
    Startup / shutdown lifecycle for the FastAPI application.

    Startup: load ONNX model + create the thread-pool executor.
    Shutdown: cleanly drain and shut down the executor.
    """
    global _executor, _inference_semaphore

    # Create the thread-pool before yielding.
    # max_workers is intentionally small — librosa + ONNX are CPU-bound,
    # so more threads than CPU cores just adds context-switch overhead.
    _executor = ThreadPoolExecutor(
        max_workers=_MAX_CONCURRENT_INFERENCE,
        thread_name_prefix="hahlou-inference",
    )
    _inference_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_INFERENCE)

    # Load ONNX model and initialize SQLite schema in lifespan so the first
    # request has zero cold-start DDL or calibration disk-read overhead.
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(_executor, init_model)
    await _ensure_sqlite_schema()
    _load_calibrator_once()

    yield  # application is running

    # Graceful shutdown: wait for in-flight inference to complete.
    _executor.shutdown(wait=True)


# ── App setup ─────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Hahlou API",
    description="Real-time AI voice cloning detection for Indian languages.",
    version="1.0.0",
    lifespan=lifespan,
)

_allowed_origins = list(
    dict.fromkeys([
        _FRONTEND_ORIGIN.rstrip("/"),
        *_EXTRA_ORIGINS,
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8081",
        "http://127.0.0.1:8081",
    ])
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(users.router)
app.include_router(otp.router)
app.include_router(auth_v2.router)
app.include_router(me_v2.router)
app.include_router(telecom_v2.router)


@app.post("/v2/stream/ticket", response_model=WsTicketResponseV2, tags=["auth-v2"])
async def issue_stream_ticket_alias(
    ctx: AuthContext = Depends(get_current_user),
) -> WsTicketResponseV2:
    """Alias for POST /v2/auth/stream-ticket."""
    return await auth_v2.create_stream_ticket_v2(ctx=ctx)


_context_analyzer = CallContextAnalyzer()
_fusion_engine = DecisionFusionEngine()
_calibrator: Optional[PlattCalibrator] = None
_calibrator_loaded: bool = False


def _load_calibrator_once() -> Optional[PlattCalibrator]:
    """Load models/calibration.json once and cache the result (even if absent)."""
    global _calibrator, _calibrator_loaded
    if not _calibrator_loaded:
        _calibrator = PlattCalibrator.load(CALIBRATION_PATH)
        _calibrator_loaded = True
    return _calibrator


# ── Public root / favicon (prevents noisy browser 404s) ───────────────────────
@app.get("/", tags=["health"])
async def root():
    return {
        "service": "Hahlou API",
        "version": "1.0.0",
        "status": "healthy" if is_model_loaded() else "degraded",
        "health": "/api/health",
        "docs": "/docs",
    }


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _run_inference_sync(audio_bytes: bytes, ext: str) -> dict:
    """
    Pure synchronous function: decode → adaptive robust score → classify.

    Uses RMS-VAD sliding-window log-odds pooling + SNR-gated denoising
    (eliminating the silent-intro first-3s bypass) and applies the disjoint
    Platt calibrator when ``models/calibration.json`` is present.
    """
    session = get_session()
    if session is None:
        # Preserve backward-compatible fallback semantics when ONNX is unavailable.
        _, mel_tensor, duration_s = preprocess_audio(audio_bytes, ext)
        prob_ai = run_inference(None, mel_tensor)
        verdict_str, risk_band, risk_css = classify(prob_ai)
        is_ai = "AI-Generated" in verdict_str
        return {
            "verdict_str": verdict_str,
            "risk_band": risk_band,
            "risk_css": risk_css,
            "prob_ai": prob_ai,
            "confidence": prob_ai if is_ai else (1.0 - prob_ai),
            "duration_s": duration_s,
            "is_ai": is_ai,
            "scoring_mode": "fallback_random",
            "calibrated": False,
            "n_windows": 1,
            "regime": "wideband_clean",
        }

    # Use cached calibration state (loaded once in lifespan — no per-request disk I/O).
    cal = _load_calibrator_once()
    y = _decode_audio_bytes(audio_bytes, ext)
    duration_s = len(y) / 16_000.0
    scoring_mode = cal.scoring_mode if cal is not None else "robust_median_logit"
    robust = score_audio_robust(session, y, mode=scoring_mode, calibrator=cal)
    prob_ai = robust.prob_ai
    verdict_str, risk_band, risk_css = classify(prob_ai)

    is_ai = "AI-Generated" in verdict_str
    confidence = prob_ai if is_ai else (1.0 - prob_ai)

    return {
        "verdict_str": verdict_str,
        "risk_band": risk_band,
        "risk_css": risk_css,
        "prob_ai": prob_ai,
        "confidence": confidence,
        "duration_s": duration_s,
        "is_ai": is_ai,
        "scoring_mode": robust.scoring_mode,
        "calibrated": robust.calibrated,
        "n_windows": robust.n_windows,
        "regime": robust.regime,
    }


def _process_window_sync(pipeline: StreamPipeline, chunk: np.ndarray) -> list:
    """
    Pure synchronous function: feed chunk → get window results.

    Submitted to the thread-pool executor from the WebSocket handler.
    Returns a list of WindowResult dataclass instances.
    """
    return pipeline.write(chunk)


# ── /analyze — audio detection ────────────────────────────────────────────────
@app.post("/analyze", tags=["detection"])
async def analyze(
    request: Request,
    file: UploadFile = File(...),
    transcript: Optional[str] = Form(None),
    persist: bool = Form(True),
    caller_phone: Optional[str] = Form(None),
    caller_is_trusted: Optional[bool] = Form(None),
    session_id: Optional[UUID] = Form(None),
    language: Optional[str] = Query(default="English"),
    db: AsyncSession = Depends(get_db),
    auth_ctx: Optional[AuthContext] = Depends(_authenticate_analysis_request),
):
    """
    Upload an audio file (WAV/FLAC/OGG/Opus/MP3) for AI voice detection.
    M4A/AAC/WebM require ffmpeg decoding and are not decoded natively yet.
    Optionally accepts a 'transcript' parameter for call context analysis.
    Returns verdict, risk band, probability, confidence, context analysis, and fused assessment.

    Requires X-API-Key header or Bearer JWT.
    """
    # ── 0. Rate limiting (MED-01 / R3) ─────────────────────────────────────
    await _enforce_rate_limit(request, "analyze")

    if auth_ctx is not None and session_id is not None and db is not None:
        existing_sess = await TelephonySessionRepository(db).get_session_by_id(session_id)
        if (
            existing_sess is not None
            and existing_sess.user_id is not None
            and existing_sess.user_id != auth_ctx.user_id
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Telephony session not found.",
            )

    content_type = (file.content_type or "").split(";")[0].strip().lower()
    ext = file.filename.rsplit(".", 1)[-1].lower() if (file.filename and "." in file.filename) else "wav"
    decodable_exts = {"wav", "mp3", "ogg", "flac", "opus"}
    unsupported_codec_exts = set(FFMPEG_CONTAINER_EXTS)

    # Flexible audio content-type check: reject explicitly non-audio MIME types
    # even when disguised with a .wav extension.
    is_audio_mime = (
        content_type.startswith("audio/")
        or content_type in {"application/octet-stream", "video/webm", ""}
    )
    if not is_audio_mime:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported audio type '{content_type}'.",
        )

    if ext in unsupported_codec_exts:
        if not has_ffmpeg_decoder():
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=(
                    f"'.{ext}' requires ffmpeg/AAC decoding and is not supported yet. "
                    "Please upload WAV, FLAC, OGG, Opus, or MP3."
                ),
            )
    elif ext not in decodable_exts:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file extension '.{ext}'.",
        )

    # ── 2. Read with a hard size cap — prevent RAM exhaustion ─────────────
    audio_bytes = await file.read(_MAX_UPLOAD_BYTES + 1)
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Uploaded audio file is empty.",
        )
    if len(audio_bytes) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File too large. Maximum allowed size is {_MAX_UPLOAD_BYTES // (1024*1024)} MB.",
        )

    # ── 3. Dispatch CPU work to the thread-pool — NEVER block event loop ──
    loop = asyncio.get_running_loop()
    async with _inference_semaphore:  # bound concurrent inference jobs
        try:
            result = await loop.run_in_executor(
                _executor,
                functools.partial(_run_inference_sync, audio_bytes, ext),
            )
        except ValueError as exc:
            # Too-short clip or non-finite samples — user error.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            )
        except RuntimeError:
            # Corrupt or unrecognized audio container — return 422, not 500.
            logging.getLogger(__name__).warning("Audio decode failed for extension '.%s'", ext)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Could not decode the audio file. Please upload a valid WAV, FLAC, OGG, Opus, or MP3 file.",
            )
        except Exception:
            logging.getLogger(__name__).exception("Inference failed")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Audio processing failed. Please try again.",
            )

    # ── 4. Call Context & Threat Intelligence Layer ────────────────────────
    ctx_res = _context_analyzer.analyze_text(transcript) if transcript else None
    resolved_trusted = await _resolve_caller_trusted(
        caller_is_trusted, caller_phone, auth_ctx, db
    )
    fused = _fusion_engine.fuse(
        prob_ai=float(result["prob_ai"]),
        context=ctx_res,
        caller_is_trusted=resolved_trusted,
    )

    # ── 5. Map verdict to DB enum ──────────────────────────────────────────
    if result["is_ai"]:
        db_verdict = Verdict.synthetic_clone
    elif "UNCERTAIN" in result["verdict_str"]:
        db_verdict = Verdict.suspicious
    else:
        db_verdict = Verdict.genuine

    # ── 6. Persist to DB (async — stays on the event loop) ────────────────
    if persist and db is not None:
        try:
            repo = ScanRepository(db)
            await repo.create_scan(
                impersonation_risk_score=float(result["prob_ai"] * 100),
                verdict=db_verdict,
                language=language or "English",
                spectral_features={
                    "confidence": float(result["confidence"]),
                    "duration": float(result["duration_s"]),
                },
                session_id=session_id,
                user_id=auth_ctx.user_id if auth_ctx is not None else None,
            )
            _stats_cache["data"] = None
            _stats_cache["time"] = 0.0  # Invalidate cached stats after a new scan
        except Exception as db_exc:
            try:
                await db.rollback()
            except Exception:
                pass
            logging.getLogger(__name__).warning("Scan history DB persistence skipped (DB offline): %s", db_exc)

    return {
        "verdict": result["verdict_str"],
        "risk_band": result["risk_band"],
        "risk_css": result["risk_css"],
        "prob_ai": round(float(result["prob_ai"]), 4),
        "confidence": round(float(result["confidence"]), 4),
        "confidence_pct": round(float(result["confidence"] * 100), 1),
        "duration_s": round(float(result["duration_s"]), 2),
        "is_ai": result["is_ai"],
        "model_loaded": is_model_loaded(),
        "scoring_mode": result.get("scoring_mode", "robust_median_logit"),
        "calibrated": bool(result.get("calibrated", False)),
        "n_windows": int(result.get("n_windows", 1)),
        "regime": str(result.get("regime", "wideband_clean")),
        # Context Layer
        "context_analysis": {
            "context_risk_score": ctx_res.context_risk_score if ctx_res else 0.0,
            "threat_level": ctx_res.threat_level if ctx_res else "SAFE",
            "detected_categories": ctx_res.detected_categories if ctx_res else [],
            "primary_threat": ctx_res.primary_threat if ctx_res else "None",
            "recommended_advice": ctx_res.recommended_advice if ctx_res else [],
            "urgency_index": ctx_res.urgency_index if ctx_res else 0.0,
            "coercion_score": ctx_res.coercion_score if ctx_res else 0.0,
            "requires_immediate_alert": ctx_res.requires_immediate_alert if ctx_res else False,
        } if ctx_res else None,
        # Multi-layer Decision Fusion
        "fused_assessment": {
            "overall_risk_score": fused.overall_risk_score,
            "overall_risk_pct": round(fused.overall_risk_score * 100, 1),
            "verdict": fused.verdict.value,
            "risk_level": fused.risk_level,
            "alert_title": fused.alert_title,
            "alert_message": fused.alert_message,
            "recommended_action": fused.recommended_action.value,
            "intervention_tier": fused.intervention_tier.value,
            "evidence_chips": fused.evidence_chips,
            "threat_reasons": fused.threat_reasons,
            "user_guidance": fused.user_guidance,
            "should_alert_user": fused.should_alert_user,
            "is_cloned_voice": fused.is_cloned_voice,
            "is_social_engineering": fused.is_social_engineering,
        },
    }


# ── /api/context/analyze — Dedicated Call Context Threat Analysis ─────────────
class ContextAnalyzeRequest(BaseModel):
    transcript: str
    speaker: Optional[str] = "caller"
    prob_ai: Optional[float] = 0.0
    caller_phone: Optional[str] = None
    caller_is_trusted: Optional[bool] = None


@app.post("/api/context/analyze", tags=["context"])
async def analyze_context_endpoint(
    req: ContextAnalyzeRequest,
    request: Request,
    db: Optional[AsyncSession] = Depends(get_db),
    auth_ctx: Optional[AuthContext] = Depends(_authenticate_analysis_request),
):
    """
    Analyze call transcript turns for social engineering, OTP extortion, and pressure tactics.
    Combines context threats with acoustic scores to produce fused user alerts.
    """
    await _enforce_rate_limit(request, "context_analyze")
    ctx_res = _context_analyzer.analyze_text(req.transcript)
    resolved_trusted = await _resolve_caller_trusted(
        req.caller_is_trusted, req.caller_phone, auth_ctx, db
    )
    fused = _fusion_engine.fuse(
        prob_ai=req.prob_ai or 0.0,
        context=ctx_res,
        caller_is_trusted=resolved_trusted,
    )

    return {
        "context_risk_score": ctx_res.context_risk_score,
        "threat_level": ctx_res.threat_level,
        "detected_categories": ctx_res.detected_categories,
        "primary_threat": ctx_res.primary_threat,
        "recommended_advice": ctx_res.recommended_advice,
        "urgency_index": ctx_res.urgency_index,
        "coercion_score": ctx_res.coercion_score,
        "requires_immediate_alert": ctx_res.requires_immediate_alert,
        "fused_assessment": {
            "overall_risk_score": fused.overall_risk_score,
            "overall_risk_pct": round(fused.overall_risk_score * 100, 1),
            "verdict": fused.verdict.value,
            "risk_level": fused.risk_level,
            "alert_title": fused.alert_title,
            "alert_message": fused.alert_message,
            "recommended_action": fused.recommended_action.value,
            "intervention_tier": fused.intervention_tier.value,
            "evidence_chips": fused.evidence_chips,
            "threat_reasons": fused.threat_reasons,
            "user_guidance": fused.user_guidance,
            "should_alert_user": fused.should_alert_user,
            "is_cloned_voice": fused.is_cloned_voice,
            "is_social_engineering": fused.is_social_engineering,
        },
    }


# ── /api/scans/history — cursor-paginated history ─────────────────────────────
@app.get("/api/scans/history", tags=["history"])
async def get_scans_history(
    request: Request,
    limit: int = Query(default=20, ge=1, le=200),
    cursor: Optional[str] = None,
    verdict: Optional[Verdict] = None,
    language: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
    await _enforce_rate_limit(request, "scans_history")
    if db is None:
        return {"items": [], "next_cursor": None}

    repo = ScanRepository(db)
    scans, next_cursor = await repo.get_history(
        limit=limit, cursor=cursor, verdict=verdict, language=language
    )
    return {
        "items": [
            {
                "id": str(scan.id),
                "language": scan.language,
                "impersonation_risk_score": scan.impersonation_risk_score,
                "verdict": scan.verdict.value if hasattr(scan.verdict, "value") else scan.verdict,
                "scanned_at": scan.scanned_at.isoformat() if scan.scanned_at else None,
            }
            for scan in scans
        ],
        "next_cursor": str(next_cursor) if next_cursor else None,
    }


# ── /api/history — offset-paginated compat alias (mobile) ────────────────────
@app.get("/api/history", tags=["history"])
async def get_history_compat(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
    await _enforce_rate_limit(request, "history")
    if db is None:
        return {"total": 0, "entries": []}

    query = (
        select(AudioScan, func.count().over().label("total_count"))
        .order_by(AudioScan.scanned_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(query)
    rows = result.all()

    total = rows[0].total_count if rows else 0
    scans = [row.AudioScan for row in rows]

    return {
        "total": total,
        "entries": [
            {
                "id": str(scan.id),
                "timestamp": scan.scanned_at.isoformat() if scan.scanned_at else None,
                "filename": f"scan_{str(scan.id)[:8]}",
                "verdict": scan.verdict.value if hasattr(scan.verdict, "value") else scan.verdict,
                "confidence_pct": scan.impersonation_risk_score,
                "risk_band": classify(scan.impersonation_risk_score / 100)[1],
                "probability": round(scan.impersonation_risk_score / 100, 4),
            }
            for scan in scans
        ],
    }


@app.delete("/api/history", tags=["history"])
async def clear_history_endpoint(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
    """Delete all stored scan records (requires X-API-Key)."""
    if db is None:
        return {"message": "History cleared (DB offline)."}
    await db.execute(delete(AudioScan))
    _stats_cache["data"] = None
    _stats_cache["time"] = 0.0
    return {"message": "History cleared."}


# ── /api/stats — aggregate statistics ────────────────────────────────────────
_stats_cache = {"data": None, "time": 0.0}


@app.get("/api/stats", tags=["history"])
async def get_stats(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
    if db is None:
        return {
            "stats": {
                "total": 0,
                "ai_detected": 0,
                "human_detected": 0,
                "uncertain": 0,
                "ai_detection_rate": 0.0,
                "avg_confidence": 0.0,
            }
        }

    now = _time.time()
    if _stats_cache["data"] and (now - _stats_cache["time"] < 60.0):
        return _stats_cache["data"]

    result = await db.execute(
        select(
            func.count().label("total"),
            func.sum(
                case((AudioScan.verdict == Verdict.synthetic_clone, 1), else_=0)
            ).label("ai_detected"),
            func.sum(
                case((AudioScan.verdict == Verdict.genuine, 1), else_=0)
            ).label("human_detected"),
            func.sum(
                case((AudioScan.verdict == Verdict.suspicious, 1), else_=0)
            ).label("uncertain"),
            func.avg(AudioScan.impersonation_risk_score).label("avg_confidence"),
        ).select_from(AudioScan)
    )
    row = result.one()
    total = row.total or 0
    ai_detected = row.ai_detected or 0
    _stats_cache["data"] = {
        "stats": {
            "total": total,
            "ai_detected": ai_detected,
            "human_detected": row.human_detected or 0,
            "uncertain": row.uncertain or 0,
            "ai_detection_rate": round((ai_detected / total * 100) if total else 0.0, 1),
            "avg_confidence": round(float(row.avg_confidence or 0), 1),
        }
    }
    _stats_cache["time"] = now
    return _stats_cache["data"]


# ── /stream — WebSocket live monitoring ──────────────────────────────────────
@app.websocket("/stream")
async def stream(
    websocket: WebSocket,
    ticket: Optional[str] = Query(default=None),
):
    """
    WebSocket endpoint for real-time live monitoring.

    Authentication: supports single-use ``?ticket=<ws_ticket>``, first-message
    ``Bearer <jwt>``, or first-message ``X-API-Key`` (raw key or prefixed).

    Audio: client sends raw PCM float32 chunks at 16 kHz (mono).
    Server responds with JSON per analysis window.

    CPU-heavy work (librosa + ONNX) is dispatched to the thread-pool
    executor so the event loop is never blocked between WebSocket frames.
    See HIGH-08 in the audit report.
    """
    # ── 1. Accept connection so we can exchange auth / close codes cleanly ─
    await websocket.accept()

    # ── 2. Authenticate via ticket, Bearer JWT, or API key ────────────────
    owner_key: str
    if ticket is not None and ticket.strip():
        ws_data = consume_ws_ticket(ticket.strip())
        if ws_data is None:
            await websocket.close(code=4003, reason="Invalid or expired WebSocket ticket.")
            return
        owner_key = (
            f"user:{ws_data.user_id}"
            if ws_data.user_id is not None
            else f"ticket:{ws_data.auth_method}"
        )
    else:
        try:
            auth_msg = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
        except asyncio.TimeoutError:
            await websocket.close(code=4008, reason="Authentication timeout.")
            return
        except WebSocketDisconnect:
            return

        auth_clean = auth_msg.strip()
        if auth_clean.lower().startswith("bearer "):
            jwt_token = auth_clean[7:].strip()
            try:
                auth_ctx = decode_access_token(jwt_token)
            except (InvalidTokenError, HTTPException):
                await websocket.close(code=4003, reason="Invalid or expired Bearer token.")
                return
            owner_key = f"user:{auth_ctx.user_id}"
        else:
            api_candidate = (
                auth_clean[10:].strip()
                if auth_clean.lower().startswith("x-api-key:")
                else auth_msg
            )
            if not await verify_api_key_value(api_candidate):
                await websocket.close(code=4003, reason="Invalid or missing API key.")
                return
            client_host = (
                websocket.client.host
                if websocket.client and websocket.client.host
                else "unknown"
            )
            owner_key = f"apikey:{client_host}"

    # ── 3. Enforce per-owner concurrent WebSocket stream cap ──────────────
    max_streams = int(os.getenv("HAHLOU_MAX_STREAMS_PER_USER", "4"))
    stream_tracker = get_stream_tracker()
    if not await stream_tracker.acquire(owner_key, max_streams):
        await websocket.close(
            code=4029,
            reason="Too many concurrent WebSocket streams.",
        )
        return

    # ── 4. Set up inference and context pipeline for this connection ──────
    session = get_session()
    sp = StreamPipeline(session=session)
    engine = RiskEngine()
    engine.reset()
    tracker = CallContextTracker()
    fusion = DecisionFusionEngine()
    latest_prob_ai: float = 0.0
    latest_context: Optional[ContextAnalysisResult] = None
    caller_is_trusted: Optional[bool] = None

    loop = asyncio.get_running_loop()

    try:
        while True:
            # Receive either binary audio PCM or text transcript/config message
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if "bytes" in msg and msg["bytes"]:
                data = msg["bytes"]

                # Reject oversized messages to prevent unbounded memory allocation.
                if len(data) > _MAX_WS_MSG_BYTES:
                    await websocket.close(
                        code=4009,
                        reason=f"Message too large. Max {_MAX_WS_MSG_BYTES} bytes.",
                    )
                    return

                # Validate the payload is a valid float32 PCM buffer.
                if len(data) % 4 != 0:
                    await websocket.close(code=4010, reason="Malformed PCM data.")
                    return

                # Copy out of recv buffer and reject non-finite PCM samples.
                chunk = np.frombuffer(data, dtype=np.float32).copy()
                if not np.all(np.isfinite(chunk)):
                    await websocket.close(code=4010, reason="Malformed PCM data.")
                    return

                # Dispatch CPU-bound work to the thread-pool executor
                async with _inference_semaphore:
                    results = await loop.run_in_executor(
                        _executor,
                        functools.partial(_process_window_sync, sp, chunk),
                    )

                cal = _load_calibrator_once()
                for r in results:
                    raw_prob = float(r.prob_ai)
                    is_calibrated = session is not None and cal is not None and not r.is_silence
                    if is_calibrated:
                        latest_prob_ai = cal.apply(raw_prob, regime=r.regime)
                        verdict, risk_band, risk_css = classify(latest_prob_ai)
                    else:
                        latest_prob_ai = raw_prob
                        verdict, risk_band, risk_css = r.verdict, r.risk_band, r.risk_css
                    state = engine.ingest(latest_prob_ai)
                    fused = fusion.fuse(
                        prob_ai=latest_prob_ai,
                        context=latest_context,
                        caller_is_trusted=caller_is_trusted,
                    )

                    await websocket.send_json({
                        "type": "audio_window",
                        "window_index": r.window_index,
                        "prob_ai": latest_prob_ai,
                        "verdict": verdict,
                        "risk_band": risk_band,
                        "risk_css": risk_css,
                        "calibrated": is_calibrated,
                        "regime": r.regime,
                        "status_level": state.level.name,
                        "status_confidence": float(state.confidence),
                        # Fused Decision & Threat Alert
                        "fused_verdict": fused.verdict.value,
                        "overall_risk_score": fused.overall_risk_score,
                        "overall_risk_pct": round(fused.overall_risk_score * 100, 1),
                        "risk_level": fused.risk_level,
                        "alert_title": fused.alert_title,
                        "alert_message": fused.alert_message,
                        "recommended_action": fused.recommended_action.value,
                        "intervention_tier": fused.intervention_tier.value,
                        "evidence_chips": fused.evidence_chips,
                        "threat_categories": fused.threat_categories,
                        "threat_reasons": fused.threat_reasons,
                        "user_guidance": fused.user_guidance,
                        "should_alert_user": fused.should_alert_user,
                    })

            elif "text" in msg and msg["text"]:
                raw_text = msg["text"]
                if len(raw_text.encode("utf-8")) > _MAX_WS_TEXT_BYTES:
                    await websocket.close(
                        code=4009,
                        reason=f"Text message too large. Max {_MAX_WS_TEXT_BYTES} bytes.",
                    )
                    return
                speaker = "caller"
                turn_text = raw_text
                try:
                    payload = json.loads(raw_text)
                    if isinstance(payload, dict):
                        if payload.get("type") == "config":
                            if "caller_is_trusted" in payload:
                                val = payload["caller_is_trusted"]
                                caller_is_trusted = (
                                    bool(val) if val is not None else None
                                )
                            if "codec_profile" in payload:
                                cp = payload["codec_profile"]
                                sp.codec_profile = (
                                    str(cp).strip() if cp is not None else None
                                )
                            continue
                        turn_text = payload.get("text", payload.get("transcript", raw_text))
                        speaker = payload.get("speaker", "caller")
                except Exception:
                    pass

                if isinstance(turn_text, str) and turn_text.strip():
                    latest_context = tracker.add_turn(speaker=speaker, text=turn_text)
                    fused = fusion.fuse(
                        prob_ai=latest_prob_ai,
                        context=latest_context,
                        caller_is_trusted=caller_is_trusted,
                    )

                    await websocket.send_json({
                        "type": "context_turn",
                        "speaker": speaker,
                        "transcript": turn_text,
                        "context_risk_score": latest_context.context_risk_score,
                        "threat_level": latest_context.threat_level,
                        "detected_categories": latest_context.detected_categories,
                        "primary_threat": latest_context.primary_threat,
                        "recommended_advice": latest_context.recommended_advice,
                        "urgency_index": latest_context.urgency_index,
                        "coercion_score": latest_context.coercion_score,
                        "requires_immediate_alert": latest_context.requires_immediate_alert,
                        # Fused Decision
                        "fused_verdict": fused.verdict.value,
                        "overall_risk_score": fused.overall_risk_score,
                        "overall_risk_pct": round(fused.overall_risk_score * 100, 1),
                        "risk_level": fused.risk_level,
                        "alert_title": fused.alert_title,
                        "alert_message": fused.alert_message,
                        "recommended_action": fused.recommended_action.value,
                        "intervention_tier": fused.intervention_tier.value,
                        "evidence_chips": fused.evidence_chips,
                        "threat_reasons": fused.threat_reasons,
                        "user_guidance": fused.user_guidance,
                        "should_alert_user": fused.should_alert_user,
                    })

    except WebSocketDisconnect:
        # Client is already gone — skip flush() so we don't waste CPU cycles
        # computing predictions that can never be sent.
        pass

    except Exception:
        # Unexpected processing error — close cleanly, don't expose internals.
        logging.getLogger(__name__).exception("WebSocket stream error")
        try:
            await websocket.close(code=1011, reason="Internal server error.")
        except Exception:
            pass
    finally:
        await stream_tracker.release(owner_key)
