from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
import random
import logging

router = APIRouter(prefix="/api/otp", tags=["otp"])
log = logging.getLogger(__name__)

# In-memory store for demo (caller_phone -> otp_code)
# In production, use Redis with TTL.
_otp_store = {}

class SendOtpRequest(BaseModel):
    caller_phone: str

class VerifyOtpRequest(BaseModel):
    caller_phone: str
    code: str

@router.post("/send")
async def send_otp(req: SendOtpRequest):
    # 1. Generate secure 6-digit code
    code = str(random.randint(100000, 999999))
    
    # 2. Store securely on server
    _otp_store[req.caller_phone] = code
    
    # 3. Dispatch SMS (Mocked for now)
    log.info(f"[MOCK SMS] Dispatching OTP {code} to {req.caller_phone}")
    
    # Note: The code is NOT returned to the frontend.
    return {"status": "sent"}

@router.post("/verify")
async def verify_otp(req: VerifyOtpRequest):
    expected = _otp_store.get(req.caller_phone)
    if not expected or expected != req.code:
        raise HTTPException(status_code=400, detail="Invalid or expired OTP")
    
    # Clear on success
    del _otp_store[req.caller_phone]
    return {"status": "verified"}
