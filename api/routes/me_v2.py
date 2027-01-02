"""
api/routes/me_v2.py — Strictly tenant-scoped authenticated user profile,
trusted contacts, scan history, and statistics endpoints for Hahlou v2.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.auth import AuthContext, get_current_user
from api.core.database import get_db
from api.core.phone import normalize_phone_e164
from api.models.models import User, Verdict
from api.repositories.scan_repository import ScanRepository
from api.repositories.user_repository import UserRepository
from api.schemas import (
    HistoryStats,
    MeProfileResponse,
    MeUpdateRequest,
    MessageResponse,
    ScanHistoryItemV2,
    ScanHistoryResponseV2,
    StatsResponse,
    TrustedContactCreate,
    TrustedContactRead,
)

_HTTP_422 = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)
router = APIRouter(prefix="/v2/me", tags=["me-v2"])


def _require_db(db: Optional[AsyncSession] = Depends(get_db)) -> AsyncSession:
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        )
    return db


def _build_me_profile(user: User) -> MeProfileResponse:
    active_devices = [d for d in user.devices if d.revoked_at is None]
    return MeProfileResponse(
        id=user.id,
        phone_number=user.phone_number,
        full_name=user.full_name,
        created_at=user.created_at,
        updated_at=user.updated_at,
        contacts=user.contacts,
        devices=active_devices,
    )


@router.get("", response_model=MeProfileResponse)
@router.get("/", response_model=MeProfileResponse, include_in_schema=False)
async def get_me_profile(
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> MeProfileResponse:
    """Return the authenticated user's profile, trusted contacts, and active devices."""
    user = await UserRepository(db).get_user_by_id(ctx.user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return _build_me_profile(user)


@router.patch("", response_model=MeProfileResponse)
@router.patch("/", response_model=MeProfileResponse, include_in_schema=False)
async def update_me_profile(
    req: MeUpdateRequest,
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> MeProfileResponse:
    """Update the authenticated user's profile metadata."""
    user = await UserRepository(db).update_user(ctx.user_id, req.full_name)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return _build_me_profile(user)


@router.get("/contacts", response_model=list[TrustedContactRead])
async def list_me_contacts(
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> list[TrustedContactRead]:
    """List trusted contacts owned by the authenticated user."""
    contacts = await UserRepository(db).get_trusted_contacts(ctx.user_id)
    return [TrustedContactRead.model_validate(c) for c in contacts]


@router.post(
    "/contacts",
    response_model=TrustedContactRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_me_contact(
    req: TrustedContactCreate,
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> TrustedContactRead:
    """Create a trusted contact for the authenticated user with E.164 normalization."""
    try:
        normalized_phone = normalize_phone_e164(req.contact_phone)
    except ValueError as exc:
        raise HTTPException(
            status_code=_HTTP_422,
            detail=str(exc),
        ) from exc

    contact = await UserRepository(db).add_trusted_contact(
        user_id=ctx.user_id,
        contact_name=req.contact_name.strip(),
        contact_phone=normalized_phone,
        relationship_type=req.relationship_type,
    )
    if contact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return TrustedContactRead.model_validate(contact)


@router.delete("/contacts/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_me_contact(
    contact_id: UUID,
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> Response:
    """Delete a trusted contact only if owned by the authenticated user."""
    deleted = await UserRepository(db).delete_trusted_contact_for_user(
        contact_id, ctx.user_id
    )
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/scans", response_model=ScanHistoryResponseV2)
async def list_me_scans(
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None),
    verdict: Optional[Verdict] = Query(default=None),
    language: Optional[str] = Query(default=None),
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> ScanHistoryResponseV2:
    """List cursor-paginated scan history strictly scoped to the authenticated user."""
    scans, next_cursor = await ScanRepository(db).get_history(
        limit=limit,
        cursor=cursor,
        verdict=verdict,
        language=language,
        user_id=ctx.user_id,
    )
    items = [
        ScanHistoryItemV2(
            id=scan.id,
            user_id=scan.user_id,
            session_id=scan.session_id,
            language=scan.language,
            impersonation_risk_score=scan.impersonation_risk_score,
            verdict=scan.verdict.value if hasattr(scan.verdict, "value") else str(scan.verdict),
            audio_sha256=scan.audio_sha256,
            spectral_features=scan.spectral_features,
            scanned_at=scan.scanned_at,
        )
        for scan in scans
    ]
    return ScanHistoryResponseV2(items=items, next_cursor=next_cursor)


@router.delete("/scans", response_model=MessageResponse)
async def delete_me_scans(
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> MessageResponse:
    """Delete scan history owned by the authenticated user."""
    deleted_count = await ScanRepository(db).delete_user_history(ctx.user_id)
    return MessageResponse(message=f"Deleted {deleted_count} scan record(s).")


@router.get("/stats", response_model=StatsResponse)
async def get_me_stats(
    ctx: AuthContext = Depends(get_current_user),
    db: AsyncSession = Depends(_require_db),
) -> StatsResponse:
    """Return aggregate scan statistics scoped strictly to the authenticated user."""
    stats = await ScanRepository(db).get_user_stats(ctx.user_id)
    return StatsResponse(stats=HistoryStats(**stats))
