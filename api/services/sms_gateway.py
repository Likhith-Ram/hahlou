"""
api/services/sms_gateway.py — TRAI TCCCPR 2018 DLT-compliant SMS Gateway abstraction.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import os
from typing import Any, Optional, Protocol, runtime_checkable
from uuid import uuid4

import httpx

from api.core.phone import mask_phone
from api.models.models import OtpPurpose

log = logging.getLogger(__name__)

_DEFAULT_DLT_ENTITY_ID = "1001000000000000001"
_DEFAULT_DLT_SENDER_ID = "HAHLOU"
_DEFAULT_TEMPLATES: dict[OtpPurpose, tuple[str, str, str]] = {
    OtpPurpose.login: (
        "HAHLOU_DLT_TEMPLATE_LOGIN",
        "1007000000000000001",
        (
            "Your Hahlou login verification code is {code}. "
            "Valid for {ttl_minutes} minutes. Do not share this code with anyone."
        ),
    ),
    OtpPurpose.caller_challenge: (
        "HAHLOU_DLT_TEMPLATE_CALLER_CHALLENGE",
        "1007000000000000002",
        (
            "Hahlou Call Shield: Your caller verification code is {code}. "
            "Valid for {ttl_minutes} minutes."
        ),
    ),
    OtpPurpose.trusted_circle_verify: (
        "HAHLOU_DLT_TEMPLATE_TRUSTED_VERIFY",
        "1007000000000000003",
        (
            "Hahlou Trusted Circle verification code: {code}. "
            "Valid for {ttl_minutes} minutes."
        ),
    ),
}


@dataclass(frozen=True)
class SmsDeliveryResult:
    """Outcome of a single SMS gateway dispatch."""

    delivered: bool
    status: str
    provider: str
    message_id: Optional[str]
    dlt_template_id: Optional[str]
    error: Optional[str] = None


@dataclass(frozen=True)
class DltTemplateConfig:
    """TRAI TCCCPR 2018 DLT template metadata and message format."""

    template_id: str
    sender_id: str
    entity_id: str
    body_template: str


def get_dlt_template_registry() -> dict[OtpPurpose, DltTemplateConfig]:
    """Build the OtpPurpose -> DltTemplateConfig mapping from environment settings."""
    entity_id = os.getenv("HAHLOU_DLT_ENTITY_ID", "").strip() or _DEFAULT_DLT_ENTITY_ID
    sender_id = os.getenv("HAHLOU_DLT_SENDER_ID", "").strip() or _DEFAULT_DLT_SENDER_ID

    registry: dict[OtpPurpose, DltTemplateConfig] = {}
    for purpose, (env_var, default_tpl_id, body_template) in _DEFAULT_TEMPLATES.items():
        template_id = os.getenv(env_var, "").strip() or default_tpl_id
        registry[purpose] = DltTemplateConfig(
            template_id=template_id,
            sender_id=sender_id,
            entity_id=entity_id,
            body_template=body_template,
        )
    return registry


def get_dlt_template(purpose: OtpPurpose) -> DltTemplateConfig:
    """Return the configured DLT template for ``purpose``."""
    registry = get_dlt_template_registry()
    return registry[purpose]


def format_dlt_message(template: DltTemplateConfig, *, code: str, ttl_s: int) -> str:
    """Render a DLT-approved SMS body for ``code`` and ``ttl_s``."""
    ttl_minutes = max(1, (int(ttl_s) + 59) // 60)
    return template.body_template.format(
        code=code,
        ttl_minutes=ttl_minutes,
        ttl_seconds=int(ttl_s),
    )


@runtime_checkable
class SmsGateway(Protocol):
    """Protocol implemented by TRAI DLT-compliant SMS delivery gateways."""

    async def send_sms(
        self,
        phone_e164: str,
        message: str,
        *,
        dlt_entity_id: str,
        dlt_template_id: str,
        sender_id: str,
    ) -> SmsDeliveryResult:
        ...


class MockDltSmsGateway:
    """
    In-memory/logged DLT SMS gateway for development and tests.

    Logs ONLY masked phone numbers, DLT template ID, sender ID, and message ID;
    plaintext OTP codes and raw phone numbers are never logged or stored in ``sent_messages``.
    """

    def __init__(self, max_history: int = 1000, capture_bodies: bool = False) -> None:
        self.sent_messages: deque[dict[str, Any]] = deque(maxlen=max(1, max_history))
        self._capture_bodies = bool(capture_bodies)
        self.captured_bodies: deque[dict[str, str]] = deque(maxlen=max(1, max_history))

    async def send_sms(
        self,
        phone_e164: str,
        message: str,
        *,
        dlt_entity_id: str,
        dlt_template_id: str,
        sender_id: str,
    ) -> SmsDeliveryResult:
        masked = mask_phone(phone_e164)
        message_id = f"mock-{uuid4().hex[:12]}"

        log.info(
            "[MOCK DLT SMS] phone=%s template_id=%s sender_id=%s message_id=%s",
            masked,
            dlt_template_id,
            sender_id,
            message_id,
        )

        self.sent_messages.append(
            {
                "message_id": message_id,
                "masked_phone": masked,
                "dlt_entity_id": dlt_entity_id,
                "dlt_template_id": dlt_template_id,
                "sender_id": sender_id,
                "status": "mock_sent",
                "sent_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        if self._capture_bodies:
            self.captured_bodies.append(
                {
                    "message_id": message_id,
                    "masked_phone": masked,
                    "dlt_template_id": dlt_template_id,
                    "message": message,
                }
            )

        return SmsDeliveryResult(
            delivered=True,
            status="mock_sent",
            provider="mock_dlt",
            message_id=message_id,
            dlt_template_id=dlt_template_id,
        )


class HttpDltSmsGateway:
    """HTTP TRAI DLT SMS gateway with primary + optional fallback URL failover."""

    def __init__(
        self,
        gateway_url: str,
        api_key: str = "",
        fallback_url: Optional[str] = None,
        timeout_s: float = 5.0,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._gateway_url = gateway_url.strip()
        self._api_key = api_key.strip()
        self._fallback_url = fallback_url.strip() if fallback_url and fallback_url.strip() else None
        self._timeout_s = float(timeout_s)
        self._client = client

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
            headers["X-API-Key"] = self._api_key
        return headers

    @staticmethod
    def _extract_message_id(resp: httpx.Response) -> str:
        try:
            body = resp.json()
            if isinstance(body, dict):
                msg_id = body.get("message_id") or body.get("id")
                if isinstance(msg_id, str) and msg_id.strip():
                    return msg_id.strip()
        except Exception:
            pass
        return f"http-{uuid4().hex[:12]}"

    async def _post_once(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[bool, bool, Optional[str], Optional[str]]:
        """
        Dispatch one HTTP POST.

        Returns ``(delivered, should_failover, message_id, error)``.
        """
        try:
            resp = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            return False, True, None, type(exc).__name__

        if 200 <= resp.status_code < 300:
            return True, False, self._extract_message_id(resp), None
        if resp.status_code >= 500:
            return False, True, None, f"HTTP {resp.status_code}"
        return False, False, None, f"HTTP {resp.status_code}"

    async def _dispatch(
        self,
        client: httpx.AsyncClient,
        phone_e164: str,
        payload: dict[str, Any],
        dlt_template_id: str,
    ) -> SmsDeliveryResult:
        headers = self._build_headers()
        masked = mask_phone(phone_e164)

        delivered, should_failover, msg_id, error = await self._post_once(
            client, self._gateway_url, payload, headers
        )
        if delivered:
            log.info(
                "[HTTP DLT SMS] phone=%s template_id=%s provider=http_dlt message_id=%s",
                masked,
                dlt_template_id,
                msg_id,
            )
            return SmsDeliveryResult(
                delivered=True,
                status="sent",
                provider="http_dlt",
                message_id=msg_id,
                dlt_template_id=dlt_template_id,
            )

        if should_failover and self._fallback_url:
            fb_delivered, _, fb_msg_id, fb_error = await self._post_once(
                client, self._fallback_url, payload, headers
            )
            if fb_delivered:
                log.info(
                    "[HTTP DLT SMS] phone=%s template_id=%s provider=http_dlt_fallback message_id=%s",
                    masked,
                    dlt_template_id,
                    fb_msg_id,
                )
                return SmsDeliveryResult(
                    delivered=True,
                    status="sent",
                    provider="http_dlt_fallback",
                    message_id=fb_msg_id,
                    dlt_template_id=dlt_template_id,
                )
            error = fb_error or error

        log.warning(
            "[HTTP DLT SMS] delivery failed phone=%s template_id=%s error=%s",
            masked,
            dlt_template_id,
            error,
        )
        return SmsDeliveryResult(
            delivered=False,
            status="failed",
            provider="http_dlt",
            message_id=None,
            dlt_template_id=dlt_template_id,
            error=error,
        )

    async def send_sms(
        self,
        phone_e164: str,
        message: str,
        *,
        dlt_entity_id: str,
        dlt_template_id: str,
        sender_id: str,
    ) -> SmsDeliveryResult:
        payload = {
            "to": phone_e164,
            "text": message,
            "sender_id": sender_id,
            "dlt_entity_id": dlt_entity_id,
            "dlt_template_id": dlt_template_id,
        }
        if self._client is not None:
            return await self._dispatch(self._client, phone_e164, payload, dlt_template_id)

        async with httpx.AsyncClient(timeout=self._timeout_s) as client:
            return await self._dispatch(client, phone_e164, payload, dlt_template_id)


_explicit_gateway: Optional[SmsGateway] = None
_cached_gateway: Optional[SmsGateway] = None
_cached_gateway_cfg: Optional[tuple[str, str, str]] = None


def set_sms_gateway(gateway: Optional[SmsGateway]) -> None:
    """Override or reset the active SMS gateway singleton (useful for tests)."""
    global _explicit_gateway, _cached_gateway, _cached_gateway_cfg
    _explicit_gateway = gateway
    if gateway is None:
        _cached_gateway = None
        _cached_gateway_cfg = None


def get_sms_gateway() -> SmsGateway:
    """Return the configured SMS gateway (HTTP DLT when URL configured, else mock)."""
    global _cached_gateway, _cached_gateway_cfg
    if _explicit_gateway is not None:
        return _explicit_gateway

    gateway_url = os.getenv("HAHLOU_SMS_GATEWAY_URL", "").strip()
    fallback_url = os.getenv("HAHLOU_SMS_FALLBACK_URL", "").strip()
    api_key = os.getenv("HAHLOU_SMS_API_KEY", "").strip()
    cfg = (gateway_url, fallback_url, api_key)

    if _cached_gateway is None or _cached_gateway_cfg != cfg:
        if gateway_url:
            _cached_gateway = HttpDltSmsGateway(
                gateway_url=gateway_url,
                api_key=api_key,
                fallback_url=fallback_url or None,
            )
        else:
            _cached_gateway = MockDltSmsGateway()
        _cached_gateway_cfg = cfg

    return _cached_gateway
