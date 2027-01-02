from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.core.auth import AuthContext, get_optional_user
from api.core.database import get_db
from api.core.phone import normalize_phone_e164
from api.models.models import User
from api.repositories.user_repository import UserRepository
from api.schemas import (
    TrustedContactCreate,
    TrustedContactRead,
    UserCreate,
    UserRead,
)
from api.security import require_api_key


_HTTP_422 = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422)


def _require_db(db: Optional[AsyncSession] = Depends(get_db)) -> AsyncSession:
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        )
    return db


def _normalize_or_422(raw_phone: str) -> str:
    try:
        return normalize_phone_e164(raw_phone)
    except ValueError as exc:
        raise HTTPException(
            status_code=_HTTP_422,
            detail=str(exc),
        ) from exc


def _enforce_owner(ctx: Optional[AuthContext], user_id: UUID, action: str) -> None:
    if ctx is not None and ctx.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Forbidden: cannot {action} another user's resources.",
        )


# All routes in this router require API-key authentication.
router = APIRouter(
    prefix="/api/users",
    tags=["users"],
    dependencies=[Depends(require_api_key)],
)


@router.post("/", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user(
    user: UserCreate,
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    normalized_phone = _normalize_or_422(user.phone_number)
    repo = UserRepository(db)
    if ctx is not None:
        owner = await repo.get_user_by_id(ctx.user_id)
        if owner is None or owner.phone_number != normalized_phone:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: cannot create a user for another phone number.",
            )

    existing = await repo.get_user_by_phone(normalized_phone)
    if existing:
        raise HTTPException(status_code=400, detail="User with this phone number already exists")
    new_user = await repo.create_user(phone_number=normalized_phone, full_name=user.full_name)
    loaded = await repo.get_user_by_id(new_user.id)
    return loaded or new_user


@router.get("/", response_model=List[UserRead])
async def get_users(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    repo = UserRepository(db)
    if ctx is not None:
        owner = await repo.get_user_by_id(ctx.user_id)
        return [owner] if owner is not None else []
    result = await db.execute(
        select(User)
        .options(selectinload(User.contacts))
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())


@router.get("/{user_id}", response_model=UserRead)
async def get_user(
    user_id: UUID,
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    _enforce_owner(ctx, user_id, "access")
    repo = UserRepository(db)
    user = await repo.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    _enforce_owner(ctx, user_id, "delete")
    repo = UserRepository(db)
    deleted = await repo.delete_user(user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="User not found")


# ── Trusted Contacts ──────────────────────────────────────────────────────────

@router.post("/{user_id}/contacts", response_model=TrustedContactRead, status_code=status.HTTP_201_CREATED)
async def add_trusted_contact(
    user_id: UUID,
    contact: TrustedContactCreate,
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    _enforce_owner(ctx, user_id, "modify")
    normalized_phone = _normalize_or_422(contact.contact_phone)
    repo = UserRepository(db)
    new_contact = await repo.add_trusted_contact(
        user_id=user_id,
        contact_name=contact.contact_name,
        contact_phone=normalized_phone,
        relationship_type=contact.relationship_type,
    )
    if not new_contact:
        raise HTTPException(status_code=404, detail="User not found")
    return new_contact


@router.get("/{user_id}/contacts", response_model=List[TrustedContactRead])
async def get_trusted_contacts(
    user_id: UUID,
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    _enforce_owner(ctx, user_id, "access")
    repo = UserRepository(db)
    user = await repo.get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user.contacts


@router.delete("/contacts/{contact_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trusted_contact(
    contact_id: UUID,
    db: AsyncSession = Depends(_require_db),
    ctx: Optional[AuthContext] = Depends(get_optional_user),
):
    repo = UserRepository(db)
    if ctx is not None:
        deleted = await repo.delete_trusted_contact_for_user(contact_id, ctx.user_id)
    else:
        deleted = await repo.delete_trusted_contact(contact_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Contact not found")
