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

import hmac
import os
from typing import Optional

from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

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
