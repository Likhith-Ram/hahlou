"""
api/security.py — API-key authentication dependency for Hahlou.

All protected endpoints declare:

    Depends(require_api_key)

The key is read once at import time from the HAHLOU_API_KEY environment
variable.  If the variable is absent the server starts but every protected
request is rejected with HTTP 403, making misconfiguration immediately
visible rather than silently insecure.

Constant-time comparison (hmac.compare_digest) prevents timing-oracle
attacks that could allow brute-force key discovery.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import os
import time
from typing import Optional

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from api.core.rate_limit import extract_client_ip

_DEV_FALLBACK_KEY = "dev-key-change-me"
_IS_PRODUCTION: bool = os.getenv("HAHLOU_ENV", "development").lower() == "production"

# ── Read key at import time — never log this value ────────────────────────
_API_KEY: str = (
    os.getenv("HAHLOU_API_KEY")
    or os.getenv("NEXT_PUBLIC_API_KEY")
    or ("" if _IS_PRODUCTION else _DEV_FALLBACK_KEY)
)

# FastAPI security scheme — clients send the key as an HTTP header:
#   X-API-Key: <value>
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _is_key_configured() -> bool:
    if not _API_KEY:
        return False
    if _IS_PRODUCTION and hmac.compare_digest(_API_KEY, _DEV_FALLBACK_KEY):
        return False
    return True


async def verify_api_key_value(api_key: Optional[str]) -> bool:
    """Validate an API key string using constant-time comparison."""
    if not api_key or not _is_key_configured():
        return False
    return hmac.compare_digest(api_key, _API_KEY)


async def require_api_key(api_key: Optional[str] = Security(_api_key_header)) -> None:
    """
    FastAPI dependency that enforces API-key authentication.

    Raises HTTP 503 when running in production without a real configured key.
    Raises HTTP 401 when no key is provided.
    Raises HTTP 403 when the key is present but wrong.
    Uses constant-time comparison to resist timing attacks.
    """
    if not _is_key_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server API key is not configured for production.",
        )

    if api_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header.",
            headers={"WWW-Authenticate": "ApiKey"},
        )

    # hmac.compare_digest is constant-time — immune to timing side-channels.
    if not hmac.compare_digest(api_key, _API_KEY):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API key.",
        )


# ── Telecom Webhook HMAC + Replay + IP Allowlist Verification ────────────────
_DEV_TELECOM_WEBHOOK_SECRET = "dev-telecom-webhook-secret-change-me"
_TELECOM_REPLAY_WINDOW_S = 60.0


def _is_telecom_ip_allowed(client_ip: str, allowed_cidrs_raw: str) -> bool:
    raw_text = (client_ip or "").strip()
    if raw_text.startswith("[") and raw_text.endswith("]"):
        raw_text = raw_text[1:-1].strip()
    try:
        client_addr = ipaddress.ip_address(raw_text)
    except ValueError:
        return False
    if isinstance(client_addr, ipaddress.IPv6Address) and client_addr.ipv4_mapped is not None:
        client_addr = client_addr.ipv4_mapped

    networks = []
    for entry in allowed_cidrs_raw.split(","):
        token = entry.strip()
        if not token:
            continue
        try:
            networks.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            continue
    if not networks:
        return False
    return any(client_addr.version == net.version and client_addr in net for net in networks)


def _resolve_telecom_webhook_secret() -> str:
    is_prod = os.getenv("HAHLOU_ENV", "development").lower() == "production"
    secret = os.getenv("HAHLOU_TELECOM_WEBHOOK_SECRET", "").strip()
    if not secret:
        if is_prod:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Telecom webhook secret is not configured for production.",
            )
        return _DEV_TELECOM_WEBHOOK_SECRET

    if is_prod and (
        hmac.compare_digest(secret, _DEV_TELECOM_WEBHOOK_SECRET)
        or hmac.compare_digest(secret, _DEV_FALLBACK_KEY)
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telecom webhook secret must not use dev default in production.",
        )
    return secret


def verify_telecom_webhook_signature(
    raw_body: bytes,
    signature: Optional[str],
    timestamp: Optional[str],
    client_ip: str,
) -> None:
    """
    Validate telecom provider webhook IP allowlist, replay window, and HMAC-SHA256.

    - Checks ``HAHLOU_TELECOM_ALLOWED_IPS`` (comma-separated CIDRs) if configured.
    - Checks ``HAHLOU_TELECOM_WEBHOOK_SECRET`` (dev fallback in non-prod; 503 in prod).
    - Validates ``X-Timestamp`` unix epoch seconds within +/-60s replay window.
    - Verifies HMAC-SHA256 hex (optional ``sha256=`` prefix) over
      ``f"{timestamp}.".encode() + raw_body`` via ``hmac.compare_digest``.
    """
    allowed_ips = os.getenv("HAHLOU_TELECOM_ALLOWED_IPS", "").strip()
    if allowed_ips and not _is_telecom_ip_allowed(client_ip, allowed_ips):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Source IP is not authorized for telecom webhooks.",
        )

    secret = _resolve_telecom_webhook_secret()

    if timestamp is None or not timestamp.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Timestamp header.",
        )
    ts_str = timestamp.strip()
    try:
        ts_val = float(ts_str)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid X-Timestamp header.",
        ) from exc
    if not math.isfinite(ts_val):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid X-Timestamp header.",
        )
    if abs(time.time() - ts_val) > _TELECOM_REPLAY_WINDOW_S:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Webhook timestamp is outside the 60s replay window.",
        )

    if signature is None or not signature.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing webhook signature header.",
        )
    sig_clean = signature.strip()
    if sig_clean.lower().startswith("sha256="):
        sig_hex = sig_clean[7:].strip().lower()
    else:
        sig_hex = sig_clean.lower()

    signed_payload = f"{ts_str}.".encode("utf-8") + raw_body
    expected_hex = hmac.new(
        secret.encode("utf-8"), signed_payload, hashlib.sha256
    ).hexdigest().lower()
    if not hmac.compare_digest(sig_hex, expected_hex):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid telecom webhook signature.",
        )


async def require_telecom_webhook(request: Request) -> bytes:
    """
    FastAPI dependency verifying telecom webhook authenticity and returning raw body bytes.
    """
    raw_body = await request.body()
    client_ip = extract_client_ip(request)
    timestamp = (
        request.headers.get("x-timestamp")
        or request.headers.get("x-webhook-timestamp")
    )
    signature = (
        request.headers.get("x-signature")
        or request.headers.get("x-webhook-signature")
        or request.headers.get("x-hahlou-signature")
    )
    verify_telecom_webhook_signature(
        raw_body=raw_body,
        signature=signature,
        timestamp=timestamp,
        client_ip=client_ip,
    )
    return raw_body
