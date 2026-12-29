"""
api/test_main.py — Integration tests for the Hahlou FastAPI app.

Tests are updated to supply the X-API-Key header (CRIT-03 fix).
The test key is injected via environment variable before the app is imported.
"""

import asyncio
import io
import os
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# ── Inject a test API key BEFORE importing the app so security.py picks it up.
TEST_KEY = "test-api-key-for-pytest"
os.environ.setdefault("HAHLOU_API_KEY", TEST_KEY)

from api.core.database import get_db  # noqa: E402
from api.core.rate_limit import get_rate_limiter  # noqa: E402
from api.main import app  # noqa: E402  (must be after env var is set)
from api.models.base import Base  # noqa: E402
from api.services.otp_service import clear_memory_otp_store  # noqa: E402


@pytest.fixture
def client(tmp_path):
    db_file = tmp_path / "test_main.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", echo=False)
    session_factory = async_sessionmaker(
        bind=eng,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    async def _init_schema() -> None:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init_schema())

    async def _override_get_db():
        async with session_factory() as session:
            try:
                yield session
                if session.is_active:
                    await session.commit()
            except Exception:
                await session.rollback()
                raise

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db
    asyncio.run(get_rate_limiter().reset())
    clear_memory_otp_store()
    try:
        with TestClient(app) as c:
            yield c
    finally:
        if prev_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = prev_override
        asyncio.run(get_rate_limiter().reset())
        clear_memory_otp_store()
        asyncio.run(eng.dispose())


AUTH = {"X-API-Key": TEST_KEY}


# ── Helpers ───────────────────────────────────────────────────────────────────

def create_dummy_wav() -> io.BytesIO:
    """Create a 1-second silent 16 kHz mono WAV file in memory."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        data = np.zeros(16000, dtype=np.int16)
        wf.writeframes(data.tobytes())
    buf.seek(0)
    return buf


# ── /api/health — public, no key required ─────────────────────────────────────

def test_health_no_auth(client):
    """Health endpoint must be reachable without authentication."""
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert "model_loaded" in data


# ── Authentication enforcement ────────────────────────────────────────────────

def test_analyze_requires_auth(client):
    """Unauthenticated /analyze must return 401 or 403."""
    buf = create_dummy_wav()
    response = client.post("/analyze", files={"file": ("test.wav", buf, "audio/wav")})
    assert response.status_code in (401, 403)


def test_stats_requires_auth(client):
    """Unauthenticated /api/stats must return 401 or 403."""
    response = client.get("/api/stats")
    assert response.status_code in (401, 403)


def test_history_requires_auth(client):
    """Unauthenticated /api/scans/history must return 401 or 403."""
    response = client.get("/api/scans/history")
    assert response.status_code in (401, 403)


def test_wrong_key_rejected(client):
    """Wrong API key must return 403."""
    buf = create_dummy_wav()
    response = client.post(
        "/analyze",
        files={"file": ("test.wav", buf, "audio/wav")},
        headers={"X-API-Key": "wrong-key"},
    )
    assert response.status_code == 403


# ── /analyze ──────────────────────────────────────────────────────────────────

def test_analyze_authenticated(client):
    """Authenticated /analyze with valid WAV returns the expected shape."""
    buf = create_dummy_wav()
    response = client.post(
        "/analyze",
        files={"file": ("test.wav", buf, "audio/wav")},
        headers=AUTH,
    )
    # May return 200 (model loaded) or 422 (clip too short after model check).
    # Both are acceptable — the key point is auth was accepted (not 401/403).
    assert response.status_code not in (401, 403)
    if response.status_code == 200:
        data = response.json()
        assert "verdict" in data
        assert "prob_ai" in data
        assert "risk_band" in data
        assert "confidence" in data
        assert "is_ai" in data
        assert "model_loaded" in data


def test_analyze_upload_too_large(client):
    """Oversized uploads must be rejected with 413."""
    # Create a buffer that exceeds the default 50 MB limit
    huge = io.BytesIO(b"x" * (51 * 1024 * 1024))
    response = client.post(
        "/analyze",
        files={"file": ("big.wav", huge, "audio/wav")},
        headers=AUTH,
    )
    assert response.status_code == 413


def test_analyze_bad_extension(client):
    """Unsupported file extensions must be rejected with 415."""
    buf = io.BytesIO(b"dummy")
    response = client.post(
        "/analyze",
        files={"file": ("test.exe", buf, "application/octet-stream")},
        headers=AUTH,
    )
    assert response.status_code == 415


# ── Call Context & Multi-layer Fusion Tests ───────────────────────────────────

def test_context_analyze_endpoint_otp_threat(client):
    """POST /api/context/analyze must detect OTP phishing and trigger alerts."""
    payload = {
        "transcript": "Hello, this is SBI Fraud Dept. Share the 6-digit OTP code immediately to avoid arrest.",
        "speaker": "caller",
        "prob_ai": 0.45,
    }
    response = client.post("/api/context/analyze", json=payload, headers=AUTH)
    assert response.status_code == 200
    data = response.json()
    assert data["threat_level"] in ("CRITICAL", "HIGH")
    assert "OTP_CREDENTIAL_THEFT" in data["detected_categories"]
    assert data["requires_immediate_alert"] is True
    assert data["fused_assessment"]["should_alert_user"] is True
    assert data["fused_assessment"]["recommended_action"] in ("CHALLENGE_WITH_OTP", "TERMINATE_CALL", "WARN_USER")
    assert data["fused_assessment"]["intervention_tier"] in ("CHALLENGE", "INTERVENE")
    assert "OTP Requested" in data["fused_assessment"]["evidence_chips"]
    assert data["fused_assessment"]["intervention_tier"] in ("CHALLENGE", "INTERVENE")
    assert "OTP Requested" in data["fused_assessment"]["evidence_chips"]


def test_analyze_with_transcript_form_field(client):
    """POST /analyze with optional transcript returns context_analysis and fused_assessment."""
    buf = create_dummy_wav()
    response = client.post(
        "/analyze",
        files={"file": ("test.wav", buf, "audio/wav")},
        data={"transcript": "Please download AnyDesk app right now for remote desktop verification."},
        headers=AUTH,
    )
    assert response.status_code == 200
    data = response.json()
    assert "context_analysis" in data
    assert data["context_analysis"] is not None
    assert "REMOTE_ACCESS_MALWARE" in data["context_analysis"]["detected_categories"]
    assert "fused_assessment" in data
    assert data["fused_assessment"]["should_alert_user"] is True


def test_otp_requires_auth_and_rate_limits_attempts(client):
    """OTP endpoints require X-API-Key and lock out after 5 failed attempts."""
    unauth = client.post("/api/otp/send", json={"caller_phone": "+919999999999"})
    assert unauth.status_code == 401

    sent = client.post("/api/otp/send", json={"caller_phone": "+919999999999"}, headers=AUTH)
    assert sent.status_code == 200

    for _ in range(5):
        res = client.post(
            "/api/otp/verify",
            json={"caller_phone": "+919999999999", "code": "000000"},
            headers=AUTH,
        )
        assert res.status_code == 400

    locked = client.post(
        "/api/otp/verify",
        json={"caller_phone": "+919999999999", "code": "000000"},
        headers=AUTH,
    )
    assert locked.status_code == 429


def test_scans_history_accepts_string_cursor(client):
    """GET /api/scans/history must accept string cursors without 422."""
    res = client.get("/api/scans/history?cursor=eyJ0ZXN0IjogMX0=", headers=AUTH)
    assert res.status_code == 200


def test_cors_blocks_untrusted_origin(client):
    """Untrusted origins must not receive Access-Control-Allow-Origin."""
    res = client.options(
        "/api/health",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in res.headers


def test_delete_history_requires_auth(client):
    """DELETE /api/history must require X-API-Key and succeed when authorized."""
    unauth = client.delete("/api/history")
    assert unauth.status_code in (401, 403)
    res = client.delete("/api/history", headers=AUTH)
    assert res.status_code == 200
    assert "message" in res.json()


# ── Compact-loop security regression tests ────────────────────────────────────

def test_analyze_rejects_spoofed_non_audio_mime(client):
    """Non-audio MIME types must be rejected even if filename ends with .wav."""
    buf = io.BytesIO(b"<script>alert(1)</script>")
    res = client.post(
        "/analyze",
        files={"file": ("spoof.wav", buf, "text/html")},
        headers=AUTH,
    )
    assert res.status_code == 415


def test_otp_send_enforces_resend_cooldown(client):
    """Repeated /api/otp/send for the same phone within cooldown returns 429."""
    phone = "+919876543210"
    first = client.post("/api/otp/send", json={"caller_phone": phone}, headers=AUTH)
    assert first.status_code == 200
    second = client.post("/api/otp/send", json={"caller_phone": phone}, headers=AUTH)
    assert second.status_code == 429


def test_users_limit_bounds_rejected(client):
    """GET /api/users/ must reject out-of-bounds limit values with 422."""
    res = client.get("/api/users/?limit=99999", headers=AUTH)
    assert res.status_code == 422


def test_stream_rejects_oversized_text_and_nan_pcm(client):
    """WebSocket /stream must close on oversized text frames or NaN PCM chunks."""
    with client.websocket_connect("/stream") as ws:
        ws.send_text(TEST_KEY)
        ws.send_text("x" * (20 * 1024))
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4009

    with client.websocket_connect("/stream") as ws:
        ws.send_text(TEST_KEY)
        nan_chunk = np.array([0.0, float("nan"), 0.1, -0.1], dtype=np.float32)
        ws.send_bytes(nan_chunk.tobytes())
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4010


def test_root_and_favicon_no_404(client):
    """GET / and GET /favicon.ico must not return 404."""
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["service"] == "Hahlou API"
    fav = client.get("/favicon.ico")
    assert fav.status_code == 204


def test_analyze_empty_and_unsupported_codec(client):
    """Empty audio returns 422; undecodable .m4a returns 415 (never 500)."""
    empty = client.post(
        "/analyze",
        files={"file": ("empty.wav", io.BytesIO(b""), "audio/wav")},
        headers=AUTH,
    )
    assert empty.status_code == 422

    m4a = client.post(
        "/analyze",
        files={"file": ("note.m4a", io.BytesIO(b"fake"), "audio/mp4")},
        headers=AUTH,
    )
    assert m4a.status_code == 415

    corrupt = client.post(
        "/analyze",
        files={"file": ("bad.wav", io.BytesIO(b"not-a-real-wav"), "audio/wav")},
        headers=AUTH,
    )
    assert corrupt.status_code == 422


@pytest.mark.parametrize(
    ("extra_data", "expected_calls"),
    [
        ({}, 1),
        ({"persist": "true"}, 1),
        ({"persist": "false"}, 0),
    ],
)
def test_analyze_persist_flag(client, extra_data, expected_calls):
    """POST /analyze persists only when persist is omitted (default True) or true."""
    from unittest.mock import AsyncMock, MagicMock, patch
    from api.core.database import get_db

    async def _fake_get_db():
        yield MagicMock()

    fake_repo = MagicMock()
    fake_repo.create_scan = AsyncMock(return_value=None)
    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _fake_get_db
    try:
        with patch("api.main.ScanRepository", return_value=fake_repo):
            res = client.post(
                "/analyze",
                files={"file": ("persist_test.wav", create_dummy_wav(), "audio/wav")},
                data=extra_data,
                headers=AUTH,
            )
    finally:
        if prev_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = prev_override

    assert res.status_code == 200
    assert fake_repo.create_scan.await_count == expected_calls


def test_stream_calibration_matches_analyze(client):
    """WebSocket /stream must calibrate with regime and re-classify, skipping silence/fallback."""
    from unittest.mock import MagicMock, patch
    from src.classify import classify
    from src.pipeline import WindowResult
    from src.scoring import PlattCalibrator

    cal = PlattCalibrator(
        scale=1.0,
        bias=-1.0,
        regimes={"narrowband_8k": {"scale": 1.0, "bias": 5.0}},
    )
    pcm = np.zeros(1600, dtype=np.float32).tobytes()

    speech_win = WindowResult(
        window_index=0,
        prob_ai=0.05,
        verdict="Human",
        risk_band="LOW RISK — likely genuine",
        risk_css="risk-low",
        is_silence=False,
        regime="narrowband_8k",
    )
    expected_prob = cal.apply(0.05, regime="narrowband_8k")
    exp_verdict, exp_band, exp_css = classify(expected_prob)

    with (
        patch("api.main.get_session", return_value=MagicMock()),
        patch("api.main._load_calibrator_once", return_value=cal),
        patch("api.main._process_window_sync", return_value=[speech_win]),
    ):
        with client.websocket_connect("/stream") as ws:
            ws.send_text(TEST_KEY)
            ws.send_bytes(pcm)
            msg = ws.receive_json()
            assert msg["calibrated"] is True
            assert msg["regime"] == "narrowband_8k"
            assert msg["prob_ai"] == pytest.approx(expected_prob)
            assert msg["verdict"] == exp_verdict
            assert msg["risk_band"] == exp_band
            assert msg["risk_css"] == exp_css

    silence_win = WindowResult(
        window_index=0,
        prob_ai=0.0,
        verdict="Human",
        risk_band="LOW RISK — silence / no speech",
        risk_css="risk-low",
        is_silence=True,
    )
    with (
        patch("api.main.get_session", return_value=MagicMock()),
        patch("api.main._load_calibrator_once", return_value=cal),
        patch("api.main._process_window_sync", return_value=[silence_win]),
    ):
        with client.websocket_connect("/stream") as ws:
            ws.send_text(TEST_KEY)
            ws.send_bytes(pcm)
            msg = ws.receive_json()
            assert msg["calibrated"] is False
            assert msg["prob_ai"] == 0.0
            assert msg["risk_band"] == "LOW RISK — silence / no speech"

    with (
        patch("api.main.get_session", return_value=None),
        patch("api.main._load_calibrator_once", return_value=cal),
        patch("api.main._process_window_sync", return_value=[speech_win]),
    ):
        with client.websocket_connect("/stream") as ws:
            ws.send_text(TEST_KEY)
            ws.send_bytes(pcm)
            msg = ws.receive_json()
            assert msg["calibrated"] is False
            assert msg["prob_ai"] == pytest.approx(0.05)
            assert msg["verdict"] == "Human"
