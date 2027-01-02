"""
api/services/otp_service.py — Cryptographic HMAC-SHA256 OTP lifecycle and verification.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import math
import os
import secrets
import threading
import time
from typing import Optional
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.phone import normalize_phone_e164
from api.core.rate_limit import get_rate_limiter
from api.models.models import ActionTriggered, OtpChallenge, OtpPurpose, SessionStatus
from api.repositories.auth_repository import AuthRepository
from api.repositories.telecom_repository import AuditEventRepository, TelephonySessionRepository
from api.services.sms_gateway import (
    SmsGateway,
    format_dlt_message,
    get_dlt_template,
    get_sms_gateway,
)

_DEV_OTP_SECRET = "dev-otp-secret-change-me"
_LEGACY_DEV_SECRET = "dev-key-change-me"
_DEFAULT_OTP_TTL_S = 300
_DEFAULT_RESEND_COOLDOWN_S = 30
_DEFAULT_MAX_ATTEMPTS = 5
_OTP_PHONE_MAX_CALLS = 3
_OTP_PHONE_WINDOW_S = 600.0
_OTP_IP_MAX_CALLS = 20
_OTP_IP_WINDOW_S = 3600.0
_MAX_MEMORY_OTP_ENTRIES = 10_000


_HTTP_422 = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _is_production() -> bool:
    return os.getenv("HAHLOU_ENV", "development").lower() == "production"


def _resolve_otp_secret() -> str:
    """Resolve the server-side HMAC key for OTP verification."""
    is_prod = _is_production()
    secret = os.getenv("HAHLOU_OTP_SECRET", "").strip()
    if not secret:
        if is_prod:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Server OTP secret is not configured for production.",
            )
        return _DEV_OTP_SECRET

    if is_prod and (
        hmac.compare_digest(secret, _DEV_OTP_SECRET)
        or hmac.compare_digest(secret, _LEGACY_DEV_SECRET)
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server OTP secret must not use dev default in production.",
        )
    return secret


def compute_otp_hmac(challenge_id: UUID, phone_e164: str, code: str) -> str:
    """Compute HMAC-SHA256(HAHLOU_OTP_SECRET, '{challenge_id}:{phone_e164}:{code}')."""
    secret = _resolve_otp_secret()
    payload = f"{challenge_id}:{phone_e164}:{code}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


@dataclass
class _MemoryOtpEntry:
    challenge_id: UUID
    purpose: OtpPurpose
    phone_e164: str
    code_hmac: str
    user_id: Optional[UUID]
    session_id: Optional[UUID]
    attempts: int
    resend_count: int
    delivery_status: str
    dlt_template_id: str
    provider_message_id: Optional[str]
    expires_at_mono: float
    last_sent_at_mono: float
    created_at_mono: float
    verified: bool = False


_memory_otp_store: OrderedDict[UUID, _MemoryOtpEntry] = OrderedDict()
_memory_lock = threading.Lock()


def _prune_memory_store_locked(now: float) -> None:
    expired = [
        cid for cid, entry in _memory_otp_store.items()
        if entry.verified or now >= entry.expires_at_mono
    ]
    for cid in expired:
        del _memory_otp_store[cid]
    while len(_memory_otp_store) >= _MAX_MEMORY_OTP_ENTRIES:
        _memory_otp_store.popitem(last=False)


def _find_latest_memory_active_locked(
    phone_e164: str,
    purpose: OtpPurpose,
    now: float,
) -> Optional[_MemoryOtpEntry]:
    for entry in reversed(_memory_otp_store.values()):
        if (
            entry.phone_e164 == phone_e164
            and entry.purpose == purpose
            and not entry.verified
            and now < entry.expires_at_mono
        ):
            return entry
    return None


def clear_memory_otp_store() -> None:
    """Clear the offline fallback OTP store (primarily for tests)."""
    with _memory_lock:
        _memory_otp_store.clear()


class OtpService:
    """Manages OTP challenge creation, DLT SMS delivery, rate limiting, and verification."""

    def __init__(
        self,
        sms_gateway: Optional[SmsGateway] = None,
        ttl_s: int = _DEFAULT_OTP_TTL_S,
        resend_cooldown_s: int = _DEFAULT_RESEND_COOLDOWN_S,
        max_attempts: int = _DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        self._sms_gateway = sms_gateway
        self._ttl_s = int(ttl_s)
        self._resend_cooldown_s = int(resend_cooldown_s)
        self._max_attempts = int(max_attempts)

    def _gateway(self) -> SmsGateway:
        return self._sms_gateway if self._sms_gateway is not None else get_sms_gateway()

    @staticmethod
    def _normalize_phone(phone_raw: str) -> str:
        try:
            return normalize_phone_e164(phone_raw)
        except ValueError as exc:
            raise HTTPException(
                status_code=_HTTP_422,
                detail=str(exc),
            ) from exc

    async def request_otp(
        self,
        db: Optional[AsyncSession],
        phone_raw: str,
        purpose: OtpPurpose = OtpPurpose.login,
        *,
        user_id: Optional[UUID] = None,
        session_id: Optional[UUID] = None,
        client_ip: str = "unknown",
    ) -> tuple[UUID, str, int, int]:
        """
        Create an HMAC-hashed OTP challenge, enforce rate limits/cooldown, and dispatch via DLT SMS.

        Returns ``(challenge_id, delivery_status, expires_in_s, resend_after_s)``.
        """
        _resolve_otp_secret()
        phone_e164 = self._normalize_phone(phone_raw)
        now_utc = _utcnow()
        now_mono = time.monotonic()
        resend_count = 0

        if db is not None:
            repo = AuthRepository(db)
            existing = await repo.get_latest_active_otp(phone_e164, purpose)
            if existing is not None:
                elapsed_s = (now_utc - _as_utc(existing.last_sent_at)).total_seconds()
                if elapsed_s < self._resend_cooldown_s:
                    retry_after = max(1, math.ceil(self._resend_cooldown_s - elapsed_s))
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Please wait {self._resend_cooldown_s}s before requesting another OTP.",
                        headers={"Retry-After": str(retry_after)},
                    )
                resend_count = int(existing.resend_count) + 1
        else:
            with _memory_lock:
                _prune_memory_store_locked(now_mono)
                existing_mem = _find_latest_memory_active_locked(phone_e164, purpose, now_mono)
                if existing_mem is not None:
                    elapsed_s = now_mono - existing_mem.last_sent_at_mono
                    if elapsed_s < self._resend_cooldown_s:
                        retry_after = max(1, math.ceil(self._resend_cooldown_s - elapsed_s))
                        raise HTTPException(
                            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail=f"Please wait {self._resend_cooldown_s}s before requesting another OTP.",
                            headers={"Retry-After": str(retry_after)},
                        )
                    resend_count = existing_mem.resend_count + 1

        limiter = get_rate_limiter()
        await limiter.enforce(
            f"otp:phone:{purpose.value}:{phone_e164}",
            max_calls=_OTP_PHONE_MAX_CALLS,
            window_s=_OTP_PHONE_WINDOW_S,
            detail="Too many OTP requests for this phone number. Please try again later.",
        )
        await limiter.enforce(
            f"otp:ip:{client_ip or 'unknown'}",
            max_calls=_OTP_IP_MAX_CALLS,
            window_s=_OTP_IP_WINDOW_S,
            detail="Too many OTP requests from this IP address. Please try again later.",
        )

        code = str(secrets.randbelow(900000) + 100000)
        template = get_dlt_template(purpose)
        message = format_dlt_message(template, code=code, ttl_s=self._ttl_s)

        if db is not None:
            repo = AuthRepository(db)
            placeholder_id = uuid4()
            placeholder_hmac = compute_otp_hmac(placeholder_id, phone_e164, code)
            challenge = await repo.create_otp_challenge(
                purpose=purpose,
                phone_e164=phone_e164,
                code_hmac=placeholder_hmac,
                expires_at=now_utc + timedelta(seconds=self._ttl_s),
                user_id=user_id,
                session_id=session_id,
                delivery_status="pending",
                dlt_template_id=template.template_id,
                resend_count=resend_count,
            )
            challenge.code_hmac = compute_otp_hmac(challenge.id, phone_e164, code)
            await db.flush()
            challenge_id = challenge.id
        else:
            challenge_id = uuid4()
            code_hmac = compute_otp_hmac(challenge_id, phone_e164, code)
            mem_entry = _MemoryOtpEntry(
                challenge_id=challenge_id,
                purpose=purpose,
                phone_e164=phone_e164,
                code_hmac=code_hmac,
                user_id=user_id,
                session_id=session_id,
                attempts=0,
                resend_count=resend_count,
                delivery_status="pending",
                dlt_template_id=template.template_id,
                provider_message_id=None,
                expires_at_mono=now_mono + float(self._ttl_s),
                last_sent_at_mono=now_mono,
                created_at_mono=now_mono,
                verified=False,
            )
            with _memory_lock:
                _prune_memory_store_locked(now_mono)
                _memory_otp_store[challenge_id] = mem_entry

        delivery = await self._gateway().send_sms(
            phone_e164,
            message,
            dlt_entity_id=template.entity_id,
            dlt_template_id=template.template_id,
            sender_id=template.sender_id,
        )

        if db is not None:
            await AuthRepository(db).update_otp_delivery(
                challenge_id,
                delivery.status,
                provider_message_id=delivery.message_id,
            )
        else:
            with _memory_lock:
                stored = _memory_otp_store.get(challenge_id)
                if stored is not None:
                    stored.delivery_status = delivery.status
                    stored.provider_message_id = delivery.message_id

        return challenge_id, delivery.status, self._ttl_s, self._resend_cooldown_s

    async def verify_otp(
        self,
        db: Optional[AsyncSession],
        phone_raw: str,
        code: str,
        *,
        purpose: OtpPurpose = OtpPurpose.login,
        challenge_id: Optional[UUID] = None,
    ) -> Optional[OtpChallenge]:
        """
        Verify a submitted OTP code against the stored HMAC digest.

        Enforces expiry, 5-attempt lockout (HTTP 429), single-use verification, and
        caller-challenge session clearance when ``purpose == OtpPurpose.caller_challenge``.
        """
        _resolve_otp_secret()
        phone_e164 = self._normalize_phone(phone_raw)
        code_clean = code.strip() if isinstance(code, str) else ""
        if not code_clean:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired OTP",
            )

        if db is None:
            return self._verify_otp_memory(
                phone_e164=phone_e164,
                code_clean=code_clean,
                purpose=purpose,
                challenge_id=challenge_id,
            )

        repo = AuthRepository(db)
        if challenge_id is not None:
            challenge = await repo.get_otp_challenge(challenge_id)
            if (
                challenge is None
                or challenge.phone_e164 != phone_e164
                or challenge.purpose != purpose
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid or expired OTP",
                )
        else:
            challenge = await repo.get_latest_active_otp(phone_e164, purpose)
            if challenge is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid or expired OTP",
                )

        if challenge.verified_at is not None or _as_utc(challenge.expires_at) <= _utcnow():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired OTP",
            )

        if challenge.attempts >= self._max_attempts:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed OTP attempts. Request a new code.",
            )

        expected_hmac = compute_otp_hmac(challenge.id, phone_e164, code_clean)
        if not hmac.compare_digest(expected_hmac, challenge.code_hmac):
            await repo.increment_otp_attempts(challenge.id)
            # Commit attempt count so FastAPI's get_db() rollback on HTTPException
            # cannot erase failed attempt tracking.
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired OTP",
            )

        verified = await repo.mark_otp_verified(challenge.id)
        if verified is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired OTP",
            )

        if purpose == OtpPurpose.caller_challenge and verified.session_id is not None:
            await TelephonySessionRepository(db).transition_status(
                verified.session_id,
                SessionStatus.cleared,
            )
            await AuditEventRepository(db).log_event(
                action_triggered=ActionTriggered.none,
                payload={
                    "event": "challenge_verified",
                    "challenge_id": str(verified.id),
                    "session_status": SessionStatus.cleared.value,
                },
                user_id=verified.user_id,
                session_id=verified.session_id,
            )

        return verified

    def _verify_otp_memory(
        self,
        *,
        phone_e164: str,
        code_clean: str,
        purpose: OtpPurpose,
        challenge_id: Optional[UUID],
    ) -> Optional[OtpChallenge]:
        now_mono = time.monotonic()
        with _memory_lock:
            if challenge_id is not None:
                entry = _memory_otp_store.get(challenge_id)
                if (
                    entry is None
                    or entry.phone_e164 != phone_e164
                    or entry.purpose != purpose
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid or expired OTP",
                    )
            else:
                entry = _find_latest_memory_active_locked(phone_e164, purpose, now_mono)
                if entry is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid or expired OTP",
                    )

            if entry.verified or now_mono >= entry.expires_at_mono:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid or expired OTP",
                )

            if entry.attempts >= self._max_attempts:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed OTP attempts. Request a new code.",
                )

            expected_hmac = compute_otp_hmac(entry.challenge_id, phone_e164, code_clean)
            if not hmac.compare_digest(expected_hmac, entry.code_hmac):
                entry.attempts += 1
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid or expired OTP",
                )

            entry.verified = True
            return None
