from datetime import datetime, timezone
import re
from typing import List, Optional, Set, Tuple
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from api.models.models import TrustedContact, User


def phone_variants(phone: str) -> Set[str]:
    """Return normalized comparison forms for E.164 and local Indian numbers."""
    raw = re.sub(r"[^\d+]", "", (phone or "").strip())
    if not raw:
        return set()
    if raw.startswith("00"):
        raw = "+" + raw[2:]
    # Strip any stray '+' not at index 0
    if "+" in raw[1:]:
        raw = ("+" if raw.startswith("+") else "") + raw.replace("+", "")

    variants: Set[str] = {raw}
    digits = raw.lstrip("+")
    if not digits:
        return set()

    if not raw.startswith("+"):
        if len(digits) == 10:
            variants.add(f"+91{digits}")
        elif len(digits) == 11 and digits.startswith("0"):
            variants.add(digits[1:])
            variants.add(f"+91{digits[1:]}")
        elif len(digits) == 12 and digits.startswith("91"):
            variants.add(f"+{digits}")
    return variants


class UserRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_user(self, phone_number: str, full_name: Optional[str] = None) -> User:
        user = User(phone_number=phone_number, full_name=full_name)
        self.db.add(user)
        await self.db.flush()
        return user

    async def get_user_by_id(self, user_id: UUID) -> Optional[User]:
        result = await self.db.execute(
            select(User)
            .options(selectinload(User.contacts), selectinload(User.devices))
            .where(User.id == user_id)
        )
        return result.scalars().first()

    async def get_user_by_phone(self, phone_number: str) -> Optional[User]:
        result = await self.db.execute(
            select(User)
            .options(selectinload(User.contacts), selectinload(User.devices))
            .where(User.phone_number == phone_number)
        )
        return result.scalars().first()

    async def get_all_users(self, limit: int = 20, offset: int = 0) -> List[User]:
        result = await self.db.execute(
            select(User).limit(limit).offset(offset)
        )
        return list(result.scalars().all())

    async def update_user(self, user_id: UUID, full_name: Optional[str]) -> Optional[User]:
        user = await self.get_user_by_id(user_id)
        if not user:
            return None
        user.full_name = full_name
        user.updated_at = datetime.now(timezone.utc)
        await self.db.flush()
        await self.db.refresh(user, attribute_names=["full_name", "updated_at"])
        return user

    async def get_or_create_user_by_phone(
        self,
        phone_number: str,
        full_name: Optional[str] = None,
    ) -> Tuple[User, bool]:
        """Return ``(user, created)`` idempotently for the given phone number."""
        existing = await self.get_user_by_phone(phone_number)
        if existing is not None:
            return existing, False

        user = User(phone_number=phone_number, full_name=full_name)
        try:
            async with self.db.begin_nested():
                self.db.add(user)
                await self.db.flush()
        except IntegrityError:
            fetched = await self.get_user_by_phone(phone_number)
            if fetched is not None:
                return fetched, False
            raise

        loaded = await self.get_user_by_id(user.id)
        return (loaded or user), True

    async def delete_user(self, user_id: UUID) -> bool:
        user = await self.get_user_by_id(user_id)
        if not user:
            return False
        await self.db.delete(user)
        await self.db.flush()
        return True

    # Trusted Contacts
    async def add_trusted_contact(
        self,
        user_id: UUID,
        contact_name: str,
        contact_phone: str,
        relationship_type: Optional[str] = None,
    ) -> Optional[TrustedContact]:
        user = await self.get_user_by_id(user_id)
        if not user:
            return None

        contact = TrustedContact(
            user_id=user_id,
            contact_name=contact_name,
            contact_phone=contact_phone,
            relationship_type=relationship_type,
        )
        self.db.add(contact)
        await self.db.flush()
        return contact

    async def get_trusted_contacts(self, user_id: UUID) -> List[TrustedContact]:
        result = await self.db.execute(
            select(TrustedContact).where(TrustedContact.user_id == user_id)
        )
        return list(result.scalars().all())

    async def delete_trusted_contact(self, contact_id: UUID) -> bool:
        result = await self.db.execute(
            select(TrustedContact).where(TrustedContact.id == contact_id)
        )
        contact = result.scalars().first()
        if not contact:
            return False
        await self.db.delete(contact)
        await self.db.flush()
        return True

    async def delete_trusted_contact_for_user(self, contact_id: UUID, user_id: UUID) -> bool:
        """Delete a trusted contact only when owned by ``user_id``."""
        result = await self.db.execute(
            select(TrustedContact).where(
                TrustedContact.id == contact_id,
                TrustedContact.user_id == user_id,
            )
        )
        contact = result.scalars().first()
        if not contact:
            return False
        await self.db.delete(contact)
        await self.db.flush()
        return True

    async def is_trusted_phone_for_user(self, user_id: UUID, normalized_phone: str) -> bool:
        """Return True if ``normalized_phone`` matches any trusted contact of ``user_id``."""
        target_variants = phone_variants(normalized_phone)
        if not target_variants:
            return False
        result = await self.db.execute(
            select(TrustedContact.contact_phone).where(TrustedContact.user_id == user_id)
        )
        for contact_phone in result.scalars().all():
            if target_variants & phone_variants(contact_phone):
                return True
        return False
