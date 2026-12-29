"""Tests for Hahlou v2 R3 models, SQLite schema migration, schemas, and repositories."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Coroutine, TypeVar
import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from api.core import database
from api.models.base import Base
from api.models.models import (
    ActionTriggered,
    AudioScan,
    AuditEvent,
    OtpPurpose,
    SessionStatus,
    TelephonySession,
    User,
    Verdict,
)
from api.repositories.auth_repository import AuthRepository
from api.repositories.scan_repository import ScanRepository
from api.repositories.telecom_repository import (
    AuditEventRepository,
    ReputationRepository,
    TelephonySessionRepository,
)
from api.repositories.user_repository import UserRepository
from api.schemas import (
    DetectionResult,
    HistoryEntry,
    MeProfileResponse,
    OtpPurposeEnum,
    OtpRequestV2,
    OtpVerifyV2,
    ReputationLookupResponse,
    ScanHistoryResponseV2,
    SessionActionEnum,
    SessionActionRequest,
    SipIngressWebhook,
    TelephonySessionDetailResponse,
    TokenPairResponseV2,
)

_T = TypeVar("_T")


def _run(coro: Coroutine[object, object, _T]) -> _T:
    return asyncio.run(coro)


async def _make_memory_session_factory() -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    eng = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False)
    return eng, factory


async def _with_session(fn: Callable[[AsyncSession], Coroutine[object, object, None]]) -> None:
    eng, factory = await _make_memory_session_factory()
    try:
        async with factory() as session:
            await fn(session)
            await session.commit()
    finally:
        await eng.dispose()


def test_sqlite_v1_to_v2_schema_migration(tmp_path: Path) -> None:
    """Existing v1 SQLite DBs get R3 tables and columns without losing data."""

    async def scenario() -> None:
        db_path = tmp_path / "v1_hahlou.db"
        eng = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", echo=False)
        try:
            user_id_hex = uuid.uuid4().hex
            sess_id_hex = uuid.uuid4().hex
            scan_id_hex = uuid.uuid4().hex
            audit_id_hex = uuid.uuid4().hex

            async with eng.begin() as conn:
                await conn.execute(
                    text(
                        """
                        CREATE TABLE users (
                            id CHAR(32) NOT NULL PRIMARY KEY,
                            phone_number VARCHAR(20) NOT NULL UNIQUE,
                            full_name VARCHAR(100),
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                        )
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        CREATE TABLE trusted_contacts (
                            id CHAR(32) NOT NULL PRIMARY KEY,
                            user_id CHAR(32),
                            contact_name VARCHAR(100) NOT NULL,
                            contact_phone VARCHAR(20) NOT NULL,
                            relationship VARCHAR(50),
                            FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
                        )
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        CREATE TABLE telephony_sessions (
                            id CHAR(32) NOT NULL PRIMARY KEY,
                            user_id CHAR(32),
                            caller_phone VARCHAR(20),
                            claimed_identity VARCHAR(100),
                            session_status VARCHAR(10),
                            started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            ended_at DATETIME,
                            FOREIGN KEY(user_id) REFERENCES users (id)
                        )
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        CREATE TABLE audio_scans (
                            id CHAR(32) NOT NULL PRIMARY KEY,
                            session_id CHAR(32),
                            language VARCHAR(20),
                            impersonation_risk_score FLOAT NOT NULL,
                            verdict VARCHAR(15) NOT NULL,
                            audio_sha256 VARCHAR(64),
                            spectral_features JSON,
                            scanned_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            FOREIGN KEY(session_id) REFERENCES telephony_sessions (id)
                        )
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        CREATE TABLE audit_events (
                            id CHAR(32) NOT NULL PRIMARY KEY,
                            scan_id CHAR(32),
                            action_triggered VARCHAR(22),
                            payload JSON,
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            FOREIGN KEY(scan_id) REFERENCES audio_scans (id)
                        )
                        """
                    )
                )

                await conn.execute(
                    text(
                        "INSERT INTO users (id, phone_number, full_name) "
                        "VALUES (:id, '+919876543210', 'V1 User')"
                    ),
                    {"id": user_id_hex},
                )
                await conn.execute(
                    text(
                        "INSERT INTO telephony_sessions (id, user_id, caller_phone, session_status) "
                        "VALUES (:id, :uid, '+911122334455', 'active')"
                    ),
                    {"id": sess_id_hex, "uid": user_id_hex},
                )
                await conn.execute(
                    text(
                        "INSERT INTO audio_scans (id, session_id, language, impersonation_risk_score, verdict) "
                        "VALUES (:id, :sid, 'Hindi', 88.5, 'synthetic_clone')"
                    ),
                    {"id": scan_id_hex, "sid": sess_id_hex},
                )
                await conn.execute(
                    text(
                        "INSERT INTO audit_events (id, scan_id, action_triggered) "
                        "VALUES (:id, :scan_id, 'otp_sent')"
                    ),
                    {"id": audit_id_hex, "scan_id": scan_id_hex},
                )

            database.reset_db_state()
            assert database._schema_initialized is False
            await database._ensure_sqlite_schema(target_engine=eng)
            # Second invocation must remain idempotent
            await database._ensure_sqlite_schema(target_engine=eng)

            async with eng.connect() as conn:
                tables = {
                    row[0]
                    for row in (
                        await conn.execute(
                            text("SELECT name FROM sqlite_master WHERE type='table'")
                        )
                    ).fetchall()
                }
                assert {"devices", "refresh_tokens", "otp_challenges"}.issubset(tables)

                async def cols(tbl: str) -> set[str]:
                    res = await conn.execute(text(f"PRAGMA table_info({tbl})"))
                    return {r[1] for r in res.fetchall()}

                assert "updated_at" in await cols("users")
                assert {
                    "carrier_call_id",
                    "stir_shaken_attestation",
                    "forwarding_diversion",
                    "metadata_json",
                }.issubset(await cols("telephony_sessions"))
                assert "user_id" in await cols("audio_scans")
                assert {"user_id", "session_id"}.issubset(await cols("audit_events"))

            factory = async_sessionmaker(bind=eng, expire_on_commit=False)
            async with factory() as session:
                users = (await session.execute(select(User))).scalars().all()
                assert len(users) == 1
                assert users[0].full_name == "V1 User"
                scans = (await session.execute(select(AudioScan))).scalars().all()
                assert len(scans) == 1
                assert scans[0].user_id is None
                sessions = (await session.execute(select(TelephonySession))).scalars().all()
                assert len(sessions) == 1
                assert sessions[0].carrier_call_id is None
                events = (await session.execute(select(AuditEvent))).scalars().all()
                assert len(events) == 1
                assert events[0].session_id is None
        finally:
            database.reset_db_state()
            await eng.dispose()

    _run(scenario())


def test_auth_repository_device_and_refresh_rotation() -> None:
    """Device upserts are idempotent and refresh token reuse revokes the family."""

    async def scenario(db: AsyncSession) -> None:
        user_repo = UserRepository(db)
        auth_repo = AuthRepository(db)

        user = await user_repo.create_user("+919000000001", "Alice")
        dev1 = await auth_repo.upsert_device(
            user_id=user.id,
            platform="android",
            device_fingerprint="fp-device-1",
            attestation_key_id="att-1",
            push_token="fcm-1",
        )
        dev2 = await auth_repo.upsert_device(
            user_id=user.id,
            platform="android",
            device_fingerprint="fp-device-1",
            push_token="fcm-2",
        )
        assert dev1.id == dev2.id
        fetched_dev = await auth_repo.get_device(dev1.id)
        assert fetched_dev is not None
        assert fetched_dev.push_token == "fcm-2"
        assert fetched_dev.attestation_key_id == "att-1"

        now = datetime.now(timezone.utc)
        fam_a = uuid.uuid4()
        fam_b = uuid.uuid4()

        tok_a1 = await auth_repo.create_refresh_token(
            user_id=user.id,
            device_id=dev1.id,
            family_id=fam_a,
            token_hash="hash_a1",
            expires_at=now + timedelta(days=7),
        )
        tok_b1 = await auth_repo.create_refresh_token(
            user_id=user.id,
            device_id=dev1.id,
            family_id=fam_b,
            token_hash="hash_b1",
            expires_at=now + timedelta(days=7),
        )

        # Normal rotation: tok_a1 -> tok_a2
        old_a1, new_a2, reuse = await auth_repo.rotate_refresh_token(
            token_hash="hash_a1",
            new_token_hash="hash_a2",
            new_expires_at=now + timedelta(days=7),
        )
        assert reuse is False
        assert old_a1 is not None and old_a1.rotated_at is not None
        assert new_a2 is not None and new_a2.family_id == fam_a

        # Reuse attack: replay already-rotated tok_a1 -> revokes entire fam_a (including tok_a2)
        replayed, issued, reuse_detected = await auth_repo.rotate_refresh_token(
            token_hash="hash_a1",
            new_token_hash="hash_a3",
            new_expires_at=now + timedelta(days=7),
        )
        assert reuse_detected is True
        assert issued is None
        assert replayed is not None and replayed.revoked_at is not None

        refetched_a2 = await auth_repo.get_refresh_token_by_hash("hash_a2")
        assert refetched_a2 is not None and refetched_a2.revoked_at is not None

        # Separate token family remains unaffected
        refetched_b1 = await auth_repo.get_refresh_token_by_hash("hash_b1")
        assert refetched_b1 is not None and refetched_b1.revoked_at is None
        assert tok_a1.family_id != tok_b1.family_id

        # Expired unrotated token cannot rotate
        await auth_repo.create_refresh_token(
            user_id=user.id,
            device_id=dev1.id,
            family_id=uuid.uuid4(),
            token_hash="hash_expired",
            expires_at=now - timedelta(minutes=1),
        )
        exp_old, exp_new, exp_reuse = await auth_repo.rotate_refresh_token(
            token_hash="hash_expired",
            new_token_hash="hash_expired_2",
            new_expires_at=now + timedelta(days=7),
        )
        assert exp_old is not None and exp_new is None and exp_reuse is False

        # Unknown token hash
        missing_old, missing_new, missing_reuse = await auth_repo.rotate_refresh_token(
            token_hash="nonexistent",
            new_token_hash="hash_x",
            new_expires_at=now + timedelta(days=7),
        )
        assert (missing_old, missing_new, missing_reuse) == (None, None, False)

        # Explicit logout revocation
        assert await auth_repo.revoke_refresh_token_by_hash("hash_b1") is True
        assert await auth_repo.revoke_refresh_token_by_hash("hash_b1") is False

    _run(_with_session(scenario))


def test_auth_repository_otp_challenges() -> None:
    """OTP challenges track attempts, delivery status, expiry, and atomic verification."""

    async def scenario(db: AsyncSession) -> None:
        user = await UserRepository(db).create_user("+919000000002", "Bob")
        auth_repo = AuthRepository(db)
        now = datetime.now(timezone.utc)

        # Expired challenge
        await auth_repo.create_otp_challenge(
            purpose=OtpPurpose.login,
            phone_e164="+919000000002",
            code_hmac="hmac_expired",
            expires_at=now - timedelta(seconds=10),
            user_id=user.id,
        )
        # Active login challenge
        active = await auth_repo.create_otp_challenge(
            purpose=OtpPurpose.login,
            phone_e164="+919000000002",
            code_hmac="hmac_active",
            expires_at=now + timedelta(minutes=5),
            user_id=user.id,
            dlt_template_id="DLT-1001",
        )
        # Different purpose challenge should not shadow login challenge
        await auth_repo.create_otp_challenge(
            purpose=OtpPurpose.caller_challenge,
            phone_e164="+919000000002",
            code_hmac="hmac_caller",
            expires_at=now + timedelta(minutes=5),
        )

        latest = await auth_repo.get_latest_active_otp("+919000000002", OtpPurpose.login)
        assert latest is not None
        assert latest.id == active.id

        assert await auth_repo.increment_otp_attempts(active.id) == 1
        assert await auth_repo.increment_otp_attempts(active.id) == 2

        await auth_repo.update_otp_delivery(active.id, "delivered", provider_message_id="msg-42")
        fetched = await auth_repo.get_otp_challenge(active.id)
        assert fetched is not None
        assert fetched.delivery_status == "delivered"
        assert fetched.provider_message_id == "msg-42"

        verified = await auth_repo.mark_otp_verified(active.id)
        assert verified is not None and verified.verified_at is not None
        # Second verification attempt must fail atomically
        assert await auth_repo.mark_otp_verified(active.id) is None
        assert await auth_repo.get_latest_active_otp("+919000000002", OtpPurpose.login) is None

    _run(_with_session(scenario))


def test_telecom_audit_and_reputation_repositories() -> None:
    """Telephony sessions, audit events, and privacy-preserving reputation lookup."""

    async def scenario(db: AsyncSession) -> None:
        user_repo = UserRepository(db)
        sess_repo = TelephonySessionRepository(db)
        audit_repo = AuditEventRepository(db)
        scan_repo = ScanRepository(db)
        rep_repo = ReputationRepository(db)

        user_a = await user_repo.create_user("+919111111111", "User A")
        user_b = await user_repo.create_user("+919222222222", "User B")
        await user_repo.add_trusted_contact(
            user_id=user_a.id,
            contact_name="Mom",
            contact_phone="+91 98765-43210",
            relationship_type="family",
        )
        await user_repo.add_trusted_contact(
            user_id=user_a.id,
            contact_name="Dad",
            contact_phone="+919876500000",
            relationship_type="family",
        )

        # Clean trusted contact lookup
        clean_rep = await rep_repo.lookup_caller(user_a.id, "+919876500000")
        assert clean_rep == {
            "caller_phone_e164": "+919876500000",
            "is_trusted_contact": True,
            "prior_synthetic_clone_count": 0,
            "prior_call_blocked_count": 0,
            "risk_tier": "trusted",
        }

        # User B creates a session from a number matching user_a's trusted contact
        sess_b = await sess_repo.create_session(
            user_id=user_b.id,
            caller_phone="+919876543210",
            claimed_identity="Mom",
            carrier_call_id="sip-call-001",
            stir_shaken_attestation="B",
            forwarding_diversion="none",
            metadata_json={"codec": "amr-wb"},
        )
        assert (await sess_repo.get_by_carrier_call_id("sip-call-001")).id == sess_b.id
        assert len(await sess_repo.list_sessions_for_user(user_b.id)) == 1
        assert len(await sess_repo.list_sessions_for_user(user_a.id)) == 0

        # Call-level audit event before scan exists (scan_id=None)
        ev1 = await audit_repo.log_event(
            action_triggered=ActionTriggered.otp_sent,
            payload={"channel": "sms"},
            scan_id=None,
            user_id=user_b.id,
            session_id=sess_b.id,
        )
        assert ev1.scan_id is None

        scan_b = await scan_repo.create_scan(
            impersonation_risk_score=94.0,
            verdict=Verdict.synthetic_clone,
            language="Hindi",
            session_id=sess_b.id,
            user_id=user_b.id,
        )
        await audit_repo.log_event(
            action_triggered=ActionTriggered.call_blocked,
            payload={"reason": "cloned_voice"},
            scan_id=scan_b.id,
            user_id=user_b.id,
            session_id=sess_b.id,
        )

        # Tenant isolation on session + audit events
        assert await sess_repo.get_session_for_user(sess_b.id, user_a.id) is None
        owned = await sess_repo.get_session_for_user(sess_b.id, user_b.id)
        assert owned is not None
        assert len(owned.scans) == 1
        assert len(owned.audit_events) == 2

        assert await audit_repo.list_events_for_session(sess_b.id, user_id=user_a.id) == []
        assert len(await audit_repo.list_events_for_session(sess_b.id, user_id=user_b.id)) == 2

        # Status transitions
        challenged = await sess_repo.transition_status(sess_b.id, SessionStatus.challenged)
        assert challenged is not None
        assert challenged.session_status == SessionStatus.challenged
        assert challenged.ended_at is None

        terminated = await sess_repo.transition_status(sess_b.id, SessionStatus.terminated)
        assert terminated is not None
        assert terminated.session_status == SessionStatus.terminated
        assert terminated.ended_at is not None

        # Reputation lookup aggregates counts without leaking user_b PII
        rep_a = await rep_repo.lookup_caller(user_a.id, "9876543210")
        assert rep_a["is_trusted_contact"] is True
        assert rep_a["prior_synthetic_clone_count"] == 1
        assert rep_a["prior_call_blocked_count"] == 1
        assert rep_a["risk_tier"] == "high_risk"
        assert set(rep_a.keys()) == {
            "caller_phone_e164",
            "is_trusted_contact",
            "prior_synthetic_clone_count",
            "prior_call_blocked_count",
            "risk_tier",
        }

        rep_b = await rep_repo.lookup_caller(user_b.id, "+919876543210")
        assert rep_b["is_trusted_contact"] is False
        assert rep_b["risk_tier"] == "high_risk"

    _run(_with_session(scenario))


def test_scan_repository_tenant_isolation_and_stats() -> None:
    """Scans, stats, and deletes are strictly isolated by user_id."""

    async def scenario(db: AsyncSession) -> None:
        user_repo = UserRepository(db)
        scan_repo = ScanRepository(db)
        audit_repo = AuditEventRepository(db)

        user_a = await user_repo.create_user("+919333333333", "Tenant A")
        user_b = await user_repo.create_user("+919444444444", "Tenant B")

        s_a1 = await scan_repo.create_scan(92.0, Verdict.synthetic_clone, "Hindi", user_id=user_a.id)
        await scan_repo.create_scan(85.0, Verdict.synthetic_clone, "Tamil", user_id=user_a.id)
        await scan_repo.create_scan(15.0, Verdict.genuine, "Hindi", user_id=user_a.id)
        await scan_repo.create_scan(55.0, Verdict.suspicious, "English", user_id=user_a.id)

        await scan_repo.create_scan(10.0, Verdict.genuine, "Hindi", user_id=user_b.id)
        await scan_repo.create_scan(70.0, Verdict.synthetic_clone, "English", user_id=None)

        # Cursor pagination scoped to user_a
        page1, cursor1 = await scan_repo.get_history(limit=2, user_id=user_a.id)
        assert len(page1) == 2
        assert cursor1 is not None
        assert all(s.user_id == user_a.id for s in page1)

        page2, cursor2 = await scan_repo.get_history(limit=2, cursor=cursor1, user_id=user_a.id)
        assert len(page2) == 2
        assert all(s.user_id == user_a.id for s in page2)
        assert {s.id for s in page1}.isdisjoint({s.id for s in page2})

        page3, cursor3 = await scan_repo.get_history(limit=2, cursor=cursor2, user_id=user_a.id)
        assert page3 == []
        assert cursor3 is None

        stats_a = await scan_repo.get_user_stats(user_a.id)
        assert stats_a == {
            "total": 4,
            "ai_detected": 2,
            "human_detected": 1,
            "uncertain": 1,
            "ai_detection_rate": 50.0,
            "avg_confidence": 61.8,
        }
        stats_b = await scan_repo.get_user_stats(user_b.id)
        assert stats_b["total"] == 1
        assert stats_b["human_detected"] == 1

        # Deleting user_a history unlinks audit_events and leaves user_b intact
        ev = await audit_repo.log_event(
            action_triggered=ActionTriggered.none,
            scan_id=s_a1.id,
            user_id=user_a.id,
        )
        deleted_count = await scan_repo.delete_user_history(user_a.id)
        assert deleted_count == 4
        assert (await scan_repo.get_user_stats(user_a.id))["total"] == 0

        await db.refresh(ev)
        assert ev.scan_id is None

        b_scans, _ = await scan_repo.get_history(limit=10, user_id=user_b.id)
        assert len(b_scans) == 1
        all_scans, _ = await scan_repo.get_history(limit=10)
        assert len(all_scans) == 2  # user_b's scan + anonymous scan

    _run(_with_session(scenario))


def test_user_repository_v2_methods() -> None:
    """UserRepository supports get-or-create, profile updates, and scoped contact deletes."""

    async def scenario(db: AsyncSession) -> None:
        repo = UserRepository(db)

        user_a, created1 = await repo.get_or_create_user_by_phone("+919555555555", "Initial")
        assert created1 is True
        user_a_again, created2 = await repo.get_or_create_user_by_phone("+919555555555", "Ignored")
        assert created2 is False
        assert user_a.id == user_a_again.id

        updated = await repo.update_user(user_a.id, "Updated Name")
        assert updated is not None and updated.full_name == "Updated Name"
        assert await repo.update_user(uuid.uuid4(), "Missing") is None

        user_b = await repo.create_user("+919666666666", "User B")
        contact = await repo.add_trusted_contact(
            user_id=user_a.id,
            contact_name="Sister",
            contact_phone="+91 98111-22334",
            relationship_type="sibling",
        )
        assert contact is not None

        assert await repo.is_trusted_phone_for_user(user_a.id, "+919811122334") is True
        assert await repo.is_trusted_phone_for_user(user_a.id, "9811122334") is True
        assert await repo.is_trusted_phone_for_user(user_a.id, "09811122334") is True
        assert await repo.is_trusted_phone_for_user(user_a.id, "+19811122334") is False

        # Cross-tenant delete must fail and preserve contact
        assert await repo.delete_trusted_contact_for_user(contact.id, user_b.id) is False
        assert len(await repo.get_trusted_contacts(user_a.id)) == 1

        # Owner delete succeeds
        assert await repo.delete_trusted_contact_for_user(contact.id, user_a.id) is True
        assert len(await repo.get_trusted_contacts(user_a.id)) == 0

    _run(_with_session(scenario))


def test_schemas_v1_and_v2_validation() -> None:
    """Backward-compatible v1 schemas and new R3 v2 schemas validate properly."""
    det = DetectionResult(
        filename="sample.wav",
        verdict="Human",
        probability=0.08,
        confidence_pct=92.0,
        risk_band="LOW RISK",
        risk_level="low",
        duration_s=2.5,
        is_ai=False,
        model_loaded=True,
    )
    assert det.scoring_mode == "robust_median_logit"
    assert det.n_windows == 1

    hist_int = HistoryEntry(
        id=1,
        timestamp="2026-12-29T10:00:00Z",
        filename="a.wav",
        verdict="Human",
        confidence_pct=95.0,
        risk_band="LOW RISK",
        probability=0.05,
    )
    hist_uuid = HistoryEntry(
        id=str(uuid.uuid4()),
        timestamp=None,
        filename="b.wav",
        verdict="genuine",
        confidence_pct=12.0,
        risk_band="LOW RISK",
        probability=0.12,
    )
    assert hist_int.id == 1 and isinstance(hist_uuid.id, str)

    otp_req = OtpRequestV2(phone_e164="+919876543210", purpose=OtpPurposeEnum.login)
    otp_ver = OtpVerifyV2(phone_e164=otp_req.phone_e164, code="123456", platform="android")
    tok_pair = TokenPairResponseV2(access_token="acc", refresh_token="r" * 32, expires_in_s=900)
    assert otp_ver.purpose == OtpPurposeEnum.login
    assert tok_pair.token_type == "bearer"

    me = MeProfileResponse(id=uuid.uuid4(), phone_number="+919876543210", full_name="Test")
    scans = ScanHistoryResponseV2(items=[], next_cursor=None)
    sip = SipIngressWebhook(
        carrier_call_id="call-1",
        caller_phone="+919999999999",
        callee_phone="+919876543210",
    )
    action = SessionActionRequest(action=SessionActionEnum.challenge_otp)
    detail = TelephonySessionDetailResponse(id=uuid.uuid4(), session_status="active")
    rep = ReputationLookupResponse(caller_phone_e164="+919999999999")
    assert me.contacts == []
    assert scans.items == []
    assert sip.carrier_call_id == "call-1"
    assert action.action == SessionActionEnum.challenge_otp
    assert detail.audit_events == []
    assert rep.risk_tier == "unknown"
