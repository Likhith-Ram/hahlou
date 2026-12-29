"""api/repositories/telecom_repository.py — Telephony sessions, audit events, and caller reputation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.models.models import (
    ActionTriggered,
    AudioScan,
    AuditEvent,
    SessionStatus,
    TelephonySession,
    Verdict,
)
from api.repositories.user_repository import UserRepository, phone_variants


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TelephonySessionRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_session(
        self,
        user_id: Optional[UUID],
        caller_phone: str,
        claimed_identity: Optional[str] = None,
        carrier_call_id: Optional[str] = None,
        stir_shaken_attestation: Optional[str] = None,
        forwarding_diversion: Optional[str] = None,
        metadata_json: Optional[dict[str, Any]] = None,
        session_status: SessionStatus = SessionStatus.active,
    ) -> TelephonySession:
        session = TelephonySession(
            user_id=user_id,
            caller_phone=caller_phone,
            claimed_identity=claimed_identity,
            carrier_call_id=carrier_call_id,
            stir_shaken_attestation=stir_shaken_attestation,
            forwarding_diversion=forwarding_diversion,
            metadata_json=metadata_json,
            session_status=session_status,
            started_at=_utcnow(),
        )
        self.db.add(session)
        await self.db.flush()
        await self.db.refresh(session)
        return session

    async def get_session_by_id(self, session_id: UUID) -> Optional[TelephonySession]:
        result = await self.db.execute(
            select(TelephonySession)
            .options(
                selectinload(TelephonySession.scans),
                selectinload(TelephonySession.audit_events),
            )
            .where(TelephonySession.id == session_id)
        )
        return result.scalars().first()

    async def get_session_for_user(
        self,
        session_id: UUID,
        user_id: UUID,
    ) -> Optional[TelephonySession]:
        """Fetch a telephony session owned by ``user_id`` with scans and audit events."""
        result = await self.db.execute(
            select(TelephonySession)
            .options(
                selectinload(TelephonySession.scans),
                selectinload(TelephonySession.audit_events),
            )
            .where(
                TelephonySession.id == session_id,
                TelephonySession.user_id == user_id,
            )
        )
        return result.scalars().first()

    async def get_by_carrier_call_id(
        self,
        carrier_call_id: str,
    ) -> Optional[TelephonySession]:
        result = await self.db.execute(
            select(TelephonySession)
            .where(TelephonySession.carrier_call_id == carrier_call_id)
            .order_by(TelephonySession.started_at.desc())
        )
        return result.scalars().first()

    async def list_sessions_for_user(
        self,
        user_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TelephonySession]:
        result = await self.db.execute(
            select(TelephonySession)
            .where(TelephonySession.user_id == user_id)
            .order_by(TelephonySession.started_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def transition_status(
        self,
        session_id: UUID,
        new_status: SessionStatus,
        ended_at: Optional[datetime] = None,
    ) -> Optional[TelephonySession]:
        session = await self.get_session_by_id(session_id)
        if session is None:
            return None

        session.session_status = new_status
        if ended_at is not None:
            session.ended_at = ended_at
        elif new_status in (SessionStatus.terminated, SessionStatus.cleared) and session.ended_at is None:
            session.ended_at = _utcnow()

        await self.db.flush()
        await self.db.refresh(session)
        return session


class AuditEventRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def log_event(
        self,
        action_triggered: ActionTriggered,
        payload: Optional[dict[str, Any]] = None,
        scan_id: Optional[UUID] = None,
        user_id: Optional[UUID] = None,
        session_id: Optional[UUID] = None,
    ) -> AuditEvent:
        event = AuditEvent(
            scan_id=scan_id,
            user_id=user_id,
            session_id=session_id,
            action_triggered=action_triggered,
            payload=payload,
            created_at=_utcnow(),
        )
        self.db.add(event)
        await self.db.flush()
        await self.db.refresh(event)
        return event

    async def list_events_for_session(
        self,
        session_id: UUID,
        user_id: Optional[UUID] = None,
    ) -> list[AuditEvent]:
        query = (
            select(AuditEvent)
            .where(AuditEvent.session_id == session_id)
            .order_by(AuditEvent.created_at.asc())
        )
        if user_id is not None:
            query = query.join(
                TelephonySession,
                AuditEvent.session_id == TelephonySession.id,
            ).where(
                (TelephonySession.user_id == user_id)
                | (
                    TelephonySession.user_id.is_(None)
                    & (AuditEvent.user_id == user_id)
                )
            )
        result = await self.db.execute(query)
        return list(result.scalars().all())


class ReputationRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def lookup_caller(
        self,
        user_id: UUID,
        caller_phone_e164: str,
    ) -> dict[str, Any]:
        """
        Compute privacy-preserving caller reputation for ``user_id``.

        Checks whether ``caller_phone_e164`` matches ``user_id``'s trusted
        contacts and aggregates prior ``synthetic_clone`` / ``call_blocked``
        counts without exposing any other tenant's PII.
        """
        is_trusted = await UserRepository(self.db).is_trusted_phone_for_user(
            user_id=user_id,
            normalized_phone=caller_phone_e164,
        )

        variants = list(phone_variants(caller_phone_e164))
        prior_synthetic_clone_count = 0
        prior_call_blocked_count = 0

        if variants:
            clone_res = await self.db.execute(
                select(func.count(AudioScan.id))
                .join(
                    TelephonySession,
                    AudioScan.session_id == TelephonySession.id,
                )
                .where(
                    TelephonySession.caller_phone.in_(variants),
                    AudioScan.verdict == Verdict.synthetic_clone,
                )
            )
            prior_synthetic_clone_count = int(clone_res.scalar() or 0)

            blocked_res = await self.db.execute(
                select(func.count(AuditEvent.id))
                .join(
                    TelephonySession,
                    AuditEvent.session_id == TelephonySession.id,
                )
                .where(
                    TelephonySession.caller_phone.in_(variants),
                    AuditEvent.action_triggered == ActionTriggered.call_blocked,
                )
            )
            prior_call_blocked_count = int(blocked_res.scalar() or 0)

        if prior_call_blocked_count > 0 or prior_synthetic_clone_count >= 2:
            risk_tier = "high_risk"
        elif prior_synthetic_clone_count == 1:
            risk_tier = "elevated"
        elif is_trusted:
            risk_tier = "trusted"
        else:
            risk_tier = "unknown"

        return {
            "caller_phone_e164": caller_phone_e164,
            "is_trusted_contact": is_trusted,
            "prior_synthetic_clone_count": prior_synthetic_clone_count,
            "prior_call_blocked_count": prior_call_blocked_count,
            "risk_tier": risk_tier,
        }
