"""
api/schemas.py — Pydantic request/response models for the Hahlou API.

All API contracts are defined here as a single source of truth.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any, Optional, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


# ── Detection ──────────────────────────────────────────────────────────────


class DetectionResult(BaseModel):
    """Response payload for POST /analyze."""

    filename: str = Field(..., description="Original uploaded file name")
    verdict: str = Field(
        ..., description="Human-readable verdict: 'AI-Generated', 'Human', or 'UNCERTAIN'"
    )
    probability: float = Field(
        ..., ge=0.0, le=1.0, description="P(AI-generated) in [0, 1]"
    )
    confidence_pct: float = Field(
        ..., ge=0.0, le=100.0, description="Confidence percentage (0–100)"
    )
    risk_band: str = Field(
        ..., description="Risk band label (e.g. 'HIGH RISK — very likely AI-generated')"
    )
    risk_level: str = Field(
        ..., description="Short risk level: 'high', 'suspicious', 'uncertain', or 'low'"
    )
    duration_s: float = Field(
        ..., description="Actual audio clip duration in seconds"
    )
    is_ai: bool = Field(
        ..., description="True if verdict contains 'AI-Generated'"
    )
    model_loaded: bool = Field(
        ..., description="Whether the ONNX model was actually used (False = random fallback)"
    )
    prob_ai: Optional[float] = Field(
        default=None, ge=0.0, le=1.0, description="Calibrated P(AI-generated) in [0, 1]"
    )
    risk_css: Optional[str] = Field(
        default=None, description="UI CSS class for risk severity"
    )
    scoring_mode: str = Field(
        default="robust_median_logit", description="Scoring pipeline mode"
    )
    calibrated: bool = Field(
        default=False, description="Whether Platt calibration was applied"
    )
    n_windows: int = Field(
        default=1, ge=0, description="Number of scored speech windows"
    )
    regime: str = Field(
        default="wideband_clean", description="Detected acoustic channel regime"
    )


# ── History ────────────────────────────────────────────────────────────────


class HistoryEntry(BaseModel):
    """A single detection history record."""

    id: Union[str, int] = Field(..., description="Record ID (UUID string or integer)")
    timestamp: Optional[str] = Field(
        default=None, description="ISO-formatted detection timestamp"
    )
    filename: str
    verdict: str
    confidence_pct: float
    risk_band: str
    probability: float


class HistoryResponse(BaseModel):
    """Response payload for GET /api/history."""

    total: int = Field(..., description="Total number of history records")
    entries: list[HistoryEntry] = Field(
        default_factory=list, description="List of history entries (newest first)"
    )


class HistoryStats(BaseModel):
    """Aggregate statistics from detection history."""

    total: int = 0
    ai_detected: int = 0
    human_detected: int = 0
    uncertain: int = 0
    ai_detection_rate: float = 0.0
    avg_confidence: float = 0.0


class StatsResponse(BaseModel):
    """Response payload for GET /api/stats."""

    stats: HistoryStats


class MessageResponse(BaseModel):
    """Generic message response."""

    message: str


# ── Health ─────────────────────────────────────────────────────────────────


class HealthResponse(BaseModel):
    """Response payload for GET /api/health."""

    status: str = Field(..., description="'healthy' or 'degraded'")
    model_loaded: bool = Field(
        ..., description="Whether the ONNX model is loaded and ready"
    )
    model_error: Optional[str] = Field(
        None, description="Error message if model failed to load"
    )
    version: str = Field(default="1.0.0", description="API version")
    uptime_s: float = Field(..., description="Server uptime in seconds")


# ── Users & Contacts ────────────────────────────────────────────────────────


class TrustedContactBase(BaseModel):
    contact_name: str
    contact_phone: str
    relationship_type: Optional[str] = None


class TrustedContactCreate(TrustedContactBase):
    pass


class TrustedContactRead(TrustedContactBase):
    id: UUID
    user_id: UUID

    model_config = ConfigDict(from_attributes=True)


class UserBase(BaseModel):
    phone_number: str
    full_name: Optional[str] = None


class UserCreate(UserBase):
    pass


class UserRead(UserBase):
    id: UUID
    created_at: datetime
    updated_at: Optional[datetime] = None
    contacts: list[TrustedContactRead] = []

    model_config = ConfigDict(from_attributes=True)


# ── R3 Auth v2 ─────────────────────────────────────────────────────────────


class OtpPurposeEnum(str, enum.Enum):
    login = "login"
    caller_challenge = "caller_challenge"
    trusted_circle_verify = "trusted_circle_verify"


class OtpRequestV2(BaseModel):
    phone_e164: str = Field(..., min_length=8, max_length=20)
    purpose: OtpPurposeEnum = Field(default=OtpPurposeEnum.login)
    session_id: Optional[UUID] = Field(default=None)


class OtpRequestResponseV2(BaseModel):
    challenge_id: UUID
    purpose: OtpPurposeEnum
    delivery_status: str
    expires_in_s: int = Field(..., ge=0)
    resend_after_s: int = Field(default=30, ge=0)


class OtpVerifyV2(BaseModel):
    challenge_id: Optional[UUID] = None
    phone_e164: str = Field(..., min_length=8, max_length=20)
    code: str = Field(..., min_length=4, max_length=12)
    purpose: OtpPurposeEnum = Field(default=OtpPurposeEnum.login)
    platform: Optional[str] = Field(default=None, max_length=20)
    device_fingerprint: Optional[str] = Field(default=None, max_length=128)
    attestation_key_id: Optional[str] = Field(default=None, max_length=256)
    push_token: Optional[str] = Field(default=None, max_length=512)


class DeviceReadV2(BaseModel):
    id: UUID
    user_id: UUID
    platform: str
    device_fingerprint: str
    attestation_key_id: Optional[str] = None
    push_token: Optional[str] = None
    created_at: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TokenPairResponseV2(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_s: int
    refresh_expires_in_s: Optional[int] = None
    user_id: Optional[UUID] = None
    device_id: Optional[UUID] = None
    is_new_user: bool = False


class RefreshRequestV2(BaseModel):
    refresh_token: str = Field(..., min_length=16)
    device_fingerprint: Optional[str] = Field(default=None, max_length=128)


class LogoutRequestV2(BaseModel):
    refresh_token: Optional[str] = None
    revoke_all_devices: bool = False


class WsTicketResponseV2(BaseModel):
    ticket: str
    expires_in_s: int


# ── R3 Me / Profile ────────────────────────────────────────────────────────


class MeProfileResponse(BaseModel):
    id: UUID
    phone_number: str
    full_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    contacts: list[TrustedContactRead] = Field(default_factory=list)
    devices: list[DeviceReadV2] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class MeUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=100)


# ── R3 Scans v2 ────────────────────────────────────────────────────────────


class ScanHistoryItemV2(BaseModel):
    id: UUID
    user_id: Optional[UUID] = None
    session_id: Optional[UUID] = None
    language: Optional[str] = None
    impersonation_risk_score: float
    verdict: str
    audio_sha256: Optional[str] = None
    spectral_features: Optional[dict[str, Any]] = None
    scanned_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ScanHistoryResponseV2(BaseModel):
    items: list[ScanHistoryItemV2] = Field(default_factory=list)
    next_cursor: Optional[str] = None


# ── R3 Telecom & Audit ─────────────────────────────────────────────────────


class SipIngressWebhook(BaseModel):
    carrier_call_id: str = Field(..., min_length=1, max_length=128)
    caller_phone: str = Field(..., min_length=4, max_length=20)
    callee_phone: str = Field(..., min_length=4, max_length=20)
    claimed_identity: Optional[str] = Field(default=None, max_length=100)
    stir_shaken_attestation: Optional[str] = Field(default=None, max_length=8)
    forwarding_diversion: Optional[str] = Field(default=None, max_length=64)
    metadata: Optional[dict[str, Any]] = None


class SipIngressResponse(BaseModel):
    session_id: UUID
    user_id: Optional[UUID] = None
    carrier_call_id: str
    session_status: str
    is_trusted_contact: bool = False
    recommended_action: str = "monitor"


class CallEventWebhook(BaseModel):
    carrier_call_id: str = Field(..., min_length=1, max_length=128)
    event_type: str = Field(..., min_length=1, max_length=64)
    timestamp: Optional[datetime] = None
    payload: Optional[dict[str, Any]] = None


class SessionActionEnum(str, enum.Enum):
    challenge_otp = "challenge_otp"
    alert_trusted_circle = "alert_trusted_circle"
    block_call = "block_call"
    mark_cleared = "mark_cleared"
    terminate = "terminate"


class SessionActionRequest(BaseModel):
    action: SessionActionEnum
    reason: Optional[str] = Field(default=None, max_length=256)
    target_phone: Optional[str] = Field(default=None, max_length=20)
    metadata: Optional[dict[str, Any]] = None


class AuditEventRead(BaseModel):
    id: UUID
    scan_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    session_id: Optional[UUID] = None
    action_triggered: str
    payload: Optional[dict[str, Any]] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TelephonySessionRead(BaseModel):
    id: UUID
    user_id: Optional[UUID] = None
    caller_phone: Optional[str] = None
    claimed_identity: Optional[str] = None
    carrier_call_id: Optional[str] = None
    stir_shaken_attestation: Optional[str] = None
    forwarding_diversion: Optional[str] = None
    metadata_json: Optional[dict[str, Any]] = None
    session_status: str
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class TelephonySessionDetailResponse(TelephonySessionRead):
    scans: list[ScanHistoryItemV2] = Field(default_factory=list)
    audit_events: list[AuditEventRead] = Field(default_factory=list)


class ReputationLookupRequest(BaseModel):
    caller_phone_e164: str = Field(..., min_length=4, max_length=20)


class ReputationLookupResponse(BaseModel):
    caller_phone_e164: str
    is_trusted_contact: bool = False
    prior_synthetic_clone_count: int = 0
    prior_call_blocked_count: int = 0
    risk_tier: str = "unknown"
