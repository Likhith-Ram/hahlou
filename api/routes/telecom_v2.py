"""
api/routes/telecom_v2.py — Wave 2 Telecom Control, Reputation, Session Action,
and Real-Time Media Bridge / Event Stream endpoints for Hahlou v2.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import functools
import hmac
import json
import logging
import os
import threading
from typing import Any, AsyncIterator, Optional, Union
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.auth import (
    AuthContext,
    InvalidTokenError,
    consume_ws_ticket,
    decode_access_token,
    get_current_user,
)
from api.core.database import get_db
from api.core.phone import (
    is_trai_bfsi_prefix,
    mask_phone,
    normalize_phone_e164,
    try_normalize_phone_e164,
)
from api.core.rate_limit import extract_client_ip
from api.dependencies import get_session
from api.models.models import (
    ActionTriggered,
    OtpPurpose,
    SessionStatus,
    TelephonySession,
    User,
    Verdict,
)
from api.repositories.scan_repository import ScanRepository
from api.repositories.telecom_repository import (
    AuditEventRepository,
    ReputationRepository,
    TelephonySessionRepository,
)
from api.repositories.user_repository import UserRepository, phone_variants
from api.schemas import (
    AuditEventRead,
    CallEventWebhook,
    ReputationLookupRequest,
    ReputationLookupResponse,
    ScanHistoryItemV2,
    SessionActionEnum,
    SessionActionRequest,
    SipIngressResponse,
    SipIngressWebhook,
    TelephonySessionDetailResponse,
    TelephonySessionRead,
)
from api.security import (
    _DEV_FALLBACK_KEY,
    _DEV_TELECOM_WEBHOOK_SECRET,
    require_telecom_webhook,
)
from api.services.otp_service import OtpService
from src.config import CALIBRATION_PATH
from src.scoring import PlattCalibrator
from src.telecom_bridge import TelecomStreamBridge

log = logging.getLogger(__name__)

_HTTP_422 = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)
_DEV_TELECOM_MEDIA_SECRET = "dev-telecom-media-secret-change-me"
_SUPPORTED_RTP_ENCODINGS = frozenset({"mulaw", "alaw", "pcm16", "pcm_f32"})
_TERMINAL_CALL_EVENTS = frozenset({"hangup", "completed", "failed", "rejected"})
_INFO_CALL_EVENTS = frozenset({"ringing", "answered"})

_MAX_WS_MSG_BYTES = int(os.getenv("HAHLOU_MAX_WS_MSG_BYTES", str(1 * 1024 * 1024)))
_MAX_WS_TEXT_BYTES = int(os.getenv("HAHLOU_MAX_WS_TEXT_BYTES", str(16 * 1024)))
_MAX_MEDIA_WORKERS = int(os.getenv("HAHLOU_MAX_CONCURRENT_INFERENCE", "4"))
_MEDIA_AUTH_TIMEOUT_S = 5.0
_EVENTS_AUTH_TIMEOUT_S = 5.0

router = APIRouter(prefix="/v2/telecom", tags=["telecom-v2"])


# ── In-memory Session Event Bus ───────────────────────────────────────────────


class SessionEventBus:
    """In-memory per-session pub/sub bus backed by bounded asyncio queues."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._max_queue_size = max(1, int(max_queue_size))
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._lock = threading.Lock()

    def subscribe(self, session_id: Union[UUID, str]) -> asyncio.Queue[dict[str, Any]]:
        """Register and return a new subscriber queue for ``session_id``."""
        key = str(session_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        with self._lock:
            subs = self._subscribers.setdefault(key, set())
            subs.add(queue)
        return queue

    def unsubscribe(
        self,
        session_id: Union[UUID, str],
        q: asyncio.Queue[dict[str, Any]],
    ) -> None:
        """Remove subscriber queue ``q`` from ``session_id``."""
        key = str(session_id)
        with self._lock:
            subs = self._subscribers.get(key)
            if subs is None:
                return
            subs.discard(q)
            if not subs:
                self._subscribers.pop(key, None)

    async def publish(
        self,
        session_id: Union[UUID, str],
        event_dict: dict[str, Any],
    ) -> None:
        """Fan out ``event_dict`` to all active subscribers for ``session_id``."""
        key = str(session_id)
        with self._lock:
            subs = list(self._subscribers.get(key, ()))
        for q in subs:
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(dict(event_dict))
            except asyncio.QueueFull:
                pass

    def clear(self) -> None:
        """Remove all subscribers across all sessions (primarily for tests)."""
        with self._lock:
            self._subscribers.clear()


session_event_bus = SessionEventBus()


# ── Shared Helpers ────────────────────────────────────────────────────────────

_calibrator: Optional[PlattCalibrator] = None
_calibrator_loaded: bool = False
_media_executor: Optional[ThreadPoolExecutor] = None
_media_semaphore: Optional[asyncio.Semaphore] = None


def _load_calibrator_once() -> Optional[PlattCalibrator]:
    """Load and cache Platt calibration state once per process."""
    global _calibrator, _calibrator_loaded
    if not _calibrator_loaded:
        _calibrator = PlattCalibrator.load(CALIBRATION_PATH)
        _calibrator_loaded = True
    return _calibrator


def _get_media_executor() -> ThreadPoolExecutor:
    global _media_executor
    if _media_executor is None:
        _media_executor = ThreadPoolExecutor(
            max_workers=max(1, _MAX_MEDIA_WORKERS),
            thread_name_prefix="hahlou-telecom-media",
        )
    return _media_executor


def _get_media_semaphore() -> asyncio.Semaphore:
    global _media_semaphore
    if _media_semaphore is None:
        _media_semaphore = asyncio.Semaphore(max(1, _MAX_MEDIA_WORKERS))
    return _media_semaphore


def _require_db(db: Optional[AsyncSession] = Depends(get_db)) -> AsyncSession:
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        )
    return db


@asynccontextmanager
async def _open_ws_db(websocket: WebSocket) -> AsyncIterator[Optional[AsyncSession]]:
    """
    Open a short-lived DB session for WebSocket handlers using ``get_db``
    (or any active FastAPI ``dependency_overrides[get_db]``).
    """
    db_dep = websocket.app.dependency_overrides.get(get_db, get_db)
    agen = db_dep()
    try:
        db = await agen.__anext__()
    except StopAsyncIteration:
        yield None
        return

    try:
        yield db
    except BaseException as exc:
        try:
            await agen.athrow(type(exc), exc, exc.__traceback__)
        except StopAsyncIteration:
            pass
        raise
    else:
        try:
            await agen.__anext__()
        except StopAsyncIteration:
            pass


def _enum_str(value: Any) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _to_session_read(sess: TelephonySession) -> TelephonySessionRead:
    return TelephonySessionRead(
        id=sess.id,
        user_id=sess.user_id,
        caller_phone=sess.caller_phone,
        claimed_identity=sess.claimed_identity,
        carrier_call_id=sess.carrier_call_id,
        stir_shaken_attestation=sess.stir_shaken_attestation,
        forwarding_diversion=sess.forwarding_diversion,
        metadata_json=sess.metadata_json,
        session_status=_enum_str(sess.session_status),
        started_at=sess.started_at,
        ended_at=sess.ended_at,
    )


def _to_session_detail(sess: TelephonySession) -> TelephonySessionDetailResponse:
    scans = [
        ScanHistoryItemV2(
            id=scan.id,
            user_id=scan.user_id,
            session_id=scan.session_id,
            language=scan.language,
            impersonation_risk_score=scan.impersonation_risk_score,
            verdict=_enum_str(scan.verdict),
            audio_sha256=scan.audio_sha256,
            spectral_features=scan.spectral_features,
            scanned_at=scan.scanned_at,
        )
        for scan in (sess.scans or [])
    ]
    audit_events = [
        AuditEventRead(
            id=ev.id,
            scan_id=ev.scan_id,
            user_id=ev.user_id,
            session_id=ev.session_id,
            action_triggered=_enum_str(ev.action_triggered),
            payload=ev.payload,
            created_at=ev.created_at,
        )
        for ev in (sess.audit_events or [])
    ]
    return TelephonySessionDetailResponse(
        id=sess.id,
        user_id=sess.user_id,
        caller_phone=sess.caller_phone,
        claimed_identity=sess.claimed_identity,
        carrier_call_id=sess.carrier_call_id,
        stir_shaken_attestation=sess.stir_shaken_attestation,
        forwarding_diversion=sess.forwarding_diversion,
        metadata_json=sess.metadata_json,
        session_status=_enum_str(sess.session_status),
        started_at=sess.started_at,
        ended_at=sess.ended_at,
        scans=scans,
        audit_events=audit_events,
    )


def _parse_webhook_model(raw_body: bytes, model_cls: type[Any]) -> Any:
    try:
        return model_cls.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=_HTTP_422,
            detail=json.loads(exc.json()),
        ) from exc


async def _find_user_by_callee(
    user_repo: UserRepository,
    callee_e164: str,
) -> Optional[User]:
    user = await user_repo.get_user_by_phone(callee_e164)
    if user is not None:
        return user

    candidates = set(phone_variants(callee_e164))
    if callee_e164.startswith("+91") and len(callee_e164) == 13:
        candidates.update(phone_variants(callee_e164[3:]))
    candidates.discard(callee_e164)
    for variant in sorted(candidates):
        user = await user_repo.get_user_by_phone(variant)
        if user is not None:
            return user
    return None


def _recommend_ingress_action(is_trusted: bool, risk_tier: str) -> str:
    if is_trusted:
        return "bypass"
    if risk_tier == "high_risk":
        return "block"
    return "screen"


def _resolve_media_secrets() -> list[str]:
    is_prod = os.getenv("HAHLOU_ENV", "development").lower() == "production"
    media_secret = os.getenv("HAHLOU_TELECOM_MEDIA_SECRET", "").strip()
    webhook_secret = os.getenv("HAHLOU_TELECOM_WEBHOOK_SECRET", "").strip()

    configured = [s for s in (media_secret, webhook_secret) if s]
    if is_prod:
        return [
            s
            for s in configured
            if not (
                hmac.compare_digest(s, _DEV_TELECOM_MEDIA_SECRET)
                or hmac.compare_digest(s, _DEV_TELECOM_WEBHOOK_SECRET)
                or hmac.compare_digest(s, _DEV_FALLBACK_KEY)
            )
        ]

    if configured:
        return configured
    return [_DEV_TELECOM_MEDIA_SECRET, _DEV_TELECOM_WEBHOOK_SECRET]


def _verify_media_token(candidate: Optional[str]) -> bool:
    if not candidate or not isinstance(candidate, str):
        return False
    token = candidate.strip()
    if not token:
        return False

    for secret in _resolve_media_secrets():
        if hmac.compare_digest(token, secret):
            return True

    ws_data = consume_ws_ticket(token)
    if ws_data is not None and "telecom" in ws_data.scopes:
        return True
    return False


# ── Webhook Routes ────────────────────────────────────────────────────────────


@router.post("/webhooks/sip-ingress", response_model=SipIngressResponse)
async def sip_ingress_webhook(
    raw_body: bytes = Depends(require_telecom_webhook),
    db: AsyncSession = Depends(_require_db),
) -> SipIngressResponse:
    """Create (or idempotently return) a telephony session on carrier SIP INVITE."""
    webhook: SipIngressWebhook = _parse_webhook_model(raw_body, SipIngressWebhook)

    callee_e164 = try_normalize_phone_e164(webhook.callee_phone)
    if callee_e164 is None:
        raise HTTPException(
            status_code=_HTTP_422,
            detail="Invalid callee_phone: unable to normalize to E.164.",
        )

    caller_norm = try_normalize_phone_e164(webhook.caller_phone)
    caller_e164 = caller_norm or webhook.caller_phone.strip()

    user_repo = UserRepository(db)
    sess_repo = TelephonySessionRepository(db)
    user = await _find_user_by_callee(user_repo, callee_e164)

    existing = await sess_repo.get_by_carrier_call_id(webhook.carrier_call_id)
    if existing is not None:
        existing_meta = (
            existing.metadata_json if isinstance(existing.metadata_json, dict) else {}
        )
        trusted_val = existing_meta.get("is_trusted_contact")
        action_val = existing_meta.get("recommended_action")
        if trusted_val is None or action_val is None:
            trusted_bool = False
            risk_tier_val = "unknown"
            target_uid = existing.user_id or (user.id if user is not None else None)
            if target_uid is not None:
                trusted_bool = await user_repo.is_trusted_phone_for_user(
                    target_uid, caller_e164
                )
                rep = await ReputationRepository(db).lookup_caller(
                    target_uid, caller_e164
                )
                risk_tier_val = str(rep.get("risk_tier", "unknown"))
            trusted_val = trusted_bool
            action_val = _recommend_ingress_action(trusted_bool, risk_tier_val)

        return SipIngressResponse(
            session_id=existing.id,
            user_id=existing.user_id,
            carrier_call_id=existing.carrier_call_id or webhook.carrier_call_id,
            session_status=_enum_str(existing.session_status),
            is_trusted_contact=bool(trusted_val),
            recommended_action=str(action_val),
        )

    is_trusted_contact = False
    risk_tier = "unknown"
    reputation_info: Optional[dict[str, Any]] = None
    if user is not None:
        is_trusted_contact = await user_repo.is_trusted_phone_for_user(
            user.id, caller_e164
        )
        reputation_info = await ReputationRepository(db).lookup_caller(
            user.id, caller_e164
        )
        risk_tier = str(reputation_info.get("risk_tier", "unknown"))

    trai_bfsi = is_trai_bfsi_prefix(caller_e164)
    recommended_action = _recommend_ingress_action(is_trusted_contact, risk_tier)

    meta: dict[str, Any] = dict(webhook.metadata or {})
    meta.update(
        {
            "callee_phone_e164": callee_e164,
            "caller_phone_e164": caller_e164,
            "is_trusted_contact": is_trusted_contact,
            "is_trai_bfsi_prefix": trai_bfsi,
            "reputation_risk_tier": risk_tier,
            "recommended_action": recommended_action,
        }
    )
    if reputation_info is not None:
        meta["reputation"] = reputation_info

    session = await sess_repo.create_session(
        user_id=user.id if user is not None else None,
        caller_phone=caller_e164,
        claimed_identity=webhook.claimed_identity,
        carrier_call_id=webhook.carrier_call_id,
        stir_shaken_attestation=webhook.stir_shaken_attestation,
        forwarding_diversion=webhook.forwarding_diversion,
        metadata_json=meta,
    )

    await AuditEventRepository(db).log_event(
        action_triggered=ActionTriggered.none,
        payload={
            "event": "sip_ingress",
            "carrier_call_id": webhook.carrier_call_id,
            "is_trusted_contact": is_trusted_contact,
            "is_trai_bfsi_prefix": trai_bfsi,
            "risk_tier": risk_tier,
            "recommended_action": recommended_action,
            "stir_shaken_attestation": webhook.stir_shaken_attestation,
        },
        user_id=user.id if user is not None else None,
        session_id=session.id,
    )

    return SipIngressResponse(
        session_id=session.id,
        user_id=session.user_id,
        carrier_call_id=session.carrier_call_id or webhook.carrier_call_id,
        session_status=_enum_str(session.session_status),
        is_trusted_contact=is_trusted_contact,
        recommended_action=recommended_action,
    )


@router.post("/webhooks/call-events", response_model=TelephonySessionRead)
async def call_events_webhook(
    raw_body: bytes = Depends(require_telecom_webhook),
    db: AsyncSession = Depends(_require_db),
) -> TelephonySessionRead:
    """Process carrier call lifecycle events and update session state + event bus."""
    webhook: CallEventWebhook = _parse_webhook_model(raw_body, CallEventWebhook)

    sess_repo = TelephonySessionRepository(db)
    session = await sess_repo.get_by_carrier_call_id(webhook.carrier_call_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telephony session not found for carrier_call_id.",
        )

    event_type = webhook.event_type.strip().lower()
    event_ts = webhook.timestamp or datetime.now(timezone.utc)

    if event_type in _TERMINAL_CALL_EVENTS:
        if session.session_status != SessionStatus.cleared:
            updated = await sess_repo.transition_status(
                session.id,
                SessionStatus.terminated,
                ended_at=event_ts,
            )
            if updated is not None:
                session = updated
    elif event_type == "challenged":
        updated = await sess_repo.transition_status(
            session.id, SessionStatus.challenged
        )
        if updated is not None:
            session = updated
    elif event_type == "cleared":
        updated = await sess_repo.transition_status(
            session.id,
            SessionStatus.cleared,
            ended_at=event_ts,
        )
        if updated is not None:
            session = updated
    else:
        meta = dict(session.metadata_json or {})
        meta["last_event"] = event_type
        meta["last_event_at"] = event_ts.isoformat()
        if webhook.payload is not None:
            meta["last_event_payload"] = webhook.payload
        session.metadata_json = meta
        await db.flush()
        await db.refresh(session)

    if event_type in _INFO_CALL_EVENTS and event_type not in _TERMINAL_CALL_EVENTS:
        meta = dict(session.metadata_json or {})
        meta["last_event"] = event_type
        meta["last_event_at"] = event_ts.isoformat()
        if webhook.payload is not None:
            meta["last_event_payload"] = webhook.payload
        session.metadata_json = meta
        await db.flush()
        await db.refresh(session)

    status_str = _enum_str(session.session_status)
    await AuditEventRepository(db).log_event(
        action_triggered=ActionTriggered.none,
        payload={
            "event": "call_event",
            "event_type": event_type,
            "carrier_call_id": webhook.carrier_call_id,
            "session_status": status_str,
            "webhook_payload": webhook.payload,
        },
        user_id=session.user_id,
        session_id=session.id,
    )

    await session_event_bus.publish(
        session.id,
        {
            "type": "call_event",
            "event_type": event_type,
            "session_id": str(session.id),
            "carrier_call_id": session.carrier_call_id,
            "session_status": status_str,
            "ended_at": session.ended_at.isoformat() if session.ended_at else None,
            "payload": webhook.payload,
        },
    )

    return _to_session_read(session)


# ── Authenticated Telecom & Session Control Routes ────────────────────────────


@router.post("/reputation/lookup", response_model=ReputationLookupResponse)
async def lookup_caller_reputation(
    req: ReputationLookupRequest,
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> ReputationLookupResponse:
    """Compute privacy-preserving caller reputation scoped to the authenticated user."""
    try:
        normalized = normalize_phone_e164(req.caller_phone_e164)
    except ValueError as exc:
        raise HTTPException(status_code=_HTTP_422, detail=str(exc)) from exc

    reputation = await ReputationRepository(db).lookup_caller(ctx.user_id, normalized)
    return ReputationLookupResponse(**reputation)


@router.get("/sessions", response_model=list[TelephonySessionRead])
async def list_telecom_sessions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> list[TelephonySessionRead]:
    """List telephony sessions strictly owned by the authenticated user."""
    sessions = await TelephonySessionRepository(db).list_sessions_for_user(
        ctx.user_id, limit=limit, offset=offset
    )
    return [_to_session_read(sess) for sess in sessions]


@router.get("/sessions/{session_id}", response_model=TelephonySessionDetailResponse)
async def get_telecom_session_detail(
    session_id: UUID,
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> TelephonySessionDetailResponse:
    """Return full telephony session details (scans & audit events) for the owner."""
    session = await TelephonySessionRepository(db).get_session_for_user(
        session_id, ctx.user_id
    )
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telephony session not found.",
        )
    return _to_session_detail(session)


@router.post(
    "/sessions/{session_id}/action",
    response_model=TelephonySessionDetailResponse,
)
async def execute_session_action(
    session_id: UUID,
    req: SessionActionRequest,
    request: Request,
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> TelephonySessionDetailResponse:
    """Execute a protective user/system action on an owned telephony session."""
    sess_repo = TelephonySessionRepository(db)
    session = await sess_repo.get_session_for_user(session_id, ctx.user_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telephony session not found.",
        )

    audit_repo = AuditEventRepository(db)
    extra_meta = dict(req.metadata or {})

    if req.action == SessionActionEnum.challenge_otp:
        target_phone = (req.target_phone or session.caller_phone or "").strip()
        if not target_phone:
            raise HTTPException(
                status_code=_HTTP_422,
                detail="No caller or target phone available for OTP challenge.",
            )
        challenge_id, delivery_status, _, _ = await OtpService().request_otp(
            db,
            target_phone,
            OtpPurpose.caller_challenge,
            user_id=ctx.user_id,
            session_id=session.id,
            client_ip=extract_client_ip(request),
        )
        await sess_repo.transition_status(session.id, SessionStatus.challenged)
        await audit_repo.log_event(
            action_triggered=ActionTriggered.otp_sent,
            payload={
                "event": "challenge_otp",
                "challenge_id": str(challenge_id),
                "delivery_status": delivery_status,
                "target_phone_masked": mask_phone(target_phone),
                "reason": req.reason,
                **extra_meta,
            },
            user_id=ctx.user_id,
            session_id=session.id,
        )

    elif req.action == SessionActionEnum.alert_trusted_circle:
        contacts = await UserRepository(db).get_trusted_contacts(ctx.user_id)
        await audit_repo.log_event(
            action_triggered=ActionTriggered.trusted_circle_alerted,
            payload={
                "event": "trusted_circle_alerted",
                "notified_contacts_count": len(contacts),
                "target_phone_masked": mask_phone(req.target_phone)
                if req.target_phone
                else None,
                "reason": req.reason,
                **extra_meta,
            },
            user_id=ctx.user_id,
            session_id=session.id,
        )

    elif req.action in (SessionActionEnum.block_call, SessionActionEnum.terminate):
        await sess_repo.transition_status(session.id, SessionStatus.terminated)
        await audit_repo.log_event(
            action_triggered=ActionTriggered.call_blocked,
            payload={
                "event": req.action.value,
                "reason": req.reason,
                **extra_meta,
            },
            user_id=ctx.user_id,
            session_id=session.id,
        )

    elif req.action == SessionActionEnum.mark_cleared:
        await sess_repo.transition_status(session.id, SessionStatus.cleared)
        await audit_repo.log_event(
            action_triggered=ActionTriggered.none,
            payload={
                "cleared_by_user": True,
                "reason": req.reason,
                **extra_meta,
            },
            user_id=ctx.user_id,
            session_id=session.id,
        )

    await db.refresh(
        session,
        attribute_names=["scans", "audit_events", "session_status", "ended_at"],
    )

    await session_event_bus.publish(
        session.id,
        {
            "type": "session_action",
            "action": req.action.value,
            "session_id": str(session.id),
            "session_status": _enum_str(session.session_status),
            "ended_at": session.ended_at.isoformat() if session.ended_at else None,
            "reason": req.reason,
        },
    )

    return _to_session_detail(session)


# ── WebSocket Endpoints ───────────────────────────────────────────────────────


def _should_persist_media_scan(event: dict[str, Any]) -> bool:
    return bool(
        event.get("should_alert_user") is True
        or event.get("fused_verdict") in ("SYNTHETIC_VOICE", "CRITICAL_FRAUD")
        or event.get("verdict") in ("SYNTHETIC_VOICE", "CRITICAL_FRAUD")
    )


def _event_to_db_verdict(event: dict[str, Any]) -> Verdict:
    fused_verdict = str(event.get("fused_verdict") or event.get("verdict") or "")
    prob_ai = float(event.get("prob_ai", 0.0))
    if (
        fused_verdict in ("CRITICAL_FRAUD", "SYNTHETIC_VOICE")
        or prob_ai >= 0.70
        or "AI-Generated" in str(event.get("verdict", ""))
    ):
        return Verdict.synthetic_clone
    if fused_verdict in ("SCAM_TACTIC", "SUSPICIOUS") or event.get("should_alert_user"):
        return Verdict.suspicious
    return Verdict.genuine


async def _persist_media_scan(
    websocket: WebSocket,
    session_id: UUID,
    user_id: Optional[UUID],
    event: dict[str, Any],
) -> None:
    try:
        async with _open_ws_db(websocket) as db:
            if db is None:
                return
            await ScanRepository(db).create_scan(
                impersonation_risk_score=round(
                    float(event.get("overall_risk_score", event.get("prob_ai", 0.0)))
                    * 100.0,
                    2,
                ),
                verdict=_event_to_db_verdict(event),
                spectral_features={
                    "prob_ai": float(event.get("prob_ai", 0.0)),
                    "regime": event.get("regime"),
                    "fused_verdict": event.get("fused_verdict"),
                    "recommended_action": event.get("recommended_action"),
                    "window_index": event.get("window_index"),
                },
                session_id=session_id,
                user_id=user_id,
            )
    except Exception as exc:
        log.warning(
            "Failed to persist media-bridge scan for session %s: %s",
            session_id,
            type(exc).__name__,
        )


def _apply_media_config(
    cfg: dict[str, Any],
    encoding: str,
    sample_rate: int,
    codec_profile: Optional[str],
    bridge: Optional[TelecomStreamBridge] = None,
) -> tuple[str, int, Optional[str]]:
    new_enc = encoding
    new_sr = sample_rate
    new_cp = codec_profile

    if "encoding" in cfg and cfg["encoding"] is not None:
        enc_val = str(cfg["encoding"]).strip().lower()
        if enc_val not in _SUPPORTED_RTP_ENCODINGS:
            raise ValueError(f"Unsupported RTP encoding: {enc_val}")
        new_enc = enc_val
        if "codec_profile" not in cfg and enc_val in ("mulaw", "alaw"):
            new_cp = enc_val

    if "sample_rate" in cfg and cfg["sample_rate"] is not None:
        sr_val = int(cfg["sample_rate"])
        if sr_val <= 0:
            raise ValueError(f"Invalid sample_rate: {sr_val}")
        new_sr = sr_val

    if "codec_profile" in cfg:
        cp_raw = cfg["codec_profile"]
        new_cp = str(cp_raw).strip() if cp_raw is not None else None

    if bridge is not None:
        bridge.pipeline.codec_profile = new_cp
        kwargs: dict[str, Any] = {}
        if "caller_is_trusted" in cfg:
            val = cfg["caller_is_trusted"]
            kwargs["caller_is_trusted"] = bool(val) if val is not None else None
        if "stir_shaken_attestation" in cfg:
            val = cfg["stir_shaken_attestation"]
            kwargs["stir_shaken_attestation"] = str(val) if val is not None else None
        if "reputation_risk" in cfg:
            val = cfg["reputation_risk"]
            kwargs["reputation_risk"] = float(val) if val is not None else None
        if kwargs:
            bridge.update_caller_context(**kwargs)

    return new_enc, new_sr, new_cp


@router.websocket("/media-bridge/{session_id}")
async def telecom_media_bridge(
    websocket: WebSocket,
    session_id: UUID,
) -> None:
    """Internal/carrier WebSocket for streaming RTP/G.711 call audio & transcripts."""
    await websocket.accept()

    encoding = "mulaw"
    sample_rate = 8000
    codec_profile: Optional[str] = "mulaw"
    initial_cfg: dict[str, Any] = {}

    header_token = websocket.headers.get("x-telecom-media-token")
    if header_token is not None:
        if not _verify_media_token(header_token):
            await websocket.close(code=4003, reason="Invalid telecom media token.")
            return
    else:
        try:
            auth_raw = await asyncio.wait_for(
                websocket.receive_text(), timeout=_MEDIA_AUTH_TIMEOUT_S
            )
        except asyncio.TimeoutError:
            await websocket.close(code=4008, reason="Authentication timeout.")
            return
        except WebSocketDisconnect:
            return

        if len(auth_raw.encode("utf-8")) > _MAX_WS_TEXT_BYTES:
            await websocket.close(code=4009, reason="Auth message too large.")
            return

        token_candidate = auth_raw.strip()
        if token_candidate.startswith("{"):
            try:
                parsed_auth = json.loads(token_candidate)
            except Exception:
                await websocket.close(code=4003, reason="Invalid auth JSON.")
                return
            if not isinstance(parsed_auth, dict):
                await websocket.close(code=4003, reason="Invalid auth payload.")
                return
            tok_val = parsed_auth.get("token")
            token_candidate = tok_val if isinstance(tok_val, str) else ""
            initial_cfg = parsed_auth

        if not _verify_media_token(token_candidate):
            await websocket.close(code=4003, reason="Invalid or missing telecom media token.")
            return

    async with _open_ws_db(websocket) as db:
        if db is None:
            await websocket.close(code=1011, reason="Database unavailable.")
            return
        sess = await TelephonySessionRepository(db).get_session_by_id(session_id)
        if sess is None:
            await websocket.close(code=4004, reason="Telephony session not found.")
            return
        session_user_id = sess.user_id
        meta = sess.metadata_json if isinstance(sess.metadata_json, dict) else {}
        caller_is_trusted: Optional[bool] = (
            bool(meta["is_trusted_contact"]) if "is_trusted_contact" in meta else None
        )
        stir_shaken = sess.stir_shaken_attestation
        risk_tier = meta.get("reputation_risk_tier")
        reputation_risk: Optional[float] = (
            0.85 if risk_tier == "high_risk" else (0.55 if risk_tier == "elevated" else None)
        )

    try:
        encoding, sample_rate, codec_profile = _apply_media_config(
            initial_cfg, encoding, sample_rate, codec_profile
        )
    except (ValueError, TypeError):
        await websocket.close(code=4010, reason="Invalid initial media config.")
        return

    bridge = TelecomStreamBridge(
        session=get_session(),
        calibrator=_load_calibrator_once(),
        codec_profile=codec_profile,
        caller_is_trusted=caller_is_trusted,
        stir_shaken_attestation=stir_shaken,
        reputation_risk=reputation_risk,
    )
    if initial_cfg:
        try:
            encoding, sample_rate, codec_profile = _apply_media_config(
                initial_cfg, encoding, sample_rate, codec_profile, bridge=bridge
            )
        except (ValueError, TypeError):
            await websocket.close(code=4010, reason="Invalid initial media config.")
            return

    loop = asyncio.get_running_loop()
    executor = _get_media_executor()
    semaphore = _get_media_semaphore()

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if "bytes" in msg and msg["bytes"] is not None:
                data = msg["bytes"]
                if len(data) > _MAX_WS_MSG_BYTES:
                    await websocket.close(
                        code=4009,
                        reason=f"Message too large. Max {_MAX_WS_MSG_BYTES} bytes.",
                    )
                    return

                try:
                    async with semaphore:
                        events = await loop.run_in_executor(
                            executor,
                            functools.partial(
                                bridge.ingest_rtp_bytes,
                                data,
                                encoding=encoding,
                                sample_rate=sample_rate,
                            ),
                        )
                except ValueError:
                    await websocket.close(code=4010, reason="Malformed RTP audio payload.")
                    return

                for ev in events:
                    await websocket.send_json(ev)
                    await session_event_bus.publish(
                        session_id, {**ev, "session_id": str(session_id)}
                    )
                    if _should_persist_media_scan(ev):
                        await _persist_media_scan(
                            websocket, session_id, session_user_id, ev
                        )

            elif "text" in msg and msg["text"] is not None:
                raw_text = msg["text"]
                if len(raw_text.encode("utf-8")) > _MAX_WS_TEXT_BYTES:
                    await websocket.close(
                        code=4009,
                        reason=f"Text message too large. Max {_MAX_WS_TEXT_BYTES} bytes.",
                    )
                    return

                payload: Optional[dict[str, Any]] = None
                try:
                    parsed = json.loads(raw_text)
                    if isinstance(parsed, dict):
                        payload = parsed
                except Exception:
                    payload = None

                if payload is not None and payload.get("type") == "config":
                    try:
                        encoding, sample_rate, codec_profile = _apply_media_config(
                            payload, encoding, sample_rate, codec_profile, bridge=bridge
                        )
                    except (ValueError, TypeError):
                        await websocket.close(code=4010, reason="Invalid media config.")
                        return
                    continue

                speaker = "caller"
                turn_text = raw_text
                if payload is not None:
                    raw_turn = payload.get("transcript", payload.get("text", ""))
                    turn_text = raw_turn if isinstance(raw_turn, str) else ""
                    speaker = str(payload.get("speaker", "caller"))

                if turn_text.strip():
                    ev = bridge.ingest_transcript_turn(text=turn_text, speaker=speaker)
                    if ev is not None:
                        await websocket.send_json(ev)
                        await session_event_bus.publish(
                            session_id, {**ev, "session_id": str(session_id)}
                        )

    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("Media-bridge WebSocket error for session %s", session_id)
        try:
            await websocket.close(code=1011, reason="Internal server error.")
        except Exception:
            pass


async def _watch_ws_disconnect(websocket: WebSocket) -> None:
    while True:
        msg = await websocket.receive()
        if msg.get("type") == "websocket.disconnect":
            return


@router.websocket("/sessions/{session_id}/events")
async def session_events_stream(
    websocket: WebSocket,
    session_id: UUID,
    ticket: Optional[str] = Query(default=None),
) -> None:
    """Mobile listener WebSocket subscribing to real-time updates for ``session_id``."""
    queue: Optional[asyncio.Queue[dict[str, Any]]] = None

    if ticket is not None and ticket.strip():
        ws_data = consume_ws_ticket(ticket.strip())
        if ws_data is None or ws_data.user_id is None:
            await websocket.accept()
            await websocket.close(code=4003, reason="Invalid or expired WebSocket ticket.")
            return

        async with _open_ws_db(websocket) as db:
            if db is None:
                await websocket.accept()
                await websocket.close(code=1011, reason="Database unavailable.")
                return
            sess = await TelephonySessionRepository(db).get_session_by_id(session_id)
            if sess is None:
                await websocket.accept()
                await websocket.close(code=4004, reason="Telephony session not found.")
                return
            if sess.user_id != ws_data.user_id:
                await websocket.accept()
                await websocket.close(code=4003, reason="Forbidden: session belongs to another user.")
                return

        queue = session_event_bus.subscribe(session_id)
        await websocket.accept()
    else:
        await websocket.accept()
        try:
            auth_raw = await asyncio.wait_for(
                websocket.receive_text(), timeout=_EVENTS_AUTH_TIMEOUT_S
            )
        except asyncio.TimeoutError:
            await websocket.close(code=4008, reason="Authentication timeout.")
            return
        except WebSocketDisconnect:
            return

        auth_str = auth_raw.strip()
        if not auth_str.lower().startswith("bearer "):
            await websocket.close(code=4003, reason="Missing Bearer token.")
            return
        jwt_token = auth_str[7:].strip()
        try:
            auth_ctx = decode_access_token(jwt_token)
        except (InvalidTokenError, HTTPException):
            await websocket.close(code=4003, reason="Invalid or expired Bearer token.")
            return

        async with _open_ws_db(websocket) as db:
            if db is None:
                await websocket.close(code=1011, reason="Database unavailable.")
                return
            sess = await TelephonySessionRepository(db).get_session_by_id(session_id)
            if sess is None:
                await websocket.close(code=4004, reason="Telephony session not found.")
                return
            if sess.user_id != auth_ctx.user_id:
                await websocket.close(code=4003, reason="Forbidden: session belongs to another user.")
                return

        queue = session_event_bus.subscribe(session_id)

    disconnect_task = asyncio.create_task(_watch_ws_disconnect(websocket))
    try:
        while not disconnect_task.done():
            get_task = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait(
                {get_task, disconnect_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if disconnect_task in done:
                get_task.cancel()
                try:
                    await get_task
                except asyncio.CancelledError:
                    pass
                break
            event = get_task.result()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("Session events WebSocket error for session %s", session_id)
        try:
            await websocket.close(code=1011, reason="Internal server error.")
        except Exception:
            pass
    finally:
        if not disconnect_task.done():
            disconnect_task.cancel()
            try:
                await disconnect_task
            except (asyncio.CancelledError, WebSocketDisconnect):
                pass
        if queue is not None:
            session_event_bus.unsubscribe(session_id, queue)
