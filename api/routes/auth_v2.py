"""
api/routes/auth_v2.py — Passwordless OTP auth, JWT issuance, refresh rotation,
logout revocation, and single-use WebSocket ticket endpoints for Hahlou v2.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from typing import Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.auth import (
    AuthContext,
    create_access_token,
    create_ws_ticket,
    generate_refresh_token,
    get_current_user,
    hash_token,
    revoke_jti,
    validate_jwt_config,
    verify_device_attestation,
)
from api.core.database import get_db
from api.core.phone import normalize_phone_e164
from api.core.rate_limit import extract_client_ip
from api.models.models import OtpPurpose, RefreshToken
from api.repositories.auth_repository import AuthRepository
from api.repositories.user_repository import UserRepository
from api.schemas import (
    LogoutRequestV2,
    MessageResponse,
    OtpPurposeEnum,
    OtpRequestResponseV2,
    OtpRequestV2,
    OtpVerifyV2,
    RefreshRequestV2,
    TokenPairResponseV2,
    WsTicketResponseV2,
)
from api.services.otp_service import OtpService

_DEFAULT_ACCESS_TTL_S = 900
_DEFAULT_REFRESH_TTL_S = 30 * 24 * 3600
_DEFAULT_WS_TICKET_TTL_S = 30

router = APIRouter(prefix="/v2/auth", tags=["auth-v2"])


class ChallengeVerifyResponseV2(BaseModel):
    """Response payload for non-login OTP challenge verification."""

    status: str = "verified"
    challenge_id: Optional[UUID] = None
    session_id: Optional[UUID] = None
    purpose: OtpPurposeEnum


def _require_db(db: Optional[AsyncSession] = Depends(get_db)) -> AsyncSession:
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        )
    return db


def _is_strict_attestation() -> bool:
    is_prod = os.getenv("HAHLOU_ENV", "development").lower() == "production"
    strict_env = os.getenv("HAHLOU_ATTESTATION_STRICT", "").lower() in ("1", "true", "yes")
    return is_prod or strict_env


def _access_ttl_seconds() -> int:
    return int(os.getenv("HAHLOU_JWT_ACCESS_TTL_S", str(_DEFAULT_ACCESS_TTL_S)))


def _refresh_ttl_seconds() -> int:
    return int(os.getenv("HAHLOU_REFRESH_TTL_S", str(_DEFAULT_REFRESH_TTL_S)))


@router.post("/otp/request", response_model=OtpRequestResponseV2)
async def request_otp_v2(
    req: OtpRequestV2,
    request: Request,
    x_device_platform: Optional[str] = Header(default=None, alias="X-Device-Platform"),
    x_device_attestation: Optional[str] = Header(default=None, alias="X-Device-Attestation"),
    x_device_nonce: Optional[str] = Header(default=None, alias="X-Device-Nonce"),
    db: AsyncSession = Depends(_require_db),
) -> OtpRequestResponseV2:
    """Issue a DLT-compliant OTP challenge with optional/strict device attestation."""
    if _is_strict_attestation() or x_device_attestation is not None:
        att = verify_device_attestation(
            platform=x_device_platform or "",
            token=x_device_attestation,
            nonce=x_device_nonce,
        )
        if not att.verified:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Device attestation failed: {att.verdict}",
            )

    challenge_id, delivery_status, expires_in_s, resend_after_s = await OtpService().request_otp(
        db,
        req.phone_e164,
        OtpPurpose(req.purpose.value),
        session_id=req.session_id,
        client_ip=extract_client_ip(request),
    )
    return OtpRequestResponseV2(
        challenge_id=challenge_id,
        purpose=req.purpose,
        delivery_status=delivery_status,
        expires_in_s=expires_in_s,
        resend_after_s=resend_after_s,
    )


@router.post("/otp/verify", response_model=TokenPairResponseV2)
async def verify_otp_v2(
    req: OtpVerifyV2,
    db: AsyncSession = Depends(_require_db),
) -> TokenPairResponseV2:
    """Verify a login OTP challenge and mint a JWT access + rotating refresh token pair."""
    if req.purpose != OtpPurposeEnum.login:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Use /v2/auth/otp/challenge/verify for non-login OTP challenges.",
        )

    validate_jwt_config()
    challenge = await OtpService().verify_otp(
        db,
        req.phone_e164,
        req.code,
        purpose=OtpPurpose.login,
        challenge_id=req.challenge_id,
    )

    phone_e164 = normalize_phone_e164(req.phone_e164)
    user, is_new_user = await UserRepository(db).get_or_create_user_by_phone(phone_e164)
    if challenge is not None and challenge.user_id is None:
        challenge.user_id = user.id
        await db.flush()

    platform = (req.platform or "unknown").strip().lower()[:20] or "unknown"
    device_fingerprint = (req.device_fingerprint or f"default-{platform}").strip()[:128]
    auth_repo = AuthRepository(db)
    device = await auth_repo.upsert_device(
        user_id=user.id,
        platform=platform,
        device_fingerprint=device_fingerprint,
        attestation_key_id=req.attestation_key_id,
        push_token=req.push_token,
    )

    raw_refresh, refresh_hash = generate_refresh_token()
    refresh_ttl_s = _refresh_ttl_seconds()
    await auth_repo.create_refresh_token(
        user_id=user.id,
        device_id=device.id,
        family_id=uuid4(),
        token_hash=refresh_hash,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=refresh_ttl_s),
    )

    access_ttl_s = _access_ttl_seconds()
    access_token = create_access_token(
        user_id=user.id,
        device_id=device.id,
        scopes=("user",),
        amr=("otp",),
        ttl_s=access_ttl_s,
    )
    return TokenPairResponseV2(
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="bearer",
        expires_in_s=access_ttl_s,
        refresh_expires_in_s=refresh_ttl_s,
        user_id=user.id,
        device_id=device.id,
        is_new_user=is_new_user,
    )


@router.post("/otp/challenge/verify", response_model=ChallengeVerifyResponseV2)
async def verify_challenge_otp_v2(
    req: OtpVerifyV2,
    db: AsyncSession = Depends(_require_db),
) -> ChallengeVerifyResponseV2:
    """Verify a caller-challenge or trusted-circle OTP without minting auth tokens."""
    if req.purpose == OtpPurposeEnum.login:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Use /v2/auth/otp/verify for login OTP verification.",
        )

    challenge = await OtpService().verify_otp(
        db,
        req.phone_e164,
        req.code,
        purpose=OtpPurpose(req.purpose.value),
        challenge_id=req.challenge_id,
    )
    return ChallengeVerifyResponseV2(
        status="verified",
        challenge_id=challenge.id if challenge is not None else None,
        session_id=challenge.session_id if challenge is not None else None,
        purpose=req.purpose,
    )


@router.post("/refresh", response_model=TokenPairResponseV2)
async def refresh_token_v2(
    req: RefreshRequestV2,
    db: AsyncSession = Depends(_require_db),
) -> TokenPairResponseV2:
    """Rotate a refresh token with reuse-detection family revocation."""
    validate_jwt_config()
    incoming_hash = hash_token(req.refresh_token)
    new_raw_refresh, new_refresh_hash = generate_refresh_token()
    refresh_ttl_s = _refresh_ttl_seconds()
    new_expires_at = datetime.now(timezone.utc) + timedelta(seconds=refresh_ttl_s)

    auth_repo = AuthRepository(db)
    old, new_token, reuse_detected = await auth_repo.rotate_refresh_token(
        token_hash=incoming_hash,
        new_token_hash=new_refresh_hash,
        new_expires_at=new_expires_at,
    )

    if reuse_detected:
        # Commit family revocation so get_db()'s rollback on 401 does not undo it.
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token reuse detected; session family revoked.",
        )

    if old is None or new_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    if new_token.device_id is not None:
        device = await auth_repo.get_device(new_token.device_id)
        if device is not None and device.revoked_at is not None:
            await auth_repo.revoke_token_family(new_token.family_id)
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Device has been revoked.",
            )
        if device is not None:
            device.last_seen_at = datetime.now(timezone.utc)
            await db.flush()

    access_ttl_s = _access_ttl_seconds()
    access_token = create_access_token(
        user_id=new_token.user_id,
        device_id=new_token.device_id,
        scopes=("user",),
        amr=("otp", "refresh"),
        ttl_s=access_ttl_s,
    )
    return TokenPairResponseV2(
        access_token=access_token,
        refresh_token=new_raw_refresh,
        token_type="bearer",
        expires_in_s=access_ttl_s,
        refresh_expires_in_s=refresh_ttl_s,
        user_id=new_token.user_id,
        device_id=new_token.device_id,
        is_new_user=False,
    )


@router.post("/logout", response_model=MessageResponse)
async def logout_v2(
    req: Optional[LogoutRequestV2] = Body(default=None),
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> MessageResponse:
    """Revoke the current access token JTI and associated refresh token(s)."""
    revoke_jti(ctx.jti, ttl_s=float(_access_ttl_seconds()))
    auth_repo = AuthRepository(db)

    if req is not None:
        if req.revoke_all_devices:
            now = datetime.now(timezone.utc)
            await db.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == ctx.user_id,
                    RefreshToken.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            await db.flush()
            for obj in list(db.identity_map.values()):
                if isinstance(obj, RefreshToken) and obj.user_id == ctx.user_id:
                    await db.refresh(obj)
        elif req.refresh_token:
            token_hash = hash_token(req.refresh_token)
            tok = await auth_repo.get_refresh_token_by_hash(token_hash)
            if tok is not None and tok.user_id == ctx.user_id:
                await auth_repo.revoke_token_family(tok.family_id)

    return MessageResponse(message="Logged out successfully.")


@router.post("/stream-ticket", response_model=WsTicketResponseV2)
async def create_stream_ticket_v2(
    ctx: AuthContext = Depends(get_current_user),
) -> WsTicketResponseV2:
    """Issue a short-lived, single-use WebSocket authentication ticket."""
    ticket = create_ws_ticket(
        user_id=ctx.user_id,
        device_id=ctx.device_id,
        auth_method="jwt",
        scopes=ctx.scopes,
        ttl_s=float(_DEFAULT_WS_TICKET_TTL_S),
    )
    return WsTicketResponseV2(ticket=ticket, expires_in_s=_DEFAULT_WS_TICKET_TTL_S)
