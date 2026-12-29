"""api/repositories/auth_repository.py — Persistence for devices, refresh tokens, and OTP challenges."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Tuple
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.models.models import Device, OtpChallenge, OtpPurpose, RefreshToken


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class AuthRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Devices ───────────────────────────────────────────────────────────

    async def upsert_device(
        self,
        user_id: UUID,
        platform: str,
        device_fingerprint: str,
        attestation_key_id: Optional[str] = None,
        push_token: Optional[str] = None,
    ) -> Device:
        """Create or update an active device registration for ``user_id``."""
        now = _utcnow()
        result = await self.db.execute(
            select(Device)
            .where(
                Device.user_id == user_id,
                Device.device_fingerprint == device_fingerprint,
                Device.revoked_at.is_(None),
            )
            .order_by(Device.created_at.desc())
        )
        device = result.scalars().first()
        if device is not None:
            device.platform = platform
            device.last_seen_at = now
            if attestation_key_id is not None:
                device.attestation_key_id = attestation_key_id
            if push_token is not None:
                device.push_token = push_token
            await self.db.flush()
            await self.db.refresh(device)
            return device

        device = Device(
            user_id=user_id,
            platform=platform,
            device_fingerprint=device_fingerprint,
            attestation_key_id=attestation_key_id,
            push_token=push_token,
            created_at=now,
            last_seen_at=now,
        )
        self.db.add(device)
        await self.db.flush()
        await self.db.refresh(device)
        return device

    async def get_device(self, device_id: UUID) -> Optional[Device]:
        result = await self.db.execute(
            select(Device).where(Device.id == device_id)
        )
        return result.scalars().first()

    # ── Refresh Tokens ────────────────────────────────────────────────────

    async def create_refresh_token(
        self,
        user_id: UUID,
        device_id: Optional[UUID],
        family_id: UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> RefreshToken:
        token = RefreshToken(
            user_id=user_id,
            device_id=device_id,
            family_id=family_id,
            token_hash=token_hash,
            expires_at=expires_at,
            created_at=_utcnow(),
        )
        self.db.add(token)
        await self.db.flush()
        await self.db.refresh(token)
        return token

    async def get_refresh_token_by_hash(self, token_hash: str) -> Optional[RefreshToken]:
        result = await self.db.execute(
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .execution_options(populate_existing=True)
        )
        return result.scalars().first()

    async def rotate_refresh_token(
        self,
        token_hash: str,
        new_token_hash: str,
        new_expires_at: datetime,
    ) -> Tuple[Optional[RefreshToken], Optional[RefreshToken], bool]:
        """
        Rotate a refresh token and enforce reuse detection.

        Returns ``(old, new, reuse_detected)``. If ``old`` was already rotated
        or revoked, revokes the entire ``old.family_id`` and returns
        ``(old, None, True)``.
        """
        old = await self.get_refresh_token_by_hash(token_hash)
        if old is None:
            return None, None, False

        if old.rotated_at is not None or old.revoked_at is not None:
            await self.revoke_token_family(old.family_id)
            await self.db.refresh(old)
            return old, None, True

        now = _utcnow()
        if _as_utc(old.expires_at) <= now:
            return old, None, False

        # Conditional update guards against concurrent double-rotation races.
        update_res = await self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.id == old.id,
                RefreshToken.rotated_at.is_(None),
                RefreshToken.revoked_at.is_(None),
            )
            .values(rotated_at=now)
        )
        if not update_res.rowcount:
            await self.revoke_token_family(old.family_id)
            await self.db.refresh(old)
            return old, None, True

        new_token = RefreshToken(
            user_id=old.user_id,
            device_id=old.device_id,
            family_id=old.family_id,
            token_hash=new_token_hash,
            expires_at=new_expires_at,
            created_at=now,
        )
        self.db.add(new_token)
        await self.db.flush()
        await self.db.refresh(old)
        await self.db.refresh(new_token)
        return old, new_token, False

    async def revoke_token_family(self, family_id: UUID) -> int:
        """Revoke all unrevoked refresh tokens in ``family_id``."""
        now = _utcnow()
        result = await self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await self.db.flush()
        for obj in list(self.db.identity_map.values()):
            if isinstance(obj, RefreshToken) and obj.family_id == family_id:
                await self.db.refresh(obj)
        return int(result.rowcount or 0)

    async def revoke_refresh_token_by_hash(self, token_hash: str) -> bool:
        """Revoke a single refresh token by its SHA-256 hash."""
        now = _utcnow()
        result = await self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await self.db.flush()
        for obj in list(self.db.identity_map.values()):
            if isinstance(obj, RefreshToken) and obj.token_hash == token_hash:
                await self.db.refresh(obj)
        return bool(result.rowcount and result.rowcount > 0)

    # ── OTP Challenges ────────────────────────────────────────────────────

    async def create_otp_challenge(
        self,
        purpose: OtpPurpose,
        phone_e164: str,
        code_hmac: str,
        expires_at: datetime,
        user_id: Optional[UUID] = None,
        session_id: Optional[UUID] = None,
        delivery_status: str = "pending",
        dlt_template_id: Optional[str] = None,
        provider_message_id: Optional[str] = None,
        resend_count: int = 0,
    ) -> OtpChallenge:
        now = _utcnow()
        challenge = OtpChallenge(
            purpose=purpose,
            phone_e164=phone_e164,
            code_hmac=code_hmac,
            user_id=user_id,
            session_id=session_id,
            attempts=0,
            resend_count=resend_count,
            delivery_status=delivery_status,
            dlt_template_id=dlt_template_id,
            provider_message_id=provider_message_id,
            expires_at=expires_at,
            last_sent_at=now,
            created_at=now,
        )
        self.db.add(challenge)
        await self.db.flush()
        await self.db.refresh(challenge)
        return challenge

    async def get_otp_challenge(self, challenge_id: UUID) -> Optional[OtpChallenge]:
        result = await self.db.execute(
            select(OtpChallenge)
            .where(OtpChallenge.id == challenge_id)
            .execution_options(populate_existing=True)
        )
        return result.scalars().first()

    async def get_latest_active_otp(
        self,
        phone_e164: str,
        purpose: OtpPurpose,
    ) -> Optional[OtpChallenge]:
        now = _utcnow()
        result = await self.db.execute(
            select(OtpChallenge)
            .where(
                OtpChallenge.phone_e164 == phone_e164,
                OtpChallenge.purpose == purpose,
                OtpChallenge.verified_at.is_(None),
                OtpChallenge.expires_at > now,
            )
            .order_by(OtpChallenge.created_at.desc())
            .execution_options(populate_existing=True)
        )
        return result.scalars().first()

    async def increment_otp_attempts(self, challenge_id: UUID) -> int:
        await self.db.execute(
            update(OtpChallenge)
            .where(OtpChallenge.id == challenge_id)
            .values(attempts=OtpChallenge.attempts + 1)
        )
        await self.db.flush()
        challenge = await self.get_otp_challenge(challenge_id)
        return int(challenge.attempts) if challenge is not None else 0

    async def mark_otp_verified(self, challenge_id: UUID) -> Optional[OtpChallenge]:
        """Atomically mark an unverified OTP challenge as verified."""
        now = _utcnow()
        result = await self.db.execute(
            update(OtpChallenge)
            .where(
                OtpChallenge.id == challenge_id,
                OtpChallenge.verified_at.is_(None),
            )
            .values(verified_at=now)
        )
        await self.db.flush()
        if not result.rowcount:
            return None
        return await self.get_otp_challenge(challenge_id)

    async def update_otp_delivery(
        self,
        challenge_id: UUID,
        status: str,
        provider_message_id: Optional[str] = None,
    ) -> None:
        values: dict[str, object] = {"delivery_status": status}
        if provider_message_id is not None:
            values["provider_message_id"] = provider_message_id
        await self.db.execute(
            update(OtpChallenge)
            .where(OtpChallenge.id == challenge_id)
            .values(**values)
        )
        await self.db.flush()
        for obj in list(self.db.identity_map.values()):
            if isinstance(obj, OtpChallenge) and obj.id == challenge_id:
                await self.db.refresh(obj)
