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
import collections
import functools
import json
import logging
import os
import time as _time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Optional

import numpy as np

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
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

from api.core.database import _ensure_sqlite_schema, get_db
from api.dependencies import get_session, init_model, is_model_loaded, get_model_error, get_uptime
from api.models.models import AudioScan, Verdict
from api.repositories.scan_repository import ScanRepository
from api.routes import otp, users
from api.security import require_api_key, verify_api_key_value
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

# ── Rate limiting (MED-01) ───────────────────────────────────────────────────
# Simple in-process sliding-window rate limiter for /analyze.
# Default 30 req/min allows 3-second mobile chunk monitoring (20 req/min)
# without hitting HTTP 429 while still capping runaway loops.
# For production with multiple workers, use a shared store (Redis + lua script).
_RATE_LIMIT_MAX_CALLS: int = int(os.getenv("HAHLOU_RATE_LIMIT_MAX", "30"))
_RATE_LIMIT_WINDOW_S: float = float(os.getenv("HAHLOU_RATE_LIMIT_WINDOW_S", "60.0"))
_rate_limit_store: dict[str, collections.deque] = {}
_rate_limit_lock = asyncio.Lock()  # protects the store across concurrent requests


async def _check_rate_limit(client_ip: str) -> None:
    """
    Sliding-window rate limiter: raises HTTP 429 if ``client_ip`` has exceeded
    ``_RATE_LIMIT_MAX_CALLS`` requests in the last ``_RATE_LIMIT_WINDOW_S`` seconds.

    Thread-safety: protected by ``_rate_limit_lock`` (asyncio lock — no overhead
    on the thread pool since this runs entirely on the event loop).
    """
    now = _time.monotonic()
    async with _rate_limit_lock:
        # Periodically prune expired entries to prevent unbounded memory growth.
        stale_ips = [
            ip for ip, dq in _rate_limit_store.items()
            if not dq or (now - dq[-1] > _RATE_LIMIT_WINDOW_S)
        ]
        for ip in stale_ips:
            del _rate_limit_store[ip]

        if client_ip not in _rate_limit_store:
            _rate_limit_store[client_ip] = collections.deque()
        window = _rate_limit_store[client_ip]
        # Evict timestamps outside the sliding window.
        while window and now - window[0] > _RATE_LIMIT_WINDOW_S:
            window.popleft()
        if len(window) >= _RATE_LIMIT_MAX_CALLS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded. Maximum {_RATE_LIMIT_MAX_CALLS} requests "
                    f"per {int(_RATE_LIMIT_WINDOW_S)}s per client."
                ),
                headers={"Retry-After": str(int(_RATE_LIMIT_WINDOW_S))},
            )
        window.append(now)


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

app.include_router(users.router)
app.include_router(otp.router)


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
    language: Optional[str] = Query(default="English"),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
    """
    Upload an audio file (WAV/FLAC/OGG/Opus/MP3) for AI voice detection.
    M4A/AAC/WebM require ffmpeg decoding and are not decoded natively yet.
    Optionally accepts a 'transcript' parameter for call context analysis.
    Returns verdict, risk band, probability, confidence, context analysis, and fused assessment.

    Requires X-API-Key header.
    """
    # ── 0. Rate limiting (MED-01) ──────────────────────────────────────────
    # Use the direct socket peer IP so clients cannot spoof X-Forwarded-For
    # to bypass rate limits or bloat the rate-limit store.
    client_ip = request.client.host if request.client else "unknown"
    await _check_rate_limit(client_ip)

    content_type = (file.content_type or "").split(";")[0].strip().lower()
    ext = file.filename.rsplit(".", 1)[-1].lower() if (file.filename and "." in file.filename) else "wav"
    decodable_exts = {"wav", "mp3", "ogg", "flac", "opus"}
    unsupported_codec_exts = {"m4a", "aac", "webm", "weba"}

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
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                f"'.{ext}' requires ffmpeg/AAC decoding and is not supported yet. "
                "Please upload WAV, FLAC, OGG, Opus, or MP3."
            ),
        )

    if ext not in decodable_exts:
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
    fused = _fusion_engine.fuse(prob_ai=float(result["prob_ai"]), context=ctx_res)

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


@app.post("/api/context/analyze", tags=["context"])
async def analyze_context_endpoint(
    req: ContextAnalyzeRequest,
    _: None = Depends(require_api_key),
):
    """
    Analyze call transcript turns for social engineering, OTP extortion, and pressure tactics.
    Combines context threats with acoustic scores to produce fused user alerts.
    """
    ctx_res = _context_analyzer.analyze_text(req.transcript)
    fused = _fusion_engine.fuse(prob_ai=req.prob_ai or 0.0, context=ctx_res)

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
    limit: int = Query(default=20, ge=1, le=200),
    cursor: Optional[str] = None,
    verdict: Optional[Verdict] = None,
    language: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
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
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_api_key),
):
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


# ── /api/health — health check (PUBLIC — no auth required) ───────────────────
@app.get("/api/health", tags=["health"])
async def health_check():
    """
    Server health, model status, and uptime.

    Intentionally unauthenticated: load-balancers and uptime monitors need
    to reach this endpoint without credentials.

    NOTE: model_error is sanitized — no filesystem paths are returned.
    """
    raw_error = get_model_error()
    # Never expose internal paths or exception details to clients.
    safe_error: Optional[str] = None
    if raw_error:
        safe_error = "Model unavailable" if "not found" in raw_error.lower() else "Model load failed"

    return {
        "status": "healthy" if is_model_loaded() else "degraded",
        "model_loaded": is_model_loaded(),
        "model_error": safe_error,
        "version": "1.0.0",
        "uptime_s": round(get_uptime(), 1),
    }


# ── /stream — WebSocket live monitoring ──────────────────────────────────────
@app.websocket("/stream")
async def stream(websocket: WebSocket):
    """
    WebSocket endpoint for real-time live monitoring.

    Authentication: the client must send the raw API key string as the first
    text message immediately after the connection opens.  This avoids
    putting the key in the URL (which gets logged by proxies).

    Audio: client sends raw PCM float32 chunks at 16 kHz (mono).
    Server responds with JSON per analysis window.

    CPU-heavy work (librosa + ONNX) is dispatched to the thread-pool
    executor so the event loop is never blocked between WebSocket frames.
    See HIGH-08 in the audit report.
    """
    # ── 1. Accept connection so we can exchange the auth message ──────────
    await websocket.accept()

    # ── 2. Authenticate via first text message ────────────────────────────
    # We avoid query-param auth because URLs are routinely logged by
    # load-balancers, proxies, and browser history.
    try:
        auth_msg = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
    except asyncio.TimeoutError:
        await websocket.close(code=4008, reason="Authentication timeout.")
        return
    except WebSocketDisconnect:
        return

    if not await verify_api_key_value(auth_msg):
        await websocket.close(code=4003, reason="Invalid or missing API key.")
        return

    # ── 3. Set up inference and context pipeline for this connection ──────
    session = get_session()
    sp = StreamPipeline(session=session)
    engine = RiskEngine()
    engine.reset()
    tracker = CallContextTracker()
    fusion = DecisionFusionEngine()
    latest_prob_ai: float = 0.0
    latest_context: Optional[ContextAnalysisResult] = None

    loop = asyncio.get_running_loop()

    try:
        while True:
            # Receive either binary audio PCM or text transcript message
            msg = await websocket.receive()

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
                    fused = fusion.fuse(prob_ai=latest_prob_ai, context=latest_context)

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
                        turn_text = payload.get("text", payload.get("transcript", raw_text))
                        speaker = payload.get("speaker", "caller")
                except Exception:
                    pass

                if turn_text.strip():
                    latest_context = tracker.add_turn(speaker=speaker, text=turn_text)
                    fused = fusion.fuse(prob_ai=latest_prob_ai, context=latest_context)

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
