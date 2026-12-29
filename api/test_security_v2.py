"""
api/test_security_v2.py — Unit and integration tests for Hahlou v2 Wave 1 security:
phone E.164 normalization, trusted-proxy IP extraction, sliding-window rate limiter,
HS256 JWT auth & key rotation, JTI revocation, WS tickets, device attestation,
and telecom webhook HMAC verification.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import sys
import time
import types
from types import SimpleNamespace
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from api.core import auth, phone, rate_limit
from api.security import (
    _DEV_FALLBACK_KEY,
    _is_key_configured,
    require_api_key,
    require_telecom_webhook,
    verify_api_key_value,
    verify_telecom_webhook_signature,
)


def _make_fake_request(
    peer_ip: str | None, headers: dict[str, str] | None = None
) -> SimpleNamespace:
    client = SimpleNamespace(host=peer_ip) if peer_ip is not None else None
    norm_headers = {k.lower(): v for k, v in (headers or {}).items()}
    return SimpleNamespace(client=client, headers=norm_headers)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_webhook(secret: str, timestamp: str, body: bytes, prefix: str = "sha256=") -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("utf-8") + body,
        hashlib.sha256,
    ).hexdigest()
    return f"{prefix}{digest}"


# ── Phone Normalization & TRAI Prefix Tests ───────────────────────────────────


def test_phone_normalize_indian_formats():
    assert phone.normalize_phone_e164("9876543210") == "+919876543210"
    assert phone.normalize_phone_e164("6000000001") == "+916000000001"
    assert phone.normalize_phone_e164("09876543210") == "+919876543210"
    assert phone.normalize_phone_e164("919876543210") == "+919876543210"
    assert phone.normalize_phone_e164("(+91) 98765-43210") == "+919876543210"
    assert phone.normalize_phone_e164("0091 98765 43210") == "+919876543210"
    assert phone.normalize_phone_e164("098765-43210") == "+919876543210"


def test_phone_normalize_international_formats():
    assert phone.normalize_phone_e164("+1 (415) 555-2671") == "+14155552671"
    assert phone.normalize_phone_e164("001-415-555-2671") == "+14155552671"
    assert phone.normalize_phone_e164("(415) 555-2671", default_country="US") == "+14155552671"
    assert phone.normalize_phone_e164("1-415-555-2671", default_country="US") == "+14155552671"


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "   ",
        "not-a-phone",
        "5876543210",
        "1234567890",
        "05876543210",
        "915876543210",
        "+0919876543210",
        "+123456",
        "+1234567890123456",
        "91+9876543210",
        "00012345678",
    ],
)
def test_phone_normalize_invalid_raises(bad_input):
    with pytest.raises(ValueError):
        phone.normalize_phone_e164(bad_input)
    assert phone.try_normalize_phone_e164(bad_input) is None


def test_phone_try_normalize_and_mask():
    assert phone.try_normalize_phone_e164("98765 43210") == "+919876543210"
    assert phone.mask_phone("+919876543210") == "*********3210"
    assert phone.mask_phone("1234") == "****"
    assert phone.mask_phone("") == "****"


def test_phone_trai_bfsi_prefixes():
    assert phone.is_trai_bfsi_prefix("+911408123456") is True
    assert phone.is_trai_bfsi_prefix("+911600123456") is True
    assert phone.is_trai_bfsi_prefix("+911601234567") is True
    assert phone.is_trai_bfsi_prefix("0091-1600-123456") is True
    assert phone.is_trai_bfsi_prefix("911408123456") is True
    assert phone.is_trai_bfsi_prefix("1408123456") is True
    assert phone.is_trai_bfsi_prefix("1600123456") is True

    assert phone.is_trai_bfsi_prefix("+919876543210") is False
    assert phone.is_trai_bfsi_prefix("+14085551234") is False
    assert phone.is_trai_bfsi_prefix("9876543210") is False
    assert phone.is_trai_bfsi_prefix("140") is False
    assert phone.is_trai_bfsi_prefix("invalid") is False


# ── Trusted-Proxy IP Extraction & Rate Limiter Tests ──────────────────────────


def test_extract_client_ip_rejects_spoofed_headers_from_untrusted_peer(monkeypatch):
    monkeypatch.setenv("HAHLOU_TRUSTED_PROXY_CIDRS", "10.0.0.0/8,172.16.0.0/12")
    req = _make_fake_request(
        "203.0.113.99",
        headers={
            "X-Forwarded-For": "198.51.100.1",
            "CF-Connecting-IP": "198.51.100.2",
        },
    )
    assert rate_limit.extract_client_ip(req) == "203.0.113.99"


def test_extract_client_ip_accepts_trusted_proxy_headers(monkeypatch):
    monkeypatch.setenv("HAHLOU_TRUSTED_PROXY_CIDRS", "10.0.0.0/8,172.16.0.0/12")

    req_xff = _make_fake_request(
        "10.1.2.3",
        headers={"X-Forwarded-For": "10.0.0.9, 198.51.100.25, 172.16.0.4"},
    )
    assert rate_limit.extract_client_ip(req_xff) == "198.51.100.25"

    req_cf = _make_fake_request(
        "::ffff:10.1.2.3",
        headers={
            "CF-Connecting-IP": "198.51.100.77",
            "X-Forwarded-For": "198.51.100.25",
        },
    )
    assert rate_limit.extract_client_ip(req_cf) == "198.51.100.77"

    req_missing_client = _make_fake_request(None)
    assert rate_limit.extract_client_ip(req_missing_client) == "unknown"


def test_sliding_window_rate_limiter_allow_deny_slide_and_reset(monkeypatch):
    fake_now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: fake_now[0])

    limiter = rate_limit.SlidingWindowRateLimiter(max_keys=3)

    async def scenario():
        r1 = await limiter.check("ip:1.1.1.1", max_calls=2, window_s=10.0)
        assert r1 == rate_limit.RateLimitResult(
            allowed=True, limit=2, remaining=1, reset_after_s=10
        )
        r2 = await limiter.check("ip:1.1.1.1", max_calls=2, window_s=10.0)
        assert r2.allowed is True
        assert r2.remaining == 0

        r3 = await limiter.check("ip:1.1.1.1", max_calls=2, window_s=10.0)
        assert r3.allowed is False
        assert r3.remaining == 0
        assert r3.reset_after_s == 10

        with pytest.raises(HTTPException) as exc_info:
            await limiter.enforce("ip:1.1.1.1", max_calls=2, window_s=10.0)
        assert exc_info.value.status_code == 429
        assert exc_info.value.headers["Retry-After"] == "10"

        # Advance past window -> quota opens again
        fake_now[0] = 110.5
        r4 = await limiter.check("ip:1.1.1.1", max_calls=2, window_s=10.0)
        assert r4.allowed is True
        assert r4.remaining == 1

        # Bounded keys check
        await limiter.check("k1", 5, 10.0)
        await limiter.check("k2", 5, 10.0)
        await limiter.check("k3", 5, 10.0)
        await limiter.check("k4", 5, 10.0)
        assert len(limiter.backend._buckets) <= 3  # type: ignore[attr-defined]

        await limiter.reset()
        assert len(limiter.backend._buckets) == 0  # type: ignore[attr-defined]

    asyncio.run(scenario())


def test_redis_url_falls_back_gracefully_when_redis_missing(monkeypatch, caplog):
    monkeypatch.setenv("HAHLOU_REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setitem(sys.modules, "redis.asyncio", None)

    with caplog.at_level(logging.WARNING):
        limiter = rate_limit.get_rate_limiter()

    assert isinstance(limiter.backend, rate_limit.InMemorySlidingWindowBackend)
    assert any("falling back to in-memory" in rec.message for rec in caplog.records)

    # Reset singleton for clean state
    monkeypatch.delenv("HAHLOU_REDIS_URL", raising=False)
    rate_limit.get_rate_limiter()


def test_redis_backend_uses_eval_and_falls_back_on_error(monkeypatch):
    class FakeRedisClient:
        def __init__(self):
            self.fail = False

        async def eval(self, script, numkeys, key, now_ms, window_ms, max_calls, member):
            if self.fail:
                raise ConnectionError("redis down")
            return [1, max_calls - 1, 5000]

        async def scan_iter(self, match=None):
            if False:
                yield b""

        async def delete(self, *keys):
            return 0

    fake_client = FakeRedisClient()
    fake_redis_async = types.ModuleType("redis.asyncio")
    fake_redis_async.from_url = lambda url, decode_responses=False: fake_client  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "redis", types.ModuleType("redis"))
    monkeypatch.setitem(sys.modules, "redis.asyncio", fake_redis_async)

    backend = rate_limit.RedisSlidingWindowBackend("redis://localhost:6379/0")

    async def scenario():
        res_ok = await backend.check("bucket", 5, 10.0)
        assert res_ok.allowed is True
        assert res_ok.remaining == 4

        fake_client.fail = True
        res_fallback = await backend.check("bucket", 5, 10.0)
        assert res_fallback.allowed is True
        assert res_fallback.remaining == 4

    asyncio.run(scenario())


def test_stream_connection_tracker():
    tracker = rate_limit.StreamConnectionTracker()

    async def scenario():
        assert tracker.active_count("user:1") == 0
        assert await tracker.acquire("user:1", 2) is True
        assert await tracker.acquire("user:1", 2) is True
        assert await tracker.acquire("user:1", 2) is False
        assert tracker.active_count("user:1") == 2

        await tracker.release("user:1")
        assert tracker.active_count("user:1") == 1
        assert await tracker.acquire("user:1", 2) is True

        await tracker.release("user:1")
        await tracker.release("user:1")
        assert tracker.active_count("user:1") == 0

    asyncio.run(scenario())
    assert rate_limit.get_rate_limiter() is rate_limit.get_rate_limiter()
    assert rate_limit.get_stream_tracker() is rate_limit.get_stream_tracker()


# ── JWT, Rotation, Revocation, Refresh, WS Ticket, Attestation Tests ──────────


def test_jwt_issue_decode_and_tamper_checks(monkeypatch):
    monkeypatch.delenv("HAHLOU_ENV", raising=False)
    monkeypatch.setenv("HAHLOU_JWT_SECRET", "unit-test-secret-key-32bytes!!")
    auth.clear_revoked_jtis()

    uid = uuid4()
    did = uuid4()
    token = auth.create_access_token(
        user_id=uid,
        device_id=did,
        scopes=("user", "stream:write"),
        amr=("otp", "device"),
        ttl_s=300,
    )
    ctx = auth.decode_access_token(token)
    assert ctx.user_id == uid
    assert ctx.device_id == did
    assert ctx.scopes == ("user", "stream:write")
    assert ctx.amr == ("otp", "device")
    assert ctx.auth_method == "jwt"
    assert ctx.jti

    # Tampered signature rejected
    head, body, sig = token.split(".")
    bad_sig = sig[:-1] + ("A" if sig[-1] != "A" else "B")
    with pytest.raises(auth.InvalidTokenError):
        auth.decode_access_token(f"{head}.{body}.{bad_sig}")

    # alg=none rejected
    none_head = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    with pytest.raises(auth.InvalidTokenError):
        auth.decode_access_token(f"{none_head}.{body}.")

    # Wrong issuer / audience rejected
    bad_body = _b64url(
        json.dumps(
            {
                "iss": "other-api",
                "aud": "hahlou-mobile",
                "sub": str(uid),
                "jti": str(uuid4()),
                "iat": int(time.time()),
                "exp": int(time.time()) + 60,
            }
        ).encode("utf-8")
    )
    re_sig = _b64url(
        hmac.new(
            b"unit-test-secret-key-32bytes!!",
            f"{head}.{bad_body}".encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    with pytest.raises(auth.InvalidTokenError):
        auth.decode_access_token(f"{head}.{bad_body}.{re_sig}")


def test_jwt_expiry_and_kid_rotation(monkeypatch):
    monkeypatch.delenv("HAHLOU_ENV", raising=False)
    monkeypatch.delenv("HAHLOU_JWT_SECRET", raising=False)
    monkeypatch.setenv(
        "HAHLOU_JWT_KEYS_JSON",
        json.dumps({"k1": "old-secret-1", "k2": "new-secret-2"}),
    )
    monkeypatch.setenv("HAHLOU_JWT_ACTIVE_KID", "k1")

    uid = uuid4()
    token_k1 = auth.create_access_token(user_id=uid, ttl_s=300)
    header_k1 = json.loads(
        base64.urlsafe_b64decode(token_k1.split(".")[0] + "===").decode("utf-8")
    )
    assert header_k1["kid"] == "k1"

    # Rotate active key to k2 while keeping k1 for verification
    monkeypatch.setenv("HAHLOU_JWT_ACTIVE_KID", "k2")
    token_k2 = auth.create_access_token(user_id=uid, ttl_s=300)
    header_k2 = json.loads(
        base64.urlsafe_b64decode(token_k2.split(".")[0] + "===").decode("utf-8")
    )
    assert header_k2["kid"] == "k2"
    assert auth.decode_access_token(token_k1).user_id == uid
    assert auth.decode_access_token(token_k2).user_id == uid

    # Retire k1 -> token_k1 fails, token_k2 remains valid
    monkeypatch.setenv("HAHLOU_JWT_KEYS_JSON", json.dumps({"k2": "new-secret-2"}))
    with pytest.raises(auth.InvalidTokenError):
        auth.decode_access_token(token_k1)
    assert auth.decode_access_token(token_k2).user_id == uid

    # Expired token rejected
    expired_token = auth.create_access_token(user_id=uid, ttl_s=-5)
    with pytest.raises(auth.InvalidTokenError):
        auth.decode_access_token(expired_token)


def test_jwt_production_requires_non_dev_secret(monkeypatch):
    monkeypatch.setenv("HAHLOU_ENV", "production")
    monkeypatch.delenv("HAHLOU_JWT_KEYS_JSON", raising=False)
    monkeypatch.delenv("HAHLOU_JWT_SECRET", raising=False)

    with pytest.raises(HTTPException) as exc1:
        auth.validate_jwt_config()
    assert exc1.value.status_code == 503

    with pytest.raises(HTTPException) as exc2:
        auth.create_access_token(uuid4())
    assert exc2.value.status_code == 503

    monkeypatch.setenv("HAHLOU_JWT_SECRET", auth._DEV_JWT_SECRET)
    with pytest.raises(HTTPException) as exc3:
        auth.decode_access_token("a.b.c")
    assert exc3.value.status_code == 503

    monkeypatch.setenv("HAHLOU_JWT_SECRET", "real-production-secret-value")
    tok = auth.create_access_token(uuid4())
    assert auth.decode_access_token(tok) is not None


def test_jti_revocation_and_ttl_expiry(monkeypatch):
    auth.clear_revoked_jtis()
    fake_mono = [500.0]
    monkeypatch.setattr(time, "monotonic", lambda: fake_mono[0])

    uid = uuid4()
    tok = auth.create_access_token(uid, ttl_s=300)
    ctx = auth.decode_access_token(tok)
    assert auth.is_jti_revoked(ctx.jti) is False

    auth.revoke_jti(ctx.jti, ttl_s=60.0)
    assert auth.is_jti_revoked(ctx.jti) is True
    with pytest.raises(auth.InvalidTokenError):
        auth.decode_access_token(tok)

    fake_mono[0] = 561.0
    assert auth.is_jti_revoked(ctx.jti) is False


def test_refresh_token_and_ws_tickets(monkeypatch):
    auth.clear_ws_tickets()
    fake_mono = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: fake_mono[0])

    raw1, digest1 = auth.generate_refresh_token()
    raw2, digest2 = auth.generate_refresh_token()
    assert raw1 != raw2
    assert len(raw1) >= 43
    assert len(digest1) == 64
    assert digest1 == auth.hash_token(raw1)
    assert digest1 != digest2

    uid = uuid4()
    did = uuid4()
    ticket = auth.create_ws_ticket(
        user_id=uid, device_id=did, auth_method="jwt", scopes=("stream:read",), ttl_s=30.0
    )
    data = auth.consume_ws_ticket(ticket)
    assert data == auth.WsTicketData(
        user_id=uid, device_id=did, auth_method="jwt", scopes=("stream:read",)
    )
    # Single-use: second consume returns None
    assert auth.consume_ws_ticket(ticket) is None

    # Expired ticket returns None
    expired_ticket = auth.create_ws_ticket(user_id=uid, ttl_s=30.0)
    fake_mono[0] = 1031.0
    assert auth.consume_ws_ticket(expired_ticket) is None


def test_device_attestation_dev_vs_strict(monkeypatch):
    auth.set_attestation_verifier(None)
    monkeypatch.delenv("HAHLOU_ENV", raising=False)
    monkeypatch.delenv("HAHLOU_ATTESTATION_STRICT", raising=False)

    # Dev allows explicit non-empty test/dev tokens
    res_dev = auth.verify_device_attestation("android", "dev-play-integrity-token")
    assert res_dev.verified is True
    assert res_dev.platform == "android"
    assert res_dev.device_key_id is not None

    # Missing token fails even in dev
    assert auth.verify_device_attestation("ios", None).verified is False
    assert auth.verify_device_attestation("ios", "   ").verified is False
    assert auth.verify_device_attestation("desktop", "dev-token").verified is False

    # Strict rejects dev tokens and unverified payloads without verifier hook
    assert auth.verify_device_attestation("android", "dev-token", strict=True).verified is False
    fake_jws = (
        _b64url(b'{"alg":"RS256"}')
        + "."
        + _b64url(b'{"deviceIntegrity":{"deviceRecognitionVerdict":["MEETS_DEVICE_INTEGRITY"]},"nonce":"n1"}')
        + "."
        + _b64url(b"sig")
    )
    no_hook = auth.verify_device_attestation("android", fake_jws, nonce="n1", strict=True)
    assert no_hook.verified is False
    assert no_hook.verdict == "attestation_verifier_not_configured"

    # Custom verifier hook succeeds in strict mode
    def mock_verifier(platform: str, token: str, nonce: str | None) -> auth.AttestationResult:
        return auth.AttestationResult(
            verified=(nonce == "n1"),
            platform=platform,
            verdict="MEETS_STRONG_INTEGRITY" if nonce == "n1" else "NONCE_MISMATCH",
            device_key_id="attest-key-42",
        )

    auth.set_attestation_verifier(mock_verifier)
    try:
        ok = auth.verify_device_attestation("android", fake_jws, nonce="n1", strict=True)
        assert ok.verified is True
        assert ok.verdict == "MEETS_STRONG_INTEGRITY"
        assert ok.device_key_id == "attest-key-42"
    finally:
        auth.set_attestation_verifier(None)


def test_fastapi_jwt_dependencies(monkeypatch):
    monkeypatch.delenv("HAHLOU_ENV", raising=False)
    monkeypatch.setenv("HAHLOU_JWT_SECRET", "fastapi-dep-secret-32chars-min")

    app = FastAPI()

    @app.get("/me")
    async def me(ctx: auth.AuthContext = Depends(auth.get_current_user)):
        return {"user_id": str(ctx.user_id), "scopes": list(ctx.scopes)}

    @app.get("/opt")
    async def opt(ctx: auth.AuthContext | None = Depends(auth.get_optional_user)):
        return {"user_id": str(ctx.user_id) if ctx else None}

    @app.get("/admin")
    async def admin(ctx: auth.AuthContext = Depends(auth.require_scopes("admin"))):
        return {"user_id": str(ctx.user_id)}

    client = TestClient(app)
    uid = uuid4()
    tok = auth.create_access_token(uid, scopes=("user",))

    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer bad.tok.en"}).status_code == 401
    resp_ok = client.get("/me", headers={"Authorization": f"Bearer {tok}"})
    assert resp_ok.status_code == 200
    assert resp_ok.json() == {"user_id": str(uid), "scopes": ["user"]}

    assert client.get("/opt").json() == {"user_id": None}
    assert client.get("/opt", headers={"Authorization": f"Bearer {tok}"}).json() == {
        "user_id": str(uid)
    }
    assert client.get("/opt", headers={"Authorization": "Bearer bad.tok.en"}).status_code == 401

    assert client.get("/admin", headers={"Authorization": f"Bearer {tok}"}).status_code == 403

    monkeypatch.setenv("HAHLOU_ENV", "production")
    monkeypatch.delenv("HAHLOU_JWT_SECRET", raising=False)
    assert client.get("/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 503


# ── Telecom Webhook HMAC & Replay + v1 Security Backward Compat Tests ─────────


def test_telecom_webhook_signature_and_replay_window(monkeypatch):
    monkeypatch.delenv("HAHLOU_ENV", raising=False)
    monkeypatch.setenv("HAHLOU_TELECOM_WEBHOOK_SECRET", "telecom-secret-123")
    monkeypatch.setenv("HAHLOU_TELECOM_ALLOWED_IPS", "198.51.100.0/24")

    body = b'{"call_sid":"CA123","caller":"+919876543210"}'
    ts = str(int(time.time()))
    sig_prefixed = _sign_webhook("telecom-secret-123", ts, body, prefix="sha256=")
    sig_raw = _sign_webhook("telecom-secret-123", ts, body, prefix="")

    # Both sha256= prefixed and bare hex accepted
    verify_telecom_webhook_signature(body, sig_prefixed, ts, "198.51.100.42")
    verify_telecom_webhook_signature(body, sig_raw, ts, "198.51.100.42")

    # Disallowed IP rejected with 403
    with pytest.raises(HTTPException) as exc_ip:
        verify_telecom_webhook_signature(body, sig_prefixed, ts, "203.0.113.5")
    assert exc_ip.value.status_code == 403

    # Missing / stale / future timestamp rejected with 401
    with pytest.raises(HTTPException) as exc_missing_ts:
        verify_telecom_webhook_signature(body, sig_prefixed, None, "198.51.100.42")
    assert exc_missing_ts.value.status_code == 401

    stale_ts = str(int(time.time()) - 120)
    stale_sig = _sign_webhook("telecom-secret-123", stale_ts, body)
    with pytest.raises(HTTPException) as exc_stale:
        verify_telecom_webhook_signature(body, stale_sig, stale_ts, "198.51.100.42")
    assert exc_stale.value.status_code == 401

    # Tampered body / invalid signature rejected with 403
    with pytest.raises(HTTPException) as exc_sig:
        verify_telecom_webhook_signature(b'{"tampered":true}', sig_prefixed, ts, "198.51.100.42")
    assert exc_sig.value.status_code == 403

    # Prod without secret raises 503
    monkeypatch.setenv("HAHLOU_ENV", "production")
    monkeypatch.delenv("HAHLOU_TELECOM_WEBHOOK_SECRET", raising=False)
    with pytest.raises(HTTPException) as exc_prod:
        verify_telecom_webhook_signature(body, sig_prefixed, ts, "198.51.100.42")
    assert exc_prod.value.status_code == 503


def test_require_telecom_webhook_fastapi_dependency(monkeypatch):
    monkeypatch.delenv("HAHLOU_ENV", raising=False)
    monkeypatch.setenv("HAHLOU_TELECOM_WEBHOOK_SECRET", "webhook-dep-secret")
    monkeypatch.setenv("HAHLOU_TRUSTED_PROXY_CIDRS", "10.0.0.0/8")
    monkeypatch.setenv("HAHLOU_TELECOM_ALLOWED_IPS", "198.51.100.0/24")

    app = FastAPI()

    @app.post("/webhook")
    async def webhook(raw_body: bytes = Depends(require_telecom_webhook)):
        return {"bytes": len(raw_body)}

    payload = b'{"event":"call.started"}'
    ts = str(int(time.time()))
    sig = _sign_webhook("webhook-dep-secret", ts, payload)

    # Trusted proxy (10.0.0.2) forwarding allowed telecom IP (198.51.100.42) succeeds
    trusted_client = TestClient(app, client=("10.0.0.2", 50000))
    resp_ok = trusted_client.post(
        "/webhook",
        content=payload,
        headers={
            "X-Timestamp": ts,
            "X-Signature": sig,
            "X-Forwarded-For": "198.51.100.42",
        },
    )
    assert resp_ok.status_code == 200
    assert resp_ok.json() == {"bytes": len(payload)}

    # Untrusted peer spoofing X-Forwarded-For to allowed IP is rejected with 403
    untrusted_client = TestClient(app, client=("203.0.113.99", 50000))
    resp_spoofed = untrusted_client.post(
        "/webhook",
        content=payload,
        headers={
            "X-Timestamp": ts,
            "X-Signature": sig,
            "X-Forwarded-For": "198.51.100.42",
        },
    )
    assert resp_spoofed.status_code == 403

    # Missing signature rejected with 401
    resp_missing = trusted_client.post(
        "/webhook",
        content=payload,
        headers={"X-Timestamp": ts, "X-Forwarded-For": "198.51.100.42"},
    )
    assert resp_missing.status_code == 401


def test_v1_security_exports_preserved():
    assert isinstance(_DEV_FALLBACK_KEY, str)
    assert callable(require_api_key)
    assert callable(verify_api_key_value)
    assert callable(_is_key_configured)
