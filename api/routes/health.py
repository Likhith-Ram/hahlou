"""
api/routes/health.py — Health check endpoint.

GET /api/health — returns model status, version, and uptime.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter

from api.dependencies import get_model_error, get_uptime, is_model_loaded
from api.schemas import HealthResponse

router = APIRouter(prefix="/api", tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Health check",
    description="Check server health, model status, and uptime.",
)
async def health_check() -> HealthResponse:
    """Return the current health status of the API."""
    model_ok = is_model_loaded()
    raw_error = get_model_error()
    # Never expose internal filesystem paths or exception details to clients.
    safe_error: Optional[str] = None
    if raw_error:
        safe_error = (
            "Model unavailable"
            if "not found" in raw_error.lower()
            else "Model load failed"
        )
    return HealthResponse(
        status="healthy" if model_ok else "degraded",
        model_loaded=model_ok,
        model_error=safe_error,
        version="1.0.0",
        uptime_s=round(get_uptime(), 1),
    )
