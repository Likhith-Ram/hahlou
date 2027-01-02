import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Enum, Float, ForeignKey, Integer, JSON, String, Uuid
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from .base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SessionStatus(str, enum.Enum):
    active = "active"
    challenged = "challenged"
    terminated = "terminated"
    cleared = "cleared"


class Verdict(str, enum.Enum):
    genuine = "genuine"
    suspicious = "suspicious"
    synthetic_clone = "synthetic_clone"


class ActionTriggered(str, enum.Enum):
    otp_sent = "otp_sent"
    trusted_circle_alerted = "trusted_circle_alerted"
    call_blocked = "call_blocked"
    none = "none"


class OtpPurpose(str, enum.Enum):
    login = "login"
    caller_challenge = "caller_challenge"
    trusted_circle_verify = "trusted_circle_verify"


class User(Base):
    __tablename__ = "users"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone_number = Column(String(20), unique=True, index=True, nullable=False)
    full_name = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=func.now(), nullable=True)

    contacts = relationship("TrustedContact", back_populates="user", cascade="all, delete-orphan")
    sessions = relationship("TelephonySession", back_populates="user", cascade="all, delete-orphan")
    devices = relationship("Device", back_populates="user", cascade="all, delete-orphan")
    refresh_tokens = relationship("RefreshToken", back_populates="user", cascade="all, delete-orphan")


class TrustedContact(Base):
    __tablename__ = "trusted_contacts"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    contact_name = Column(String(100), nullable=False)
    contact_phone = Column(String(20), nullable=False)
    relationship_type = Column("relationship", String(50), nullable=True)

    user = relationship("User", back_populates="contacts")


class TelephonySession(Base):
    __tablename__ = "telephony_sessions"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id"))
    caller_phone = Column(String(20), index=True)
    claimed_identity = Column(String(100), nullable=True)
    carrier_call_id = Column(String(128), index=True, nullable=True)
    stir_shaken_attestation = Column(String(8), nullable=True)
    forwarding_diversion = Column(String(64), nullable=True)
    metadata_json = Column(JSON, nullable=True)
    session_status = Column(Enum(SessionStatus), default=SessionStatus.active)
    started_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    ended_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="sessions")
    scans = relationship("AudioScan", back_populates="session")
    audit_events = relationship("AuditEvent", back_populates="session", cascade="all, delete-orphan")


class AudioScan(Base):
    __tablename__ = "audio_scans"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(Uuid(as_uuid=True), ForeignKey("telephony_sessions.id"), nullable=True)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True)
    language = Column(String(20), nullable=True, index=True)
    impersonation_risk_score = Column(Float, nullable=False)
    verdict = Column(Enum(Verdict), nullable=False, index=True)
    audio_sha256 = Column(String(64), index=True)
    spectral_features = Column(JSON, nullable=True)
    scanned_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True)

    session = relationship("TelephonySession", back_populates="scans")
    user = relationship("User", foreign_keys=[user_id])
    audit_events = relationship("AuditEvent", back_populates="scan", cascade="all, delete-orphan")


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scan_id = Column(Uuid(as_uuid=True), ForeignKey("audio_scans.id"), nullable=True)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True)
    session_id = Column(Uuid(as_uuid=True), ForeignKey("telephony_sessions.id", ondelete="CASCADE"), index=True, nullable=True)
    action_triggered = Column(Enum(ActionTriggered), default=ActionTriggered.none)
    payload = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())

    scan = relationship("AudioScan", back_populates="audit_events")
    session = relationship("TelephonySession", back_populates="audit_events")


class Device(Base):
    __tablename__ = "devices"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    platform = Column(String(20), nullable=False)
    device_fingerprint = Column(String(128), index=True, nullable=False)
    attestation_key_id = Column(String(256), nullable=True)
    push_token = Column(String(512), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    last_seen_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="devices")
    refresh_tokens = relationship("RefreshToken", back_populates="device", cascade="all, delete-orphan")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    device_id = Column(Uuid(as_uuid=True), ForeignKey("devices.id", ondelete="CASCADE"), nullable=True)
    family_id = Column(Uuid(as_uuid=True), index=True, nullable=False)
    token_hash = Column(String(64), unique=True, index=True, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    rotated_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())

    user = relationship("User", back_populates="refresh_tokens")
    device = relationship("Device", back_populates="refresh_tokens")


class OtpChallenge(Base):
    __tablename__ = "otp_challenges"

    id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    purpose = Column(Enum(OtpPurpose), nullable=False)
    phone_e164 = Column(String(20), index=True, nullable=False)
    code_hmac = Column(String(64), nullable=False)
    user_id = Column(Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    session_id = Column(Uuid(as_uuid=True), ForeignKey("telephony_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    attempts = Column(Integer, default=0, nullable=False)
    resend_count = Column(Integer, default=0, nullable=False)
    delivery_status = Column(String(32), default="pending", nullable=False)
    dlt_template_id = Column(String(64), nullable=True)
    provider_message_id = Column(String(128), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    last_sent_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, server_default=func.now())

    user = relationship("User", foreign_keys=[user_id])
    session = relationship("TelephonySession", foreign_keys=[session_id])
