"""
api/core/auth.py — Stdlib RFC 7519 HS256 JWT auth, key rotation, JTI revocation,
refresh token hashing, single-use WebSocket tickets, and device attestation.
"""

from __future__ import annotations

import base64
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from typing import Any, Callable, Optional, Sequence
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

_JWT_ISSUER = "hahlou-api"
_JWT_AUDIENCE = "hahlou-mobile"
_DEFAULT_KID = "v2-default"
_DEV_JWT_SECRET = "dev-jwt-secret-change-me"
_LEGACY_DEV_SECRET = "dev-key-change-me"
_DEFAULT_ACCESS_TTL_S = 900
_DEFAULT_WS_TICKET_TTL_S = 30.0
_MAX_REVOKED_JTIS = 100_000
_MAX_WS_TICKETS = 20_000

_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_bearer_scheme = HTTPBearer(auto_error=False)


class InvalidTokenError(HTTPException, ValueError):
    """Raised when an access token fails cryptographic or claim validation."""

    def __init__(self, detail: str = "Invalid or expired access token.") -> None:
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )


@dataclass(frozen=True)
class AuthContext:
    """Authenticated caller context extracted from a verified JWT."""

    user_id: UUID
    device_id: Optional[UUID]
    jti: str
    scopes: tuple[str, ...]
    amr: tuple[str, ...]
    auth_method: str = "jwt"


@dataclass(frozen=True)
class WsTicketData:
    """Single-use WebSocket authentication ticket payload."""

    user_id: Optional[UUID]
    device_id: Optional[UUID]
    auth_method: str
    scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class AttestationResult:
    """Result of Android Play Integrity / iOS App Attest verification."""

    verified: bool
    platform: str
    verdict: str
    device_key_id: Optional[str] = None


AttestationVerifier = Callable[[str, str, Optional[str]], AttestationResult]


def _is_production() -> bool:
    return os.getenv("HAHLOU_ENV", "development").lower() == "production"


def _is_insecure_dev_secret(secret: str) -> bool:
    if not secret:
        return True
    return hmac.compare_digest(secret, _DEV_JWT_SECRET) or hmac.compare_digest(
        secret, _LEGACY_DEV_SECRET
    )


def _resolve_jwt_keys() -> tuple[dict[str, str], str]:
    """
    Resolve configured JWT signing keys and active ``kid``.

    Supports ``HAHLOU_JWT_KEYS_JSON`` (JSON mapping of ``kid -> secret``) for
    zero-downtime key rotation, or ``HAHLOU_JWT_SECRET`` under ``kid="v2-default"``.
    Raises HTTP 503 in production when secrets are missing or equal dev defaults.
    """
    is_prod = _is_production()
    keys_json = os.getenv("HAHLOU_JWT_KEYS_JSON", "").strip()
    single_secret = os.getenv("HAHLOU_JWT_SECRET", "").strip()
    active_kid_env = os.getenv("HAHLOU_JWT_ACTIVE_KID", "").strip()

    if keys_json:
        try:
            parsed = json.loads(keys_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Invalid HAHLOU_JWT_KEYS_JSON configuration.",
            ) from exc

        if not isinstance(parsed, dict) or not parsed:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="HAHLOU_JWT_KEYS_JSON must be a non-empty JSON object.",
            )

        keys: dict[str, str] = {}
        for k, v in parsed.items():
            if (
                not isinstance(k, str)
                or not k.strip()
                or not isinstance(v, str)
                or not v.strip()
            ):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Invalid kid or secret entry in HAHLOU_JWT_KEYS_JSON.",
                )
            if is_prod and _is_insecure_dev_secret(v):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Production JWT keys must not use dev defaults.",
                )
            keys[k] = v

        if active_kid_env:
            if active_kid_env not in keys:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Configured HAHLOU_JWT_ACTIVE_KID is missing from key set.",
                )
            active_kid = active_kid_env
        else:
            active_kid = list(keys.keys())[-1]
        return keys, active_kid

    if not single_secret:
        if is_prod:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Server JWT secret is not configured for production.",
            )
        return {_DEFAULT_KID: _DEV_JWT_SECRET}, _DEFAULT_KID

    if is_prod and _is_insecure_dev_secret(single_secret):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server JWT secret must not use dev default in production.",
        )

    return {_DEFAULT_KID: single_secret}, _DEFAULT_KID


def validate_jwt_config() -> None:
    """Validate JWT key configuration at startup (raises HTTP 503 in prod if invalid)."""
    _resolve_jwt_keys()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    if not segment or not _B64URL_RE.fullmatch(segment):
        raise InvalidTokenError("Malformed base64url segment in token.")
    padded = segment + ("=" * (-len(segment) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise InvalidTokenError("Failed to decode base64url token segment.") from exc
    # Reject non-zero trailing padding bits (RFC 4648 §3.5 / JWT malleability guard).
    if _b64url_encode(raw) != segment:
        raise InvalidTokenError("Non-canonical base64url segment in token.")
    return raw


def _json_compact(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode("utf-8")


# ── In-memory bounded JTI revocation list ─────────────────────────────────────
_revoked_jtis: OrderedDict[str, float] = OrderedDict()
_jti_lock = threading.Lock()


def _prune_revoked_jtis_locked(now: float) -> None:
    expired = [jti for jti, exp_at in _revoked_jtis.items() if now >= exp_at]
    for jti in expired:
        del _revoked_jtis[jti]
    while len(_revoked_jtis) >= _MAX_REVOKED_JTIS:
        _revoked_jtis.popitem(last=False)


def revoke_jti(jti: str, ttl_s: float = 900.0) -> None:
    """Revoke a JWT ``jti`` until its remaining TTL expires."""
    if not jti or not isinstance(jti, str) or ttl_s <= 0:
        return
    now = time.monotonic()
    with _jti_lock:
        if len(_revoked_jtis) >= _MAX_REVOKED_JTIS:
            _prune_revoked_jtis_locked(now)
        _revoked_jtis[jti] = now + float(ttl_s)
        _revoked_jtis.move_to_end(jti)


def is_jti_revoked(jti: str) -> bool:
    """Return True if ``jti`` is present in the revocation list and unexpired."""
    if not jti or not isinstance(jti, str):
        return False
    now = time.monotonic()
    with _jti_lock:
        exp_at = _revoked_jtis.get(jti)
        if exp_at is None:
            return False
        if now >= exp_at:
            del _revoked_jtis[jti]
            return False
        return True


def clear_revoked_jtis() -> None:
    """Clear all entries in the JTI revocation store (primarily for tests)."""
    with _jti_lock:
        _revoked_jtis.clear()


# ── JWT signing & verification ────────────────────────────────────────────────

def create_access_token(
    user_id: UUID,
    device_id: Optional[UUID] = None,
    scopes: Sequence[str] = ("user",),
    amr: Sequence[str] = ("otp",),
    ttl_s: Optional[int] = None,
    kid: Optional[str] = None,
) -> str:
    """Sign and return an HS256 JWT access token for the given user/device."""
    keys, default_kid = _resolve_jwt_keys()
    signing_kid = default_kid if kid is None else kid
    if signing_kid not in keys:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unknown JWT signing key id: {signing_kid}",
        )

    user_uuid = user_id if isinstance(user_id, UUID) else UUID(str(user_id))
    device_uuid = (
        (device_id if isinstance(device_id, UUID) else UUID(str(device_id)))
        if device_id is not None
        else None
    )

    if ttl_s is None:
        effective_ttl = int(
            os.getenv("HAHLOU_JWT_ACCESS_TTL_S", str(_DEFAULT_ACCESS_TTL_S))
        )
    else:
        effective_ttl = int(ttl_s)

    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT", "kid": signing_kid}
    payload: dict[str, Any] = {
        "iss": _JWT_ISSUER,
        "aud": _JWT_AUDIENCE,
        "sub": str(user_uuid),
        "did": str(device_uuid) if device_uuid is not None else None,
        "jti": str(uuid4()),
        "amr": [str(item) for item in amr if str(item).strip()],
        "scope": " ".join(str(item) for item in scopes if str(item).strip()),
        "iat": now,
        "exp": now + effective_ttl,
    }

    header_b64 = _b64url_encode(_json_compact(header))
    payload_b64 = _b64url_encode(_json_compact(payload))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(
        keys[signing_kid].encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def _is_numeric_claim(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(
        float(value)
    )


def decode_access_token(token: str) -> AuthContext:
    """
    Verify an HS256 JWT access token and return the extracted AuthContext.

    Validates key configuration, HS256 algorithm, key identifier (``kid``),
    constant-time HMAC-SHA256 signature, issuer, audience, expiry, UUID claims,
    and JTI revocation status.
    """
    keys, active_kid = _resolve_jwt_keys()

    if not isinstance(token, str) or token.count(".") != 2:
        raise InvalidTokenError("Malformed JWT structure.")

    header_b64, payload_b64, sig_b64 = token.split(".")
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
    except InvalidTokenError:
        raise
    except Exception as exc:
        raise InvalidTokenError("Invalid JWT header encoding.") from exc

    if not isinstance(header, dict):
        raise InvalidTokenError("JWT header must be a JSON object.")
    if header.get("alg") != "HS256":
        raise InvalidTokenError("Unsupported JWT signing algorithm.")
    if "typ" in header and str(header["typ"]).upper() != "JWT":
        raise InvalidTokenError("Unsupported JWT token type.")

    kid = header.get("kid")
    if kid is not None:
        if not isinstance(kid, str) or kid not in keys:
            raise InvalidTokenError("Unknown or rotated JWT key identifier.")
        secret = keys[kid]
    else:
        secret = keys[active_kid]

    actual_sig = _b64url_decode(sig_b64)
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise InvalidTokenError("Invalid JWT signature.")

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except InvalidTokenError:
        raise
    except Exception as exc:
        raise InvalidTokenError("Invalid JWT payload encoding.") from exc

    if not isinstance(payload, dict):
        raise InvalidTokenError("JWT payload must be a JSON object.")

    if payload.get("iss") != _JWT_ISSUER:
        raise InvalidTokenError("Invalid JWT issuer.")

    aud = payload.get("aud")
    if isinstance(aud, str):
        aud_valid = aud == _JWT_AUDIENCE
    elif isinstance(aud, list):
        aud_valid = _JWT_AUDIENCE in aud
    else:
        aud_valid = False
    if not aud_valid:
        raise InvalidTokenError("Invalid JWT audience.")

    now = time.time()
    exp = payload.get("exp")
    if (
        not isinstance(exp, (int, float))
        or isinstance(exp, bool)
        or not math.isfinite(float(exp))
    ):
        raise InvalidTokenError("Missing or invalid exp claim.")
    if now >= float(exp):
        raise InvalidTokenError("JWT access token has expired.")

    nbf = payload.get("nbf")
    if nbf is not None:
        if (
            not isinstance(nbf, (int, float))
            or isinstance(nbf, bool)
            or not math.isfinite(float(nbf))
        ):
            raise InvalidTokenError("Invalid nbf claim.")
        if now < float(nbf):
            raise InvalidTokenError("JWT access token is not yet valid.")

    iat = payload.get("iat")
    if iat is not None and not _is_numeric_claim(iat):
        raise InvalidTokenError("Invalid iat claim.")

    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        raise InvalidTokenError("Missing or invalid jti claim.")
    if is_jti_revoked(jti):
        raise InvalidTokenError("JWT access token has been revoked.")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise InvalidTokenError("Missing sub claim.")
    try:
        user_id = UUID(sub)
    except (ValueError, TypeError) as exc:
        raise InvalidTokenError("Invalid sub UUID claim.") from exc

    did_raw = payload.get("did")
    if did_raw is None or did_raw == "":
        device_id: Optional[UUID] = None
    else:
        try:
            device_id = UUID(str(did_raw))
        except (ValueError, TypeError) as exc:
            raise InvalidTokenError("Invalid did UUID claim.") from exc

    scope_raw = payload.get("scope", "")
    if isinstance(scope_raw, str):
        scopes = tuple(item for item in scope_raw.split() if item)
    elif isinstance(scope_raw, list):
        scopes = tuple(str(item) for item in scope_raw if str(item).strip())
    else:
        raise InvalidTokenError("Invalid scope claim.")

    amr_raw = payload.get("amr", ())
    if isinstance(amr_raw, list):
        amr = tuple(str(item) for item in amr_raw if str(item).strip())
    elif isinstance(amr_raw, str):
        amr = tuple(item for item in amr_raw.split() if item)
    else:
        raise InvalidTokenError("Invalid amr claim.")

    return AuthContext(
        user_id=user_id,
        device_id=device_id,
        jti=jti,
        scopes=scopes,
        amr=amr,
        auth_method="jwt",
    )


# ── Refresh token helpers ─────────────────────────────────────────────────────

def hash_token(raw_token: str) -> str:
    """Compute the SHA-256 hex digest of an opaque token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> tuple[str, str]:
    """Generate a 256-bit urlsafe refresh token and its SHA-256 hex digest."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_token(raw_token)


# ── Single-use WebSocket ticket store ─────────────────────────────────────────
_ws_tickets: OrderedDict[str, tuple[WsTicketData, float]] = OrderedDict()
_ws_ticket_lock = threading.Lock()


def _prune_ws_tickets_locked(now: float) -> None:
    expired = [t for t, (_, exp_at) in _ws_tickets.items() if now >= exp_at]
    for t in expired:
        del _ws_tickets[t]
    while len(_ws_tickets) >= _MAX_WS_TICKETS:
        _ws_tickets.popitem(last=False)


def create_ws_ticket(
    user_id: Optional[UUID] = None,
    device_id: Optional[UUID] = None,
    auth_method: str = "jwt",
    scopes: Sequence[str] = (),
    ttl_s: float = _DEFAULT_WS_TICKET_TTL_S,
) -> str:
    """Issue a bounded, short-lived, single-use WebSocket authentication ticket."""
    ticket = secrets.token_urlsafe(32)
    data = WsTicketData(
        user_id=user_id,
        device_id=device_id,
        auth_method=auth_method,
        scopes=tuple(str(s) for s in scopes if str(s).strip()),
    )
    now = time.monotonic()
    expires_at = now + max(0.0, float(ttl_s))
    with _ws_ticket_lock:
        if len(_ws_tickets) >= _MAX_WS_TICKETS:
            _prune_ws_tickets_locked(now)
        _ws_tickets[ticket] = (data, expires_at)
    return ticket


def consume_ws_ticket(ticket: str) -> Optional[WsTicketData]:
    """
    Atomically consume a WebSocket ticket and return its data if valid and unexpired.
    """
    if not ticket or not isinstance(ticket, str):
        return None
    now = time.monotonic()
    with _ws_ticket_lock:
        entry = _ws_tickets.pop(ticket, None)
    if entry is None:
        return None
    data, expires_at = entry
    if now >= expires_at:
        return None
    return data


def clear_ws_tickets() -> None:
    """Clear all pending WebSocket tickets (primarily for tests)."""
    with _ws_ticket_lock:
        _ws_tickets.clear()


# ── Device attestation interface ──────────────────────────────────────────────
_attestation_verifier: Optional[AttestationVerifier] = None


def set_attestation_verifier(verifier: Optional[AttestationVerifier]) -> None:
    """Register or clear a custom Play Integrity / App Attest verifier hook."""
    global _attestation_verifier
    _attestation_verifier = verifier


def get_attestation_verifier() -> Optional[AttestationVerifier]:
    """Return the registered custom attestation verifier hook, if any."""
    return _attestation_verifier


def _extract_json_attestation_meta(token: str) -> tuple[Optional[dict[str, Any]], bool]:
    """
    Attempt to inspect a JSON or compact JWS attestation payload without verifying crypto.
    Returns (parsed_claims_or_None, looks_structurally_valid).
    """
    if token.startswith("{"):
        try:
            obj = json.loads(token)
            if isinstance(obj, dict):
                return obj, True
        except Exception:
            return None, False

    parts = token.split(".")
    if len(parts) == 3 and all(_B64URL_RE.fullmatch(p) for p in parts):
        try:
            payload_raw = base64.urlsafe_b64decode(
                (parts[1] + ("=" * (-len(parts[1]) % 4))).encode("ascii")
            )
            obj = json.loads(payload_raw.decode("utf-8"))
            if isinstance(obj, dict):
                return obj, True
        except Exception:
            return None, False

    if len(parts) == 5 and all(_B64URL_RE.fullmatch(p) for p in parts):
        # Play Integrity encrypted JWE compact serialization (5 base64url parts)
        return None, True

    return None, False


def _looks_like_strict_payload(platform: str, token: str) -> tuple[bool, Optional[str]]:
    claims, structured = _extract_json_attestation_meta(token)
    if platform == "android":
        if not structured:
            return False, None
        if claims is not None:
            has_integrity = any(
                k in claims
                for k in ("deviceIntegrity", "appIntegrity", "requestDetails", "nonce")
            )
            if not has_integrity:
                return False, None
            key_id = claims.get("keyId") or claims.get("deviceKeyId")
            return True, str(key_id) if key_id else None
        return True, None

    if platform == "ios":
        if structured:
            if claims is not None:
                key_id = claims.get("keyId") or claims.get("deviceKeyId")
                has_attest = any(
                    k in claims for k in ("attestationObject", "assertion", "nonce")
                )
                return has_attest, str(key_id) if key_id else None
            return True, None
        # Raw base64 App Attest CBOR blob (>= 32 decoded bytes)
        try:
            padded = token + ("=" * (-len(token) % 4))
            raw = base64.b64decode(padded, validate=True)
            return len(raw) >= 32, None
        except Exception:
            return False, None

    return False, None


def verify_device_attestation(
    platform: str,
    token: Optional[str],
    nonce: Optional[str] = None,
    strict: Optional[bool] = None,
    verifier: Optional[AttestationVerifier] = None,
) -> AttestationResult:
    """
    Verify Android Play Integrity or iOS App Attest device attestation.

    In strict/production mode, requires a valid non-empty Play Integrity or App Attest
    payload verified via a custom verifier hook (rejecting dev bypass tokens).
    In non-strict/dev mode, explicit non-empty test/dev tokens are accepted cleanly.
    """
    platform_norm = (platform or "").strip().lower()
    if strict is None:
        strict_env = os.getenv("HAHLOU_ATTESTATION_STRICT", "").lower() in (
            "1",
            "true",
            "yes",
        )
        is_strict = _is_production() or strict_env
    else:
        is_strict = bool(strict)

    if platform_norm not in ("android", "ios"):
        return AttestationResult(
            verified=False,
            platform=platform_norm or "unknown",
            verdict="unsupported_platform",
            device_key_id=None,
        )

    if token is None or not isinstance(token, str) or not token.strip():
        return AttestationResult(
            verified=False,
            platform=platform_norm,
            verdict="missing_token",
            device_key_id=None,
        )
    tok = token.strip()

    active_verifier = verifier or _attestation_verifier
    if active_verifier is not None:
        return active_verifier(platform_norm, tok, nonce)

    claims, _ = _extract_json_attestation_meta(tok)
    if nonce is not None and claims is not None and "nonce" in claims:
        if not hmac.compare_digest(str(claims["nonce"]), str(nonce)):
            return AttestationResult(
                verified=False,
                platform=platform_norm,
                verdict="nonce_mismatch",
                device_key_id=None,
            )

    if not is_strict:
        dev_key_id = (
            str(claims.get("keyId") or claims.get("deviceKeyId"))
            if claims and (claims.get("keyId") or claims.get("deviceKeyId"))
            else f"dev-{hashlib.sha256(tok.encode('utf-8')).hexdigest()[:12]}"
        )
        return AttestationResult(
            verified=True,
            platform=platform_norm,
            verdict="dev_accepted",
            device_key_id=dev_key_id,
        )

    payload_ok, strict_key_id = _looks_like_strict_payload(platform_norm, tok)
    if not payload_ok:
        return AttestationResult(
            verified=False,
            platform=platform_norm,
            verdict="invalid_attestation_payload",
            device_key_id=None,
        )

    return AttestationResult(
        verified=False,
        platform=platform_norm,
        verdict="attestation_verifier_not_configured",
        device_key_id=strict_key_id,
    )


# ── FastAPI dependencies ──────────────────────────────────────────────────────

async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
) -> AuthContext:
    """
    FastAPI dependency enforcing JWT Bearer authentication.

    Raises HTTP 503 if production JWT keys are unconfigured, HTTP 401 when missing
    or invalid/expired/revoked.
    """
    _resolve_jwt_keys()

    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authorization scheme.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return decode_access_token(credentials.credentials)


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(_bearer_scheme),
) -> Optional[AuthContext]:
    """
    FastAPI dependency returning AuthContext if Bearer JWT is supplied, else None.
    """
    if credentials is None or not credentials.credentials:
        return None
    if credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authorization scheme.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return decode_access_token(credentials.credentials)


def require_scopes(*required_scopes: str):
    """Build a FastAPI dependency requiring all specified scopes in AuthContext."""

    async def _dependency(
        ctx: AuthContext = Depends(get_current_user),
    ) -> AuthContext:
        missing = [scope for scope in required_scopes if scope not in ctx.scopes]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required scope(s): {', '.join(missing)}",
            )
        return ctx

    return _dependency
