from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.database import get_db
from api.core.rate_limit import extract_client_ip
from api.models.models import OtpPurpose
from api.security import require_api_key
from api.services.otp_service import OtpService

router = APIRouter(
    prefix="/api/otp",
    tags=["otp"],
    dependencies=[Depends(require_api_key)],
)

_OTP_TTL_SECONDS = 300.0
_OTP_RESEND_COOLDOWN_S = 30.0
_MAX_OTP_ATTEMPTS = 5


class SendOtpRequest(BaseModel):
    caller_phone: str


class VerifyOtpRequest(BaseModel):
    caller_phone: str
    code: str


@router.post("/send")
async def send_otp(
    req: SendOtpRequest,
    request: Request,
    db: Optional[AsyncSession] = Depends(get_db),
):
    await OtpService().request_otp(
        db,
        req.caller_phone,
        purpose=OtpPurpose.caller_challenge,
        client_ip=extract_client_ip(request),
    )
    return {"status": "sent"}


@router.post("/verify")
async def verify_otp(
    req: VerifyOtpRequest,
    db: Optional[AsyncSession] = Depends(get_db),
):
    await OtpService().verify_otp(
        db,
        req.caller_phone,
        req.code,
        purpose=OtpPurpose.caller_challenge,
    )
    return {"status": "verified"}
