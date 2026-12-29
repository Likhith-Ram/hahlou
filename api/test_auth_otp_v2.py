"""
api/test_auth_otp_v2.py — Comprehensive integration & security tests for Hahlou v2
Milestone R3: DLT SMS gateway, HMAC OTP service, /v2/auth/*, /v2/me/*,
and hardened v1 /api/otp/* & /api/users/* routes.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
from typing import AsyncGenerator, Optional
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure test API key is set before importing api.security
os.environ.setdefault("HAHLOU_API_KEY", "test-api-key-for-pytest")

from api.core import auth as core_auth  # noqa: E402
from api.core.database import get_db  # noqa: E402
from api.core.rate_limit import get_rate_limiter  # noqa: E402
from api.models.base import Base  # noqa: E402
from api.models.models import (  # noqa: E402
    ActionTriggered,
    AudioScan,
    AuditEvent,
    OtpChallenge,
    OtpPurpose,
    SessionStatus,
    TelephonySession,
    Verdict,
)
from api.routes import auth_v2, me_v2, otp, users  # noqa: E402
from api.security import _API_KEY  # noqa: E402
from api.services.otp_service import (  # noqa: E402
    OtpService,
    clear_memory_otp_store,
    compute_otp_hmac,
)
from api.services.sms_gateway import (  # noqa: E402
    HttpDltSmsGateway,
    MockDltSmsGateway,
    get_dlt_template_registry,
    get_sms_gateway,
    set_sms_gateway,
)

API_KEY_HEADERS = {"X-API-Key": _API_KEY}


def _extract_last_otp(gateway: MockDltSmsGateway) -> str:
    assert gateway.captured_bodies, "Expected at least one captured SMS body"
    body = gateway.captured_bodies[-1]["message"]
    match = re.search(r"\b(\d{6})\b", body)
    assert match is not None, f"Could not find 6-digit OTP in SMS body: {body!r}"
    return match.group(1)


def _build_test_app() -> FastAPI:
    app = FastAPI(title="Hahlou R3 Test App")
    app.include_router(auth_v2.router)
    app.include_router(me_v2.router)
    app.include_router(otp.router)
    app.include_router(users.router)
    return app


@pytest.fixture
def test_env(tmp_path: Path):
    """Provide an isolated SQLite DB, TestClient, and clean security state per test."""
    db_file = tmp_path / "r3_test.db"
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

    async def _reset_global_state() -> None:
        await get_rate_limiter().reset()
        core_auth.clear_revoked_jtis()
        core_auth.clear_ws_tickets()
        core_auth.set_attestation_verifier(None)
        clear_memory_otp_store()

    asyncio.run(_reset_global_state())
    spy_gateway = MockDltSmsGateway(capture_bodies=True)
    set_sms_gateway(spy_gateway)

    app = _build_test_app()
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            yield client, spy_gateway, session_factory, app
    finally:
        set_sms_gateway(None)
        asyncio.run(_reset_global_state())
        asyncio.run(eng.dispose())


def _login_user(
    client: TestClient,
    spy_gateway: MockDltSmsGateway,
    phone: str,
    *,
    platform: str = "android",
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
            "platform": platform,
            "device_fingerprint": device_fingerprint,
        },
    )
    assert ver_res.status_code == 200, ver_res.text
    return ver_res.json()


# ── SMS Gateway & TRAI DLT Tests ─────────────────────────────────────────────


def test_mock_dlt_gateway_masks_phone_and_never_logs_otp(caplog: pytest.LogCaptureFixture):
    gateway = MockDltSmsGateway()
    secret_otp = "654321"
    with caplog.at_level(logging.INFO):
        res = asyncio.run(
            gateway.send_sms(
                "+919876543210",
                f"Your Hahlou login verification code is {secret_otp}.",
                dlt_entity_id="ENT-1",
                dlt_template_id="TPL-LOGIN",
                sender_id="HAHLOU",
            )
        )

    assert res.delivered is True
    assert res.status == "mock_sent"
    assert res.provider == "mock_dlt"
    assert res.dlt_template_id == "TPL-LOGIN"
    assert res.message_id is not None

    assert "*********3210" in caplog.text
    assert "TPL-LOGIN" in caplog.text
    assert "HAHLOU" in caplog.text
    assert secret_otp not in caplog.text
    assert "+919876543210" not in caplog.text

    assert len(gateway.sent_messages) == 1
    meta = gateway.sent_messages[0]
    assert meta["masked_phone"] == "*********3210"
    assert meta["dlt_template_id"] == "TPL-LOGIN"
    assert meta["sender_id"] == "HAHLOU"
    assert secret_otp not in json.dumps(meta)
    assert "+919876543210" not in json.dumps(meta)


def test_dlt_template_registry_and_gateway_selection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HAHLOU_DLT_ENTITY_ID", "1101999999999999999")
    monkeypatch.setenv("HAHLOU_DLT_SENDER_ID", "VGUARD")
    monkeypatch.setenv("HAHLOU_DLT_TEMPLATE_LOGIN", "TPL-L-99")
    monkeypatch.setenv("HAHLOU_DLT_TEMPLATE_CALLER_CHALLENGE", "TPL-C-88")
    monkeypatch.setenv("HAHLOU_DLT_TEMPLATE_TRUSTED_VERIFY", "TPL-T-77")

    registry = get_dlt_template_registry()
    assert registry[OtpPurpose.login].entity_id == "1101999999999999999"
    assert registry[OtpPurpose.login].sender_id == "VGUARD"
    assert registry[OtpPurpose.login].template_id == "TPL-L-99"
    assert registry[OtpPurpose.caller_challenge].template_id == "TPL-C-88"
    assert registry[OtpPurpose.trusted_circle_verify].template_id == "TPL-T-77"

    set_sms_gateway(None)
    monkeypatch.delenv("HAHLOU_SMS_GATEWAY_URL", raising=False)
    assert isinstance(get_sms_gateway(), MockDltSmsGateway)

    monkeypatch.setenv("HAHLOU_SMS_GATEWAY_URL", "https://sms.example.test/send")
    assert isinstance(get_sms_gateway(), HttpDltSmsGateway)
    set_sms_gateway(None)


def test_http_dlt_gateway_primary_and_failover():
    seen_requests: list[tuple[str, dict, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append((str(request.url), body, dict(request.headers)))
        if str(request.url) == "https://primary.sms.test/v1/send":
            if body.get("text") == "fail_500":
                return httpx.Response(503, json={"error": "upstream unavailable"})
            if body.get("text") == "fail_400":
                return httpx.Response(400, json={"error": "bad template"})
            return httpx.Response(200, json={"message_id": "msg-primary-1"})
        if str(request.url) == "https://backup.sms.test/v1/send":
            return httpx.Response(200, json={"message_id": "msg-fallback-2"})
        return httpx.Response(404)

    async def scenario() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            gw = HttpDltSmsGateway(
                gateway_url="https://primary.sms.test/v1/send",
                fallback_url="https://backup.sms.test/v1/send",
                api_key="sms-secret-key",
                client=client,
            )
            ok = await gw.send_sms(
                "+919876543210",
                "OTP is 123456",
                dlt_entity_id="ENT-9",
                dlt_template_id="TPL-9",
                sender_id="HAHLOU",
            )
            assert ok.delivered is True
            assert ok.status == "sent"
            assert ok.provider == "http_dlt"
            assert ok.message_id == "msg-primary-1"

            fb = await gw.send_sms(
                "+919876543210",
                "fail_500",
                dlt_entity_id="ENT-9",
                dlt_template_id="TPL-9",
                sender_id="HAHLOU",
            )
            assert fb.delivered is True
            assert fb.status == "sent"
            assert fb.provider == "http_dlt_fallback"
            assert fb.message_id == "msg-fallback-2"

            bad = await gw.send_sms(
                "+919876543210",
                "fail_400",
                dlt_entity_id="ENT-9",
                dlt_template_id="TPL-9",
                sender_id="HAHLOU",
            )
            assert bad.delivered is False
            assert bad.status == "failed"

    asyncio.run(scenario())
    first_url, first_body, first_headers = seen_requests[0]
    assert first_url == "https://primary.sms.test/v1/send"
    assert first_body == {
        "to": "+919876543210",
        "text": "OTP is 123456",
        "sender_id": "HAHLOU",
        "dlt_entity_id": "ENT-9",
        "dlt_template_id": "TPL-9",
    }
    assert first_headers["authorization"] == "Bearer sms-secret-key"


def test_otp_hmac_requires_secret_in_production(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HAHLOU_ENV", "production")
    monkeypatch.delenv("HAHLOU_OTP_SECRET", raising=False)
    with pytest.raises(Exception) as exc_info:
        compute_otp_hmac(uuid4(), "+919876543210", "123456")
    assert getattr(exc_info.value, "status_code", None) == 503

    monkeypatch.setenv("HAHLOU_OTP_SECRET", "prod-otp-secret-strong-value")
    digest = compute_otp_hmac(uuid4(), "+919876543210", "123456")
    assert len(digest) == 64


# ── v2 Auth Routes Tests ─────────────────────────────────────────────────────


def test_v2_otp_request_validation_cooldown_ratelimit_and_attestation(
    test_env,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    client, spy_gw, session_factory, _ = test_env

    # Invalid E.164 -> 422
    bad_phone = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "not-a-phone", "purpose": "login"},
    )
    assert bad_phone.status_code == 422

    # Valid formatted Indian phone -> normalized, DLT sent, masked logging
    with caplog.at_level(logging.INFO):
        res1 = client.post(
            "/v2/auth/otp/request",
            json={"phone_e164": "98765 43210", "purpose": "login"},
        )
    assert res1.status_code == 200, res1.text
    body1 = res1.json()
    assert body1["delivery_status"] == "mock_sent"
    assert body1["expires_in_s"] == 300
    assert body1["resend_after_s"] == 30
    cid1 = UUID(body1["challenge_id"])

    otp_code = _extract_last_otp(spy_gw)
    assert otp_code not in caplog.text
    assert "+919876543210" not in caplog.text
    assert otp_code not in json.dumps(list(spy_gw.sent_messages))

    # DB stores HMAC only, never plaintext OTP
    async def _check_db_hmac() -> None:
        async with session_factory() as db:
            row = (
                await db.execute(select(OtpChallenge).where(OtpChallenge.id == cid1))
            ).scalar_one()
            assert row.phone_e164 == "+919876543210"
            assert row.code_hmac != otp_code
            assert len(row.code_hmac) == 64

    asyncio.run(_check_db_hmac())

    # Immediate resend within 30s -> 429 cooldown
    cooldown_res = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876543210", "purpose": "login"},
    )
    assert cooldown_res.status_code == 429
    assert "Retry-After" in cooldown_res.headers

    # Bypass cooldown in DB (simulate >30s elapsed) to test 3/600s phone rate limit
    async def _age_last_sent() -> None:
        async with session_factory() as db:
            await db.execute(
                update(OtpChallenge)
                .where(OtpChallenge.phone_e164 == "+919876543210")
                .values(last_sent_at=datetime.now(timezone.utc) - timedelta(seconds=60))
            )
            await db.commit()

    asyncio.run(_age_last_sent())
    res2 = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876543210", "purpose": "login"},
    )
    assert res2.status_code == 200

    asyncio.run(_age_last_sent())
    res3 = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876543210", "purpose": "login"},
    )
    assert res3.status_code == 200

    asyncio.run(_age_last_sent())
    res4 = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876543210", "purpose": "login"},
    )
    assert res4.status_code == 429

    # Strict attestation rejection and verifier acceptance
    monkeypatch.setenv("HAHLOU_ATTESTATION_STRICT", "true")
    no_att = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876500002", "purpose": "login"},
    )
    assert no_att.status_code == 403

    bad_att = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876500002", "purpose": "login"},
        headers={
            "X-Device-Platform": "android",
            "X-Device-Attestation": "dev-bypass",
        },
    )
    assert bad_att.status_code == 403

    core_auth.set_attestation_verifier(
        lambda platform, token, nonce: core_auth.AttestationResult(
            verified=(token == "valid-integrity-token" and nonce == "n-1"),
            platform=platform,
            verdict="ok" if token == "valid-integrity-token" else "bad",
            device_key_id="att-key-1",
        )
    )
    good_att = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919876500002", "purpose": "login"},
        headers={
            "X-Device-Platform": "android",
            "X-Device-Attestation": "valid-integrity-token",
            "X-Device-Nonce": "n-1",
        },
    )
    assert good_att.status_code == 200


def test_v2_otp_request_ip_rate_limit(test_env):
    client, _, _, _ = test_env
    for idx in range(20):
        res = client.post(
            "/v2/auth/otp/request",
            json={"phone_e164": f"+91980000{idx:04d}", "purpose": "login"},
        )
        assert res.status_code == 200, f"Failed at idx={idx}: {res.text}"

    blocked = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919800009999", "purpose": "login"},
    )
    assert blocked.status_code == 429


def test_v2_otp_verify_lockout_mint_and_single_use(test_env):
    client, spy_gw, _, _ = test_env

    # 1. Attempt lockout on wrong code (5 x 400 -> 6th 429)
    req1 = client.post(
        "/v2/auth/otp/request",
        json={"phone_e164": "+919811111111", "purpose": "login"},
    )
    assert req1.status_code == 200
    cid1 = req1.json()["challenge_id"]

    for _ in range(5):
        wrong = client.post(
            "/v2/auth/otp/verify",
            json={
                "challenge_id": cid1,
                "phone_e164": "+919811111111",
                "code": "000000",
                "purpose": "login",
            },
        )
        assert wrong.status_code == 400

    locked = client.post(
        "/v2/auth/otp/verify",
        json={
            "challenge_id": cid1,
            "phone_e164": "+919811111111",
            "code": _extract_last_otp(spy_gw),
            "purpose": "login",
        },
    )
    assert locked.status_code == 429

    # 2. Valid verification creates user + device + tokens, and cannot be reused
    tokens1 = _login_user(
        client,
        spy_gw,
        "+919822222222",
        platform="ios",
        device_fingerprint="iphone-16",
    )
    assert tokens1["token_type"] == "bearer"
    assert tokens1["is_new_user"] is True
    assert tokens1["expires_in_s"] == 900
    assert tokens1["user_id"]
    assert tokens1["device_id"]

    code_used = _extract_last_otp(spy_gw)
    replay_otp = client.post(
        "/v2/auth/otp/verify",
        json={
            "phone_e164": "+919822222222",
            "code": code_used,
            "purpose": "login",
        },
    )
    assert replay_otp.status_code == 400

    # 3. Second login on same phone & device sets is_new_user=False and keeps user/device IDs
    tokens2 = _login_user(
        client,
        spy_gw,
        "+919822222222",
        platform="ios",
        device_fingerprint="iphone-16",
    )
    assert tokens2["is_new_user"] is False
    assert tokens2["user_id"] == tokens1["user_id"]
    assert tokens2["device_id"] == tokens1["device_id"]


def test_v2_caller_challenge_verify_clears_session_and_cannot_mint_tokens(test_env):
    client, spy_gw, session_factory, _ = test_env

    async def _seed_session() -> UUID:
        async with session_factory() as db:
            sess = TelephonySession(
                caller_phone="+919833333333",
                claimed_identity="Bank Manager",
                session_status=SessionStatus.challenged,
            )
            db.add(sess)
            await db.commit()
            await db.refresh(sess)
            return sess.id

    session_id = asyncio.run(_seed_session())

    req_res = client.post(
        "/v2/auth/otp/request",
        json={
            "phone_e164": "+919833333333",
            "purpose": "caller_challenge",
            "session_id": str(session_id),
        },
    )
    assert req_res.status_code == 200
    cid = req_res.json()["challenge_id"]
    code = _extract_last_otp(spy_gw)

    # /v2/auth/otp/verify rejects non-login purpose
    mint_attempt = client.post(
        "/v2/auth/otp/verify",
        json={
            "challenge_id": cid,
            "phone_e164": "+919833333333",
            "code": code,
            "purpose": "caller_challenge",
        },
    )
    assert mint_attempt.status_code == 400

    # /v2/auth/otp/challenge/verify succeeds and clears TelephonySession
    ch_res = client.post(
        "/v2/auth/otp/challenge/verify",
        json={
            "challenge_id": cid,
            "phone_e164": "+919833333333",
            "code": code,
            "purpose": "caller_challenge",
        },
    )
    assert ch_res.status_code == 200
    assert ch_res.json()["status"] == "verified"
    assert ch_res.json()["session_id"] == str(session_id)

    async def _verify_cleared() -> None:
        async with session_factory() as db:
            sess = (
                await db.execute(select(TelephonySession).where(TelephonySession.id == session_id))
            ).scalar_one()
            assert sess.session_status == SessionStatus.cleared
            events = (
                await db.execute(select(AuditEvent).where(AuditEvent.session_id == session_id))
            ).scalars().all()
            assert len(events) == 1
            assert events[0].action_triggered == ActionTriggered.none
            assert events[0].payload["challenge_id"] == cid

    asyncio.run(_verify_cleared())


def test_v2_refresh_rotation_and_reuse_revokes_entire_family(test_env):
    client, spy_gw, _, _ = test_env

    tok1 = _login_user(client, spy_gw, "+919844444444")
    ref1 = tok1["refresh_token"]

    # Normal rotation ref1 -> ref2
    rot_res = client.post("/v2/auth/refresh", json={"refresh_token": ref1})
    assert rot_res.status_code == 200, rot_res.text
    tok2 = rot_res.json()
    ref2 = tok2["refresh_token"]
    assert ref2 != ref1
    assert tok2["access_token"] != tok1["access_token"]

    # Replay old ref1 -> reuse detected (401) and revokes entire family
    reuse_res = client.post("/v2/auth/refresh", json={"refresh_token": ref1})
    assert reuse_res.status_code == 401
    assert "reuse" in reuse_res.json()["detail"].lower()

    # Now even the newest token ref2 MUST fail with 401
    ref2_after_reuse = client.post("/v2/auth/refresh", json={"refresh_token": ref2})
    assert ref2_after_reuse.status_code == 401

    # Unknown refresh token -> 401
    unknown_res = client.post(
        "/v2/auth/refresh",
        json={"refresh_token": "unknown-refresh-token-value-123456"},
    )
    assert unknown_res.status_code == 401


def test_v2_logout_revokes_jti_and_refresh_tokens_and_stream_ticket(test_env):
    client, spy_gw, _, _ = test_env

    dev1 = _login_user(client, spy_gw, "+919855555555", device_fingerprint="dev-1")
    dev2 = _login_user(client, spy_gw, "+919855555555", device_fingerprint="dev-2")

    # Stream ticket requires JWT and is single-use + bound to user_id
    unauth_ticket = client.post("/v2/auth/stream-ticket")
    assert unauth_ticket.status_code == 401

    ticket_res = client.post(
        "/v2/auth/stream-ticket",
        headers={"Authorization": f"Bearer {dev1['access_token']}"},
    )
    assert ticket_res.status_code == 200
    ticket_body = ticket_res.json()
    assert ticket_body["expires_in_s"] == 30
    ws_data = core_auth.consume_ws_ticket(ticket_body["ticket"])
    assert ws_data is not None
    assert str(ws_data.user_id) == dev1["user_id"]
    assert str(ws_data.device_id) == dev1["device_id"]
    assert core_auth.consume_ws_ticket(ticket_body["ticket"]) is None

    # Logout dev1 only -> revokes dev1 JTI & refresh token; dev2 stays valid
    logout_1 = client.post(
        "/v2/auth/logout",
        json={"refresh_token": dev1["refresh_token"]},
        headers={"Authorization": f"Bearer {dev1['access_token']}"},
    )
    assert logout_1.status_code == 200

    assert (
        client.get(
            "/v2/me",
            headers={"Authorization": f"Bearer {dev1['access_token']}"},
        ).status_code
        == 401
    )
    assert (
        client.post("/v2/auth/refresh", json={"refresh_token": dev1["refresh_token"]}).status_code
        == 401
    )
    assert (
        client.get(
            "/v2/me",
            headers={"Authorization": f"Bearer {dev2['access_token']}"},
        ).status_code
        == 200
    )

    # Logout dev2 with revoke_all_devices=True -> revokes dev2 JTI & refresh token
    logout_all = client.post(
        "/v2/auth/logout",
        json={"revoke_all_devices": True},
        headers={"Authorization": f"Bearer {dev2['access_token']}"},
    )
    assert logout_all.status_code == 200
    assert (
        client.get(
            "/v2/me",
            headers={"Authorization": f"Bearer {dev2['access_token']}"},
        ).status_code
        == 401
    )
    assert (
        client.post("/v2/auth/refresh", json={"refresh_token": dev2["refresh_token"]}).status_code
        == 401
    )


# ── v2 Tenant-Scoped /v2/me/* Tests ──────────────────────────────────────────


def test_v2_me_rejects_static_api_key_and_enforces_strict_isolation(test_env):
    client, spy_gw, session_factory, _ = test_env

    # Static X-API-Key alone cannot access /v2/me/*
    for method, path in [
        ("GET", "/v2/me"),
        ("GET", "/v2/me/contacts"),
        ("GET", "/v2/me/scans"),
        ("GET", "/v2/me/stats"),
        ("DELETE", "/v2/me/scans"),
    ]:
        res = client.request(method, path, headers=API_KEY_HEADERS)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"

    user_a = _login_user(client, spy_gw, "+919866666661", device_fingerprint="ua-dev")
    user_b = _login_user(client, spy_gw, "+919866666662", device_fingerprint="ub-dev")
    hdr_a = {"Authorization": f"Bearer {user_a['access_token']}"}
    hdr_b = {"Authorization": f"Bearer {user_b['access_token']}"}

    # Profile read & update
    patch_a = client.patch("/v2/me", json={"full_name": "Alice A"}, headers=hdr_a)
    assert patch_a.status_code == 200
    assert patch_a.json()["full_name"] == "Alice A"
    assert len(patch_a.json()["devices"]) == 1

    me_b = client.get("/v2/me", headers=hdr_b)
    assert me_b.status_code == 200
    assert me_b.json()["full_name"] is None
    assert me_b.json()["id"] == user_b["user_id"]

    # Contacts normalization & tenant isolation
    bad_contact = client.post(
        "/v2/me/contacts",
        json={"contact_name": "Bad", "contact_phone": "123"},
        headers=hdr_a,
    )
    assert bad_contact.status_code == 422

    add_a = client.post(
        "/v2/me/contacts",
        json={
            "contact_name": "Mom",
            "contact_phone": "98111 22334",
            "relationship_type": "family",
        },
        headers=hdr_a,
    )
    assert add_a.status_code == 201
    contact_a_id = add_a.json()["id"]
    assert add_a.json()["contact_phone"] == "+919811122334"

    assert client.get("/v2/me/contacts", headers=hdr_b).json() == []
    cross_del = client.delete(f"/v2/me/contacts/{contact_a_id}", headers=hdr_b)
    assert cross_del.status_code == 404
    assert len(client.get("/v2/me/contacts", headers=hdr_a).json()) == 1

    own_del = client.delete(f"/v2/me/contacts/{contact_a_id}", headers=hdr_a)
    assert own_del.status_code == 204
    assert client.get("/v2/me/contacts", headers=hdr_a).json() == []

    # Scans & stats tenant isolation
    async def _seed_scans() -> None:
        uid_a = UUID(user_a["user_id"])
        uid_b = UUID(user_b["user_id"])
        async with session_factory() as db:
            db.add_all(
                [
                    AudioScan(
                        user_id=uid_a,
                        language="Hindi",
                        impersonation_risk_score=90.0,
                        verdict=Verdict.synthetic_clone,
                    ),
                    AudioScan(
                        user_id=uid_a,
                        language="Hindi",
                        impersonation_risk_score=10.0,
                        verdict=Verdict.genuine,
                    ),
                    AudioScan(
                        user_id=uid_a,
                        language="English",
                        impersonation_risk_score=50.0,
                        verdict=Verdict.suspicious,
                    ),
                    AudioScan(
                        user_id=uid_b,
                        language="Tamil",
                        impersonation_risk_score=80.0,
                        verdict=Verdict.synthetic_clone,
                    ),
                    AudioScan(
                        user_id=None,
                        language="English",
                        impersonation_risk_score=20.0,
                        verdict=Verdict.genuine,
                    ),
                ]
            )
            await db.commit()

    asyncio.run(_seed_scans())

    page1 = client.get("/v2/me/scans?limit=2", headers=hdr_a)
    assert page1.status_code == 200
    p1_data = page1.json()
    assert len(p1_data["items"]) == 2
    assert p1_data["next_cursor"] is not None
    assert all(item["user_id"] == user_a["user_id"] for item in p1_data["items"])

    page2 = client.get(f"/v2/me/scans?limit=2&cursor={p1_data['next_cursor']}", headers=hdr_a)
    assert page2.status_code == 200
    p2_data = page2.json()
    assert len(p2_data["items"]) == 1
    assert p2_data["next_cursor"] is None
    assert all(item["user_id"] == user_a["user_id"] for item in p2_data["items"])

    stats_a = client.get("/v2/me/stats", headers=hdr_a).json()["stats"]
    assert stats_a["total"] == 3
    assert stats_a["ai_detected"] == 1
    assert stats_a["human_detected"] == 1
    assert stats_a["uncertain"] == 1

    stats_b = client.get("/v2/me/stats", headers=hdr_b).json()["stats"]
    assert stats_b["total"] == 1
    assert stats_b["ai_detected"] == 1

    # Deleting User A's scans must leave User B's scans intact
    del_a = client.delete("/v2/me/scans", headers=hdr_a)
    assert del_a.status_code == 200
    assert client.get("/v2/me/scans", headers=hdr_a).json()["items"] == []
    assert client.get("/v2/me/stats", headers=hdr_a).json()["stats"]["total"] == 0

    b_scans = client.get("/v2/me/scans", headers=hdr_b).json()["items"]
    assert len(b_scans) == 1
    assert client.get("/v2/me/stats", headers=hdr_b).json()["stats"]["total"] == 1


# ── v1 Hardened Compatibility Tests ──────────────────────────────────────────


def test_v1_otp_compatibility_db_and_offline_fallback(test_env):
    client, spy_gw, _, app = test_env

    # Invalid phone rejected cleanly
    bad = client.post(
        "/api/otp/send",
        json={"caller_phone": "invalid"},
        headers=API_KEY_HEADERS,
    )
    assert bad.status_code == 422

    # Valid DB-backed flow
    sent = client.post(
        "/api/otp/send",
        json={"caller_phone": "+919877777771"},
        headers=API_KEY_HEADERS,
    )
    assert sent.status_code == 200
    assert sent.json() == {"status": "sent"}
    code = _extract_last_otp(spy_gw)

    verified = client.post(
        "/api/otp/verify",
        json={"caller_phone": "+919877777771", "code": code},
        headers=API_KEY_HEADERS,
    )
    assert verified.status_code == 200
    assert verified.json() == {"status": "verified"}

    # Offline fallback when get_db yields None
    async def _offline_db() -> AsyncGenerator[None, None]:
        yield None

    app.dependency_overrides[get_db] = _offline_db

    sent_off = client.post(
        "/api/otp/send",
        json={"caller_phone": "+919877777772"},
        headers=API_KEY_HEADERS,
    )
    assert sent_off.status_code == 200
    assert sent_off.json() == {"status": "sent"}
    code_off = _extract_last_otp(spy_gw)

    for _ in range(5):
        wrong_off = client.post(
            "/api/otp/verify",
            json={"caller_phone": "+919877777772", "code": "000000"},
            headers=API_KEY_HEADERS,
        )
        assert wrong_off.status_code == 400

    locked_off = client.post(
        "/api/otp/verify",
        json={"caller_phone": "+919877777772", "code": code_off},
        headers=API_KEY_HEADERS,
    )
    assert locked_off.status_code == 429

    # Fresh offline OTP succeeds and cannot be reused
    sent_off2 = client.post(
        "/api/otp/send",
        json={"caller_phone": "+919877777773"},
        headers=API_KEY_HEADERS,
    )
    assert sent_off2.status_code == 200
    code_off2 = _extract_last_otp(spy_gw)

    ok_off = client.post(
        "/api/otp/verify",
        json={"caller_phone": "+919877777773", "code": code_off2},
        headers=API_KEY_HEADERS,
    )
    assert ok_off.status_code == 200
    assert ok_off.json() == {"status": "verified"}

    reuse_off = client.post(
        "/api/otp/verify",
        json={"caller_phone": "+919877777773", "code": code_off2},
        headers=API_KEY_HEADERS,
    )
    assert reuse_off.status_code == 400

    # Also test direct OtpService unit usage with db=None
    svc = OtpService(sms_gateway=spy_gw)
    cid, status_str, ttl_s, cooldown_s = asyncio.run(
        svc.request_otp(None, "9877777774", OtpPurpose.login)
    )
    assert isinstance(cid, UUID)
    assert status_str == "mock_sent"
    assert ttl_s == 300
    assert cooldown_s == 30
    asyncio.run(svc.verify_otp(None, "+919877777774", _extract_last_otp(spy_gw)))


def test_v1_users_normalization_and_optional_jwt_owner_check(test_env):
    client, spy_gw, _, _ = test_env

    # Invalid phone rejected with 422
    bad_u = client.post(
        "/api/users/",
        json={"phone_number": "not-valid", "full_name": "Bad"},
        headers=API_KEY_HEADERS,
    )
    assert bad_u.status_code == 422

    # Admin API key normalizes phone on create
    u1_res = client.post(
        "/api/users/",
        json={"phone_number": "98888 88881", "full_name": "V1 Admin User"},
        headers=API_KEY_HEADERS,
    )
    assert u1_res.status_code == 201, u1_res.text
    u1_id = u1_res.json()["id"]
    assert u1_res.json()["phone_number"] == "+919888888881"

    bad_c = client.post(
        f"/api/users/{u1_id}/contacts",
        json={"contact_name": "Bad", "contact_phone": "12345"},
        headers=API_KEY_HEADERS,
    )
    assert bad_c.status_code == 422

    c1_res = client.post(
        f"/api/users/{u1_id}/contacts",
        json={"contact_name": "Friend", "contact_phone": "09888888882"},
        headers=API_KEY_HEADERS,
    )
    assert c1_res.status_code == 201
    c1_id = c1_res.json()["id"]
    assert c1_res.json()["contact_phone"] == "+919888888882"

    # When a JWT is supplied alongside X-API-Key, owner checks are enforced
    jwt_user = _login_user(client, spy_gw, "+919888888883")
    both_headers = {
        **API_KEY_HEADERS,
        "Authorization": f"Bearer {jwt_user['access_token']}",
    }

    assert client.get(f"/api/users/{u1_id}", headers=both_headers).status_code == 403
    assert client.get(f"/api/users/{u1_id}/contacts", headers=both_headers).status_code == 403
    assert (
        client.delete(f"/api/users/contacts/{c1_id}", headers=both_headers).status_code
        == 404
    )
    assert client.get(f"/api/users/{jwt_user['user_id']}", headers=both_headers).status_code == 200
    list_res = client.get("/api/users/", headers=both_headers)
    assert list_res.status_code == 200
    assert [u["id"] for u in list_res.json()] == [jwt_user["user_id"]]
