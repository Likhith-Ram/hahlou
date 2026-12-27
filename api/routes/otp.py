import hmac
import logging
import secrets
import time
from typing import Dict, Tuple

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from api.security import require_api_key

router = APIRouter(
    prefix="/api/otp",
    tags=["otp"],
    dependencies=[Depends(require_api_key)],
)
log = logging.getLogger(__name__)

_OTP_TTL_SECONDS = 300.0
_OTP_RESEND_COOLDOWN_S = 30.0
_MAX_OTP_ATTEMPTS = 5
_MAX_OTP_ENTRIES = 10_000

# In-memory store for demo: caller_phone -> (otp_code, expires_at, attempts, last_sent_at)
# In production, use Redis with TTL.
_otp_store: Dict[str, Tuple[str, float, int, float]] = {}


def _prune_otp_store(now: float) -> None:
    """Evict expired entries and bound store size to prevent memory exhaustion."""
    expired = [phone for phone, entry in _otp_store.items() if now > entry[1]]
    for phone in expired:
        del _otp_store[phone]
    while len(_otp_store) >= _MAX_OTP_ENTRIES:
        oldest_key = next(iter(_otp_store))
        del _otp_store[oldest_key]


def _mask_phone(phone: str) -> str:
    clean = phone.strip()
    if len(clean) <= 4:
        return "****"
    return f"{'*' * (len(clean) - 4)}{clean[-4:]}"


class SendOtpRequest(BaseModel):
    caller_phone: str


class VerifyOtpRequest(BaseModel):
    caller_phone: str
    code: str


@router.post("/send")
async def send_otp(req: SendOtpRequest):
    now = time.monotonic()
    _prune_otp_store(now)

    existing = _otp_store.get(req.caller_phone)
    if existing and (now - existing[3] < _OTP_RESEND_COOLDOWN_S):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {int(_OTP_RESEND_COOLDOWN_S)}s before requesting another OTP.",
        )

    # 1. Generate cryptographically secure 6-digit code
    code = str(secrets.randbelow(900000) + 100000)

    # 2. Store securely on server with TTL, attempt counter, and resend timestamp
    _otp_store[req.caller_phone] = (code, now + _OTP_TTL_SECONDS, 0, now)

    # 3. Dispatch SMS (Mocked — never log plaintext OTP or full phone PII)
    log.info("[MOCK SMS] Dispatching OTP to %s", _mask_phone(req.caller_phone))

    # Note: The code is NOT returned to the frontend.
    return {"status": "sent"}


@router.post("/verify")
async def verify_otp(req: VerifyOtpRequest):
    now = time.monotonic()
    entry = _otp_store.get(req.caller_phone)
    if not entry:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP")

    expected, expires_at, attempts, last_sent_at = entry
    if now > expires_at:
        del _otp_store[req.caller_phone]
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP")

    if attempts >= _MAX_OTP_ATTEMPTS:
        del _otp_store[req.caller_phone]
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed OTP attempts. Request a new code.",
        )

    if not hmac.compare_digest(req.code, expected):
        _otp_store[req.caller_phone] = (expected, expires_at, attempts + 1, last_sent_at)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired OTP")

    # Clear on success
    del _otp_store[req.caller_phone]
    return {"status": "verified"}
