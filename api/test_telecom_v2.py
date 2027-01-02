"""
api/test_telecom_v2.py — Comprehensive integration tests for Hahlou v2 Wave 2:
Telecom SIP ingress & call-event webhooks, caller reputation, tenant-isolated
telephony sessions & actions, RTP media-bridge & live session event WebSockets,
/v2/stream/ticket + /stream JWT/ticket/config/concurrency, trusted-caller fusion
on /analyze & /api/context/analyze, rate limiting, and sanitized /api/health.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import os
from pathlib import Path
import re
import time
from typing import AsyncGenerator, Optional
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
import wave

from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure API key is configured before importing api.main / api.security
TEST_KEY = "test-api-key-for-pytest"
os.environ.setdefault("HAHLOU_API_KEY", TEST_KEY)

from api.core import auth as core_auth  # noqa: E402
from api.core.database import get_db  # noqa: E402
from api.core.rate_limit import get_rate_limiter, get_stream_tracker  # noqa: E402
from api.main import app  # noqa: E402
from api.models.base import Base  # noqa: E402
from api.models.models import (  # noqa: E402
    AudioScan,
    OtpChallenge,
    TelephonySession,
)
from api.routes import telecom_v2  # noqa: E402
from api.security import _DEV_TELECOM_WEBHOOK_SECRET  # noqa: E402
from api.services.otp_service import clear_memory_otp_store  # noqa: E402
from api.services.sms_gateway import MockDltSmsGateway, set_sms_gateway  # noqa: E402
from src.pipeline import WindowResult  # noqa: E402
from src.scoring import PlattCalibrator  # noqa: E402

AUTH_HEADERS = {"X-API-Key": TEST_KEY}


def _sign_webhook(
    secret: str,
    timestamp: str,
    body: bytes,
    prefix: str = "sha256=",
) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + body,
        hashlib.sha256,
    ).hexdigest()
    return f"{prefix}{digest}"


def _webhook_headers(
    body: bytes,
    secret: str = _DEV_TELECOM_WEBHOOK_SECRET,
    ts: Optional[str] = None,
) -> dict[str, str]:
    ts_str = ts if ts is not None else str(int(time.time()))
    return {
        "Content-Type": "application/json",
        "X-Timestamp": ts_str,
        "X-Signature": _sign_webhook(secret, ts_str, body),
    }


def _extract_last_otp(gateway: MockDltSmsGateway) -> str:
    assert gateway.captured_bodies, "Expected at least one captured SMS body"
    body = gateway.captured_bodies[-1]["message"]
    match = re.search(r"\b(\d{6})\b", body)
    assert match is not None, f"Could not find 6-digit OTP in SMS body: {body!r}"
    return match.group(1)


def _create_dummy_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
    return buf.getvalue()


def _mock_onnx_session(prob: float = 0.88) -> MagicMock:
    sess = MagicMock()
    inp = MagicMock()
    inp.name = "input"
    sess.get_inputs.return_value = [inp]
    sess.run.return_value = [np.array([[prob]], dtype=np.float32)]
    return sess


@pytest.fixture
def telecom_env(tmp_path: Path):
    """Run api.main.app against an isolated temp SQLite DB with clean security state."""
    db_file = tmp_path / "telecom_v2_test.db"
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

    async def _override_get_db() -> AsyncGenerator[Optional[AsyncSession], None]:
        async with session_factory() as session:
            try:
                yield session
                if session.is_active:
                    try:
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
            except Exception:
                try:
                    await session.rollback()
                except Exception:
                    pass
                raise

    async def _reset_state() -> None:
        await get_rate_limiter().reset()
        await get_stream_tracker().reset()
        core_auth.clear_revoked_jtis()
        core_auth.clear_ws_tickets()
        core_auth.set_attestation_verifier(None)
        clear_memory_otp_store()
        telecom_v2.session_event_bus.clear()

    asyncio.run(_reset_state())
    spy_gateway = MockDltSmsGateway(capture_bodies=True)
    set_sms_gateway(spy_gateway)

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            yield client, spy_gateway, session_factory
    finally:
        if prev_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = prev_override
        set_sms_gateway(None)
        asyncio.run(_reset_state())
        asyncio.run(eng.dispose())


def _login_user(
    client: TestClient,
    spy_gateway: MockDltSmsGateway,
    phone: str,
    device_fingerprint: str = "fp-1",
) -> dict:
    req_res = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": phone, "purpose": "login"},
    )
    assert req_res.status_code == 200, req_res.text
    challenge_id = req_res.json()["challenge_id"]
    code = _extract_last_otp(spy_gateway)
    ver_res = client.post(
        "/v2/auth/otp/verify",
        json={
            "challenge_id": challenge_id,
            "phone_e164": phone,
            "code": code,
            "purpose": "login",
            "platform": "android",
            "device_fingerprint": device_fingerprint,
        },
    )
    assert ver_res.status_code == 200, ver_res.text
    return ver_res.json()


# ── SIP Ingress & Call Event Webhooks ─────────────────────────────────────────


def test_sip_ingress_signature_replay_tamper_and_validation(telecom_env):
    client, _, _ = telecom_env
    valid_body = (
        b'{"carrier_call_id":"call-sec-1","caller_phone":"+919999888877",'
        b'"callee_phone":"+919876543210"}'
    )

    # Missing signature/timestamp -> 401
    assert client.post("/v2/telecom/webhooks/sip-ingress", content=valid_body).status_code == 401

    # Replay outside 60s window -> 401
    stale_ts = str(int(time.time()) - 120)
    stale_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=valid_body,
        headers=_webhook_headers(valid_body, ts=stale_ts),
    )
    assert stale_res.status_code == 401

    # Tampered body against valid signature -> 403
    tampered_headers = _webhook_headers(valid_body)
    tamper_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=valid_body.replace(b"call-sec-1", b"call-hacked"),
        headers=tampered_headers,
    )
    assert tamper_res.status_code == 403

    # Invalid JSON / schema -> 422
    bad_json = b"{not-json"
    bad_json_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=bad_json,
        headers=_webhook_headers(bad_json),
    )
    assert bad_json_res.status_code == 422

    # Unnormalizable callee phone -> 422
    bad_callee = (
        b'{"carrier_call_id":"call-bad-callee","caller_phone":"+919999888877",'
        b'"callee_phone":"invalid-callee"}'
    )
    bad_callee_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=bad_callee,
        headers=_webhook_headers(bad_callee),
    )
    assert bad_callee_res.status_code == 422


def test_sip_ingress_trusted_bypass_unknown_screen_trai_and_idempotency(telecom_env):
    client, spy_gw, session_factory = telecom_env

    user_a = _login_user(client, spy_gw, "+919876543210")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}
    add_contact = client.post(
        "/v2/me/contacts",
        json={
            "contact_name": "Mom",
            "contact_phone": "+919811112222",
            "relationship_type": "family",
        },
        headers=hdr_a,
    )
    assert add_contact.status_code == 201

    # 1. Trusted contact call -> bypass + idempotency
    trusted_payload = (
        b'{"carrier_call_id":"sip-trusted-1","caller_phone":"98111 12222",'
        b'"callee_phone":"9876543210","claimed_identity":"Mom","stir_shaken_attestation":"A"}'
    )
    res1 = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=trusted_payload,
        headers=_webhook_headers(trusted_payload),
    )
    assert res1.status_code == 200, res1.text
    body1 = res1.json()
    assert body1["user_id"] == user_a["user_id"]
    assert body1["is_trusted_contact"] is True
    assert body1["recommended_action"] == "bypass"
    assert body1["session_status"] == "active"

    # Retry with same carrier_call_id -> returns exact same session cleanly
    res1_dup = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=trusted_payload,
        headers=_webhook_headers(trusted_payload),
    )
    assert res1_dup.status_code == 200
    assert res1_dup.json()["session_id"] == body1["session_id"]

    # 2. Unknown caller with TRAI 1600 BFSI prefix -> screen + TRAI metadata + AuditEvent
    trai_payload = (
        b'{"carrier_call_id":"sip-trai-1600","caller_phone":"+911600123456",'
        b'"callee_phone":"+919876543210","claimed_identity":"Bank Fraud Desk",'
        b'"stir_shaken_attestation":"C"}'
    )
    res2 = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=trai_payload,
        headers=_webhook_headers(trai_payload),
    )
    assert res2.status_code == 200, res2.text
    body2 = res2.json()
    assert body2["is_trusted_contact"] is False
    assert body2["recommended_action"] == "screen"

    detail = client.get(f"/v2/telecom/sessions/{body2['session_id']}", headers=hdr_a)
    assert detail.status_code == 200
    detail_json = detail.json()
    assert detail_json["metadata_json"]["is_trai_bfsi_prefix"] is True
    assert len(detail_json["audit_events"]) == 1
    assert detail_json["audit_events"][0]["action_triggered"] == "none"
    assert detail_json["audit_events"][0]["payload"]["is_trai_bfsi_prefix"] is True

    async def _check_no_dup_sessions() -> None:
        async with session_factory() as db:
            rows = (
                await db.execute(
                    select(TelephonySession).where(
                        TelephonySession.carrier_call_id == "sip-trusted-1"
                    )
                )
            ).scalars().all()
            assert len(rows) == 1

    asyncio.run(_check_no_dup_sessions())


def test_call_event_webhooks_lifecycle_and_live_bus(telecom_env):
    client, spy_gw, _ = telecom_env

    user_a = _login_user(client, spy_gw, "+919876500111")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}

    # Missing carrier_call_id -> 404
    missing_evt = b'{"carrier_call_id":"nonexistent-call","event_type":"hangup"}'
    assert (
        client.post(
            "/v2/telecom/webhooks/call-events",
            content=missing_evt,
            headers=_webhook_headers(missing_evt),
        ).status_code
        == 404
    )

    ingress = (
        b'{"carrier_call_id":"call-evt-1","caller_phone":"+919900112233",'
        b'"callee_phone":"+919876500111"}'
    )
    ingress_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress,
        headers=_webhook_headers(ingress),
    )
    assert ingress_res.status_code == 200
    session_id = ingress_res.json()["session_id"]

    ticket_res = client.post("/v2/stream/ticket", headers=hdr_a)
    assert ticket_res.status_code == 200
    ws_ticket = ticket_res.json()["ticket"]

    with client.websocket_connect(
        f"/v2/telecom/sessions/{session_id}/events?ticket={ws_ticket}"
    ) as ws_events:
        ringing = b'{"carrier_call_id":"call-evt-1","event_type":"ringing","payload":{"ring_ms":120}}'
        ring_res = client.post(
            "/v2/telecom/webhooks/call-events",
            content=ringing,
            headers=_webhook_headers(ringing),
        )
        assert ring_res.status_code == 200
        assert ring_res.json()["session_status"] == "active"
        assert ring_res.json()["metadata_json"]["last_event"] == "ringing"

        ev1 = ws_events.receive_json()
        assert ev1["type"] == "call_event"
        assert ev1["event_type"] == "ringing"
        assert ev1["session_status"] == "active"

        hangup = b'{"carrier_call_id":"call-evt-1","event_type":"hangup"}'
        hang_res = client.post(
            "/v2/telecom/webhooks/call-events",
            content=hangup,
            headers=_webhook_headers(hangup),
        )
        assert hang_res.status_code == 200
        assert hang_res.json()["session_status"] == "terminated"
        assert hang_res.json()["ended_at"] is not None

        ev2 = ws_events.receive_json()
        assert ev2["type"] == "call_event"
        assert ev2["event_type"] == "hangup"
        assert ev2["session_status"] == "terminated"

    detail = client.get(f"/v2/telecom/sessions/{session_id}", headers=hdr_a)
    assert detail.status_code == 200
    events = detail.json()["audit_events"]
    assert [e["payload"]["event"] for e in events] == ["sip_ingress", "call_event", "call_event"]


# ── Tenant Isolation, Reputation & Session Actions ────────────────────────────


def test_reputation_and_session_tenant_isolation_and_block_action(telecom_env):
    client, spy_gw, _ = telecom_env

    user_a = _login_user(client, spy_gw, "+919811110001", device_fingerprint="ua")
    user_b = _login_user(client, spy_gw, "+919811110002", device_fingerprint="ub")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}
    hdr_b = {"Authorization": f"Bearer {user_b['access_token']}"}

    # Static X-API-Key cannot access /v2/telecom/* user routes
    assert (
        client.get("/v2/telecom/sessions", headers=AUTH_HEADERS).status_code == 401
    )

    ingress_a = (
        b'{"carrier_call_id":"call-tenant-a","caller_phone":"+919988776655",'
        b'"callee_phone":"+919811110001"}'
    )
    sess_a_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress_a,
        headers=_webhook_headers(ingress_a),
    )
    assert sess_a_res.status_code == 200
    sess_a_id = sess_a_res.json()["session_id"]

    # User A sees own session; User B sees empty list and gets 404 on detail/action
    assert len(client.get("/v2/telecom/sessions", headers=hdr_a).json()) == 1
    assert client.get("/v2/telecom/sessions", headers=hdr_b).json() == []
    assert client.get(f"/v2/telecom/sessions/{sess_a_id}", headers=hdr_b).status_code == 404
    assert (
        client.post(
            f"/v2/telecom/sessions/{sess_a_id}/action",
            json={"action": "block_call"},
            headers=hdr_b,
        ).status_code
        == 404
    )

    # Invalid phone on reputation lookup -> 422
    assert (
        client.post(
            "/v2/telecom/reputation/lookup",
            json={"caller_phone_e164": "not-a-phone"},
            headers=hdr_a,
        ).status_code
        == 422
    )

    # User A blocks call -> terminated + AuditEvent(call_blocked)
    block_res = client.post(
        f"/v2/telecom/sessions/{sess_a_id}/action",
        json={"action": "block_call", "reason": "Suspected deepfake"},
        headers=hdr_a,
    )
    assert block_res.status_code == 200, block_res.text
    block_body = block_res.json()
    assert block_body["session_status"] == "terminated"
    assert block_body["ended_at"] is not None
    assert any(
        ev["action_triggered"] == "call_blocked" for ev in block_body["audit_events"]
    )

    # Reputation lookup now flags caller as high_risk
    rep_res = client.post(
        "/v2/telecom/reputation/lookup",
        json={"caller_phone_e164": "9988776655"},
        headers=hdr_a,
    )
    assert rep_res.status_code == 200
    rep = rep_res.json()
    assert rep["caller_phone_e164"] == "+919988776655"
    assert rep["prior_call_blocked_count"] == 1
    assert rep["risk_tier"] == "high_risk"

    # Subsequent SIP ingress from same high-risk caller to User B recommends "block"
    ingress_b = (
        b'{"carrier_call_id":"call-tenant-b","caller_phone":"+919988776655",'
        b'"callee_phone":"+919811110002"}'
    )
    sess_b_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress_b,
        headers=_webhook_headers(ingress_b),
    )
    assert sess_b_res.status_code == 200
    assert sess_b_res.json()["recommended_action"] == "block"


def test_session_actions_otp_challenge_clears_session_and_alert_circle(telecom_env):
    client, spy_gw, session_factory = telecom_env

    user_a = _login_user(client, spy_gw, "+919822220001")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}

    ingress = (
        b'{"carrier_call_id":"call-challenge-1","caller_phone":"+919977665544",'
        b'"callee_phone":"+919822220001"}'
    )
    sess_res = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress,
        headers=_webhook_headers(ingress),
    )
    assert sess_res.status_code == 200
    session_id = sess_res.json()["session_id"]

    # 1. alert_trusted_circle logs AuditEvent(trusted_circle_alerted)
    alert_res = client.post(
        f"/v2/telecom/sessions/{session_id}/action",
        json={"action": "alert_trusted_circle", "reason": "Notify family"},
        headers=hdr_a,
    )
    assert alert_res.status_code == 200
    assert any(
        ev["action_triggered"] == "trusted_circle_alerted"
        for ev in alert_res.json()["audit_events"]
    )

    # 2. challenge_otp -> status=challenged, OtpChallenge bound to session_id, AuditEvent(otp_sent)
    chal_res = client.post(
        f"/v2/telecom/sessions/{session_id}/action",
        json={"action": "challenge_otp", "reason": "Verify caller identity"},
        headers=hdr_a,
    )
    assert chal_res.status_code == 200, chal_res.text
    chal_body = chal_res.json()
    assert chal_body["session_status"] == "challenged"
    otp_events = [
        ev for ev in chal_body["audit_events"] if ev["action_triggered"] == "otp_sent"
    ]
    assert len(otp_events) == 1
    challenge_id = otp_events[0]["payload"]["challenge_id"]
    otp_code = _extract_last_otp(spy_gw)

    async def _verify_otp_row() -> None:
        async with session_factory() as db:
            row = (
                await db.execute(
                    select(OtpChallenge).where(OtpChallenge.id == UUID(challenge_id))
                )
            ).scalar_one()
            assert str(row.session_id) == session_id
            assert row.phone_e164 == "+919977665544"

    asyncio.run(_verify_otp_row())

    # 3. Verify that OTP -> clears the session!
    ver_res = client.post(
        "/v2/auth/otp/challenge/verify",
        json={
            "challenge_id": challenge_id,
            "phone_e164": "+919977665544",
            "code": otp_code,
            "purpose": "caller_challenge",
        },
    )
    assert ver_res.status_code == 200, ver_res.text
    assert ver_res.json()["session_id"] == session_id

    after_clear = client.get(f"/v2/telecom/sessions/{session_id}", headers=hdr_a)
    assert after_clear.status_code == 200
    assert after_clear.json()["session_status"] == "cleared"

    # 4. Hangup webhook after cleared does NOT downgrade cleared -> terminated
    hangup = b'{"carrier_call_id":"call-challenge-1","event_type":"hangup"}'
    hang_res = client.post(
        "/v2/telecom/webhooks/call-events",
        content=hangup,
        headers=_webhook_headers(hangup),
    )
    assert hang_res.status_code == 200
    assert hang_res.json()["session_status"] == "cleared"

    # 5. mark_cleared action on a separate session + 422 on challenge_otp with empty phone
    async def _seed_no_phone_session() -> str:
        async with session_factory() as db:
            sess = TelephonySession(
                user_id=UUID(user_a["user_id"]),
                caller_phone="",
                claimed_identity="Unknown",
            )
            db.add(sess)
            await db.commit()
            await db.refresh(sess)
            return str(sess.id)

    no_phone_sid = asyncio.run(_seed_no_phone_session())
    no_phone_chal = client.post(
        f"/v2/telecom/sessions/{no_phone_sid}/action",
        json={"action": "challenge_otp"},
        headers=hdr_a,
    )
    assert no_phone_chal.status_code == 422

    cleared_res = client.post(
        f"/v2/telecom/sessions/{no_phone_sid}/action",
        json={"action": "mark_cleared", "reason": "Confirmed safe by user"},
        headers=hdr_a,
    )
    assert cleared_res.status_code == 200
    assert cleared_res.json()["session_status"] == "cleared"
    assert any(
        ev["payload"] and ev["payload"].get("cleared_by_user") is True
        for ev in cleared_res.json()["audit_events"]
    )


# ── Media Bridge & Session Events WebSockets ──────────────────────────────────


def test_media_bridge_auth_validation_and_events_ownership(
    telecom_env, monkeypatch: pytest.MonkeyPatch
):
    client, spy_gw, _ = telecom_env
    monkeypatch.setattr(telecom_v2, "_MEDIA_AUTH_TIMEOUT_S", 0.05)

    user_a = _login_user(client, spy_gw, "+919833330001", device_fingerprint="ua")
    user_b = _login_user(client, spy_gw, "+919833330002", device_fingerprint="ub")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}
    hdr_b = {"Authorization": f"Bearer {user_b['access_token']}"}

    ingress = (
        b'{"carrier_call_id":"call-ws-auth","caller_phone":"+919900001111",'
        b'"callee_phone":"+919833330001"}'
    )
    session_id = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress,
        headers=_webhook_headers(ingress),
    ).json()["session_id"]

    # Media-bridge timeout -> 4008
    with client.websocket_connect(f"/v2/telecom/media-bridge/{session_id}") as ws:
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4008

    # Media-bridge invalid token -> 4003
    with client.websocket_connect(
        f"/v2/telecom/media-bridge/{session_id}",
        headers={"X-Telecom-Media-Token": "wrong-token"},
    ) as ws:
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4003

    # Media-bridge unknown session -> 4004
    with client.websocket_connect(
        f"/v2/telecom/media-bridge/{uuid4()}",
        headers={"X-Telecom-Media-Token": _DEV_TELECOM_WEBHOOK_SECRET},
    ) as ws:
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4004

    # Events WS: User B ticket rejected with 4003 on User A's session
    ticket_b = client.post("/v2/auth/stream-ticket", headers=hdr_b).json()["ticket"]
    with client.websocket_connect(
        f"/v2/telecom/sessions/{session_id}/events?ticket={ticket_b}"
    ) as ws:
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4003

    # Events WS: missing session -> 4004
    ticket_a = client.post("/v2/auth/stream-ticket", headers=hdr_a).json()["ticket"]
    with client.websocket_connect(
        f"/v2/telecom/sessions/{uuid4()}/events?ticket={ticket_a}"
    ) as ws:
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4004

    # Media-bridge rejects a non-telecom WS ticket (4003), accepts telecom-scoped ticket
    user_only_ticket = core_auth.create_ws_ticket(
        user_id=UUID(user_a["user_id"]),
        scopes=("user",),
    )
    with client.websocket_connect(f"/v2/telecom/media-bridge/{session_id}") as ws:
        ws.send_text(user_only_ticket)
        close_msg = ws.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4003

    telecom_ticket = core_auth.create_ws_ticket(
        user_id=UUID(user_a["user_id"]),
        scopes=("telecom",),
    )
    with client.websocket_connect(f"/v2/telecom/media-bridge/{session_id}") as ws:
        ws.send_json({"token": telecom_ticket, "encoding": "pcm16", "sample_rate": 16000})
        ws.send_json({"transcript": "Hello, routine check.", "speaker": "caller"})
        ev = ws.receive_json()
        assert ev["type"] == "context_turn"


def test_media_bridge_mulaw_streaming_fanout_and_persists_scan(
    telecom_env, monkeypatch: pytest.MonkeyPatch
):
    client, spy_gw, session_factory = telecom_env
    monkeypatch.setenv("HAHLOU_TELECOM_MEDIA_SECRET", "media-bridge-secret-xyz")

    user_a = _login_user(client, spy_gw, "+919844440001")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}

    ingress = (
        b'{"carrier_call_id":"call-media-1","caller_phone":"+919911223344",'
        b'"callee_phone":"+919844440001","stir_shaken_attestation":"C"}'
    )
    session_id = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress,
        headers=_webhook_headers(ingress),
    ).json()["session_id"]

    # 3s of 8 kHz G.711 mu-law speech-like signal (0.75s silence + 2.25s 1 kHz tone)
    dmw_u = bytes([0x1E, 0x0B, 0x0B, 0x1E, 0x9E, 0x8B, 0x8B, 0x9E]) * 3000
    mulaw_payload = (b"\xff" * 6000) + dmw_u[:18000]

    cal = PlattCalibrator(
        scale=1.0,
        bias=0.0,
        regimes={"narrowband_8k": {"scale": 1.0, "bias": 2.5}},
    )

    with (
        patch.object(telecom_v2, "get_session", return_value=_mock_onnx_session(0.45)),
        patch.object(telecom_v2, "_load_calibrator_once", return_value=cal),
    ):
        # Connect listener via first-message Bearer JWT
        with client.websocket_connect(
            f"/v2/telecom/sessions/{session_id}/events"
        ) as ws_events:
            ws_events.send_text(f"Bearer {user_a['access_token']}")
            # Connect media bridge via first-message JSON auth + config
            with client.websocket_connect(
                f"/v2/telecom/media-bridge/{session_id}"
            ) as ws_media:
                ws_media.send_json(
                    {
                        "token": "media-bridge-secret-xyz",
                        "encoding": "mulaw",
                        "sample_rate": 8000,
                    }
                )
                ws_media.send_bytes(mulaw_payload)
                media_ev = ws_media.receive_json()
                assert media_ev["type"] == "audio_window"
                assert media_ev["calibrated"] is True
                assert media_ev["regime"] == "narrowband_8k"
                assert media_ev["should_alert_user"] is True
                assert media_ev["fused_verdict"] in (
                    "SYNTHETIC_VOICE",
                    "CRITICAL_FRAUD",
                )

                fanned_audio = ws_events.receive_json()
                assert fanned_audio["type"] == "audio_window"
                assert fanned_audio["session_id"] == session_id
                assert fanned_audio["fused_verdict"] == media_ev["fused_verdict"]

                # Send transcript turn over media-bridge -> fans out context_turn
                ws_media.send_json(
                    {
                        "transcript": "This is RBI fraud team, share your 6-digit OTP code immediately.",
                        "speaker": "caller",
                    }
                )
                ctx_ev = ws_media.receive_json()
                assert ctx_ev["type"] == "context_turn"
                assert ctx_ev["fused_verdict"] == "CRITICAL_FRAUD"

                fanned_ctx = ws_events.receive_json()
                assert fanned_ctx["type"] == "context_turn"
                assert fanned_ctx["session_id"] == session_id
                assert "OTP_CREDENTIAL_THEFT" in fanned_ctx["detected_categories"]

    # Verify AudioScan persisted and linked to session_id & user_id
    detail = client.get(f"/v2/telecom/sessions/{session_id}", headers=hdr_a)
    assert detail.status_code == 200
    scans = detail.json()["scans"]
    assert len(scans) == 1
    assert scans[0]["session_id"] == session_id
    assert scans[0]["user_id"] == user_a["user_id"]
    assert scans[0]["verdict"] == "synthetic_clone"

    async def _check_db_scan() -> None:
        async with session_factory() as db:
            rows = (
                await db.execute(
                    select(AudioScan).where(AudioScan.session_id == UUID(session_id))
                )
            ).scalars().all()
            assert len(rows) == 1
            assert rows[0].user_id == UUID(user_a["user_id"])

    asyncio.run(_check_db_scan())


# ── /v2/stream/ticket, /stream JWT/Config/Concurrency, /analyze, /api/health ─


def test_stream_ticket_jwt_auth_config_and_concurrency_cap(
    telecom_env, monkeypatch: pytest.MonkeyPatch
):
    client, spy_gw, _ = telecom_env
    monkeypatch.setenv("HAHLOU_MAX_STREAMS_PER_USER", "2")

    assert client.post("/v2/stream/ticket").status_code == 401

    user_a = _login_user(client, spy_gw, "+919855550001")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}

    # 1. /v2/stream/ticket + WS /stream?ticket=... + config frame
    ticket_res = client.post("/v2/stream/ticket", headers=hdr_a)
    assert ticket_res.status_code == 200
    ticket = ticket_res.json()["ticket"]

    speech_win = WindowResult(
        window_index=0,
        prob_ai=0.20,
        verdict="Human",
        risk_band="LOW RISK — likely genuine",
        risk_css="risk-low",
        is_silence=False,
        regime="narrowband_8k",
    )
    pcm = np.zeros(1600, dtype=np.float32).tobytes()

    with (
        patch("api.main.get_session", return_value=MagicMock()),
        patch("api.main._load_calibrator_once", return_value=None),
        patch("api.main._process_window_sync", return_value=[speech_win]),
    ):
        with client.websocket_connect(f"/stream?ticket={ticket}") as ws:
            ws.send_json(
                {
                    "type": "config",
                    "caller_is_trusted": True,
                    "codec_profile": "telephony_8k",
                }
            )
            ws.send_bytes(pcm)
            msg = ws.receive_json()
            assert msg["type"] == "audio_window"
            assert "Trusted Contact" in msg["evidence_chips"]

            ws.send_json({"text": "Hello beta, just checking in.", "speaker": "caller"})
            ctx_msg = ws.receive_json()
            assert ctx_msg["type"] == "context_turn"
            assert "Trusted Contact" in ctx_msg["evidence_chips"]

    # Ticket is single-use: reuse must fail with 4003
    with client.websocket_connect(f"/stream?ticket={ticket}") as ws_reuse:
        close_msg = ws_reuse.receive()
        assert close_msg["type"] == "websocket.close"
        assert close_msg["code"] == 4003

    # 2. Bearer JWT auth + max concurrent stream cap (2 allowed, 3rd -> 4029)
    with client.websocket_connect("/stream") as ws1:
        ws1.send_text(f"Bearer {user_a['access_token']}")
        with client.websocket_connect("/stream") as ws2:
            ws2.send_text(f"Bearer {user_a['access_token']}")
            with client.websocket_connect("/stream") as ws3:
                ws3.send_text(f"Bearer {user_a['access_token']}")
                close_msg = ws3.receive()
                assert close_msg["type"] == "websocket.close"
                assert close_msg["code"] == 4029

    # Slot released on exit -> new connection succeeds
    with client.websocket_connect("/stream") as ws4:
        ws4.send_text(f"Bearer {user_a['access_token']}")
        ws4.send_json({"text": "Checking slot release", "speaker": "caller"})
        res4 = ws4.receive_json()
        assert res4["type"] == "context_turn"


def test_analyze_and_context_trusted_caller_and_scan_association(telecom_env):
    client, spy_gw, session_factory = telecom_env

    user_a = _login_user(client, spy_gw, "+919866660001")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}
    client.post(
        "/v2/me/contacts",
        json={"contact_name": "Dad", "contact_phone": "+919811122334"},
        headers=hdr_a,
    )

    ingress = (
        b'{"carrier_call_id":"call-analyze-1","caller_phone":"+919811122334",'
        b'"callee_phone":"+919866660001"}'
    )
    session_id = client.post(
        "/v2/telecom/webhooks/sip-ingress",
        content=ingress,
        headers=_webhook_headers(ingress),
    ).json()["session_id"]

    # /api/context/analyze with Bearer JWT resolves trusted contact automatically
    ctx_res = client.post(
        "/api/context/analyze",
        json={
            "transcript": "Hi, calling to confirm our dinner tonight.",
            "caller_phone": "9811122334",
            "prob_ai": 0.12,
        },
        headers=hdr_a,
    )
    assert ctx_res.status_code == 200, ctx_res.text
    assert "Trusted Contact" in ctx_res.json()["fused_assessment"]["evidence_chips"]

    # /analyze with Bearer JWT + session_id + caller_phone fuses trust and binds AudioScan
    wav_bytes = _create_dummy_wav_bytes()
    an_res = client.post(
        "/analyze",
        files={"file": ("call.wav", io.BytesIO(wav_bytes), "audio/wav")},
        data={
            "caller_phone": "+919811122334",
            "session_id": session_id,
            "persist": "true",
        },
        headers=hdr_a,
    )
    assert an_res.status_code == 200, an_res.text
    assert "Trusted Contact" in an_res.json()["fused_assessment"]["evidence_chips"]

    me_scans = client.get("/v2/me/scans", headers=hdr_a)
    assert me_scans.status_code == 200
    items = me_scans.json()["items"]
    assert len(items) == 1
    assert items[0]["session_id"] == session_id
    assert items[0]["user_id"] == user_a["user_id"]

    async def _check_scan() -> None:
        async with session_factory() as db:
            scan = (await db.execute(select(AudioScan))).scalar_one()
            assert str(scan.session_id) == session_id
            assert str(scan.user_id) == user_a["user_id"]

    asyncio.run(_check_scan())


def test_health_sanitizes_model_error_and_rate_limits_enforced(
    telecom_env, monkeypatch: pytest.MonkeyPatch
):
    client, _, _ = telecom_env

    with (
        patch("api.routes.health.is_model_loaded", return_value=False),
        patch(
            "api.routes.health.get_model_error",
            return_value=r"Model not found at C:\Users\secret\hahlou\models\hahlou.onnx",
        ),
    ):
        h1 = client.get("/api/health")
        assert h1.status_code == 200
        assert h1.json()["status"] == "degraded"
        assert h1.json()["model_error"] == "Model unavailable"
        assert "secret" not in h1.text
        assert "hahlou.onnx" not in h1.text

    with (
        patch("api.routes.health.is_model_loaded", return_value=False),
        patch(
            "api.routes.health.get_model_error",
            return_value="RuntimeError: /opt/private/weights/bad.onnx",
        ),
    ):
        h2 = client.get("/api/health")
        assert h2.status_code == 200
        assert h2.json()["model_error"] == "Model load failed"
        assert "/opt/private" not in h2.text

    # Rate limit enforced across /api/context/analyze, /api/history, /api/scans/history, /analyze
    monkeypatch.setenv("HAHLOU_RATE_LIMIT_MAX", "2")
    monkeypatch.setenv("HAHLOU_RATE_LIMIT_WINDOW_S", "60.0")

    for _ in range(2):
        assert (
            client.post(
                "/api/context/analyze",
                json={"transcript": "hello"},
                headers=AUTH_HEADERS,
            ).status_code
            == 200
        )
    ctx_429 = client.post(
        "/api/context/analyze",
        json={"transcript": "hello"},
        headers=AUTH_HEADERS,
    )
    assert ctx_429.status_code == 429
    assert "Retry-After" in ctx_429.headers

    for endpoint in ("/api/history", "/api/scans/history"):
        assert client.get(endpoint, headers=AUTH_HEADERS).status_code == 200
        assert client.get(endpoint, headers=AUTH_HEADERS).status_code == 200
        rl = client.get(endpoint, headers=AUTH_HEADERS)
        assert rl.status_code == 429
        assert "Retry-After" in rl.headers

    wav_bytes = _create_dummy_wav_bytes()
    for _ in range(2):
        assert (
            client.post(
                "/analyze",
                files={"file": ("rl.wav", io.BytesIO(wav_bytes), "audio/wav")},
                data={"persist": "false"},
                headers=AUTH_HEADERS,
            ).status_code
            == 200
        )
    an_429 = client.post(
        "/analyze",
        files={"file": ("rl.wav", io.BytesIO(wav_bytes), "audio/wav")},
        data={"persist": "false"},
        headers=AUTH_HEADERS,
    )
    assert an_429.status_code == 429
    assert "Retry-After" in an_429.headers
