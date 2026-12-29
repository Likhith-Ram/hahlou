"""
api/core/rate_limit.py — Trusted-proxy IP extraction, sliding-window rate limiting,
and WebSocket stream concurrency tracking.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from dataclasses import dataclass
import ipaddress
import logging
import math
import os
import secrets
import time
from typing import Optional, Protocol, Union

from fastapi import HTTPException, Request, status

log = logging.getLogger(__name__)

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]
IPNetwork = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]

_DEFAULT_MAX_KEYS = 50_000

_REDIS_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_calls = tonumber(ARGV[3])
local member = ARGV[4]

redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', key)

if count >= max_calls then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local reset_ms = window_ms
    if #oldest >= 2 then
        reset_ms = math.max(1, math.ceil(tonumber(oldest[2]) + window_ms - now_ms))
    end
    return {0, 0, reset_ms}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local reset_ms = window_ms
if #oldest >= 2 then
    reset_ms = math.max(1, math.ceil(tonumber(oldest[2]) + window_ms - now_ms))
end
return {1, max_calls - (count + 1), reset_ms}
"""


def _parse_ip(raw: str) -> Optional[IPAddress]:
    """Parse an IPv4 or IPv6 literal, unwrapping brackets and IPv4-mapped IPv6."""
    text = raw.strip()
    if not text:
        return None
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _parse_trusted_cidrs(raw: str) -> tuple[IPNetwork, ...]:
    """Parse comma-separated CIDRs/IPs from HAHLOU_TRUSTED_PROXY_CIDRS."""
    nets: list[IPNetwork] = []
    for item in raw.split(","):
        token = item.strip()
        if not token:
            continue
        try:
            nets.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            log.warning("Ignoring invalid CIDR in HAHLOU_TRUSTED_PROXY_CIDRS: %r", token)
    return tuple(nets)


def _ip_in_networks(addr: IPAddress, nets: tuple[IPNetwork, ...]) -> bool:
    return any(addr.version == net.version and addr in net for net in nets)


def extract_client_ip(request: Request) -> str:
    """
    Extract the real client IP while defending against header spoofing.

    Forwarded headers (``CF-Connecting-IP`` or leftmost non-trusted hop in
    ``X-Forwarded-For``) are trusted ONLY when ``request.client.host`` belongs
    to ``HAHLOU_TRUSTED_PROXY_CIDRS``. Otherwise the direct peer IP is returned.
    """
    peer_raw = request.client.host if request.client and request.client.host else ""
    if not peer_raw:
        return "unknown"

    peer_addr = _parse_ip(peer_raw)
    if peer_addr is None:
        return peer_raw.strip() or "unknown"

    trusted_nets = _parse_trusted_cidrs(os.getenv("HAHLOU_TRUSTED_PROXY_CIDRS", ""))
    if not trusted_nets or not _ip_in_networks(peer_addr, trusted_nets):
        return str(peer_addr)

    cf_connecting_ip = request.headers.get("cf-connecting-ip")
    if cf_connecting_ip:
        cf_addr = _parse_ip(cf_connecting_ip)
        if cf_addr is not None:
            return str(cf_addr)

    xff = request.headers.get("x-forwarded-for")
    if xff:
        for hop in xff.split(","):
            hop_addr = _parse_ip(hop)
            if hop_addr is None:
                continue
            if _ip_in_networks(hop_addr, trusted_nets):
                continue
            return str(hop_addr)

    return str(peer_addr)


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of a single sliding-window rate-limit check."""

    allowed: bool
    limit: int
    remaining: int
    reset_after_s: int


class RateLimitBackend(Protocol):
    """Protocol implemented by sliding-window rate-limit backends."""

    async def check(
        self, bucket_key: str, max_calls: int, window_s: float
    ) -> RateLimitResult:
        ...

    async def reset(self) -> None:
        ...


class InMemorySlidingWindowBackend:
    """
    Bounded async in-memory sliding-window backend using per-bucket deques.
    """

    def __init__(self, max_keys: int = _DEFAULT_MAX_KEYS) -> None:
        self._max_keys = max(1, int(max_keys))
        self._buckets: OrderedDict[str, tuple[deque[float], float]] = OrderedDict()
        self._lock = asyncio.Lock()

    def _prune_stale_locked(self, now: float) -> None:
        stale = [
            key
            for key, (dq, key_window_s) in self._buckets.items()
            if not dq or (now - dq[-1]) >= key_window_s
        ]
        for key in stale:
            del self._buckets[key]
        while len(self._buckets) >= self._max_keys:
            self._buckets.popitem(last=False)

    async def check(
        self, bucket_key: str, max_calls: int, window_s: float
    ) -> RateLimitResult:
        if max_calls <= 0:
            retry_s = max(1, math.ceil(max(window_s, 1.0)))
            return RateLimitResult(
                allowed=False,
                limit=0,
                remaining=0,
                reset_after_s=retry_s,
            )
        if window_s <= 0:
            return RateLimitResult(
                allowed=True,
                limit=max_calls,
                remaining=max_calls - 1,
                reset_after_s=0,
            )

        async with self._lock:
            now = time.monotonic()
            if bucket_key not in self._buckets and len(self._buckets) >= self._max_keys:
                self._prune_stale_locked(now)

            entry = self._buckets.get(bucket_key)
            if entry is None:
                dq: deque[float] = deque()
            else:
                dq, _ = entry
                self._buckets.move_to_end(bucket_key)
            self._buckets[bucket_key] = (dq, window_s)

            cutoff = now - window_s
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= max_calls:
                retry_s = max(1, math.ceil((dq[0] + window_s) - now))
                return RateLimitResult(
                    allowed=False,
                    limit=max_calls,
                    remaining=0,
                    reset_after_s=retry_s,
                )

            dq.append(now)
            remaining = max(0, max_calls - len(dq))
            reset_after_s = max(1, math.ceil((dq[0] + window_s) - now))
            return RateLimitResult(
                allowed=True,
                limit=max_calls,
                remaining=remaining,
                reset_after_s=reset_after_s,
            )

    async def reset(self) -> None:
        async with self._lock:
            self._buckets.clear()


class RedisSlidingWindowBackend:
    """
    Optional Redis-backed atomic sliding-window backend with in-memory fallback.
    """

    def __init__(
        self,
        redis_url: str,
        key_prefix: str = "hahlou:rl",
        fallback: Optional[InMemorySlidingWindowBackend] = None,
    ) -> None:
        self._redis_url = redis_url
        self._key_prefix = key_prefix
        self._fallback = fallback or InMemorySlidingWindowBackend()
        self._client = None
        self._init_client()

    def _init_client(self) -> None:
        try:
            import redis.asyncio as redis_async  # type: ignore[import-not-found]
        except ImportError:
            log.warning(
                "HAHLOU_REDIS_URL is configured but redis.asyncio is not installed; "
                "falling back to in-memory sliding-window rate limiting."
            )
            self._client = None
            return
        self._client = redis_async.from_url(self._redis_url, decode_responses=False)

    async def check(
        self, bucket_key: str, max_calls: int, window_s: float
    ) -> RateLimitResult:
        if self._client is None:
            return await self._fallback.check(bucket_key, max_calls, window_s)
        if max_calls <= 0:
            retry_s = max(1, math.ceil(max(window_s, 1.0)))
            return RateLimitResult(
                allowed=False, limit=0, remaining=0, reset_after_s=retry_s
            )
        if window_s <= 0:
            return RateLimitResult(
                allowed=True, limit=max_calls, remaining=max_calls - 1, reset_after_s=0
            )

        now_ms = int(time.time() * 1000)
        window_ms = max(1, int(math.ceil(window_s * 1000)))
        member = f"{now_ms}:{secrets.token_hex(6)}"
        full_key = f"{self._key_prefix}:{bucket_key}"
        try:
            raw = await self._client.eval(
                _REDIS_SLIDING_WINDOW_LUA,
                1,
                full_key,
                now_ms,
                window_ms,
                max_calls,
                member,
            )
            allowed = bool(int(raw[0]))
            remaining = max(0, int(raw[1]))
            reset_after_s = max(1, math.ceil(int(raw[2]) / 1000.0))
            return RateLimitResult(
                allowed=allowed,
                limit=max_calls,
                remaining=remaining,
                reset_after_s=reset_after_s,
            )
        except Exception as exc:
            log.warning(
                "Redis rate limiter check failed (%s); falling back to in-memory.",
                type(exc).__name__,
            )
            return await self._fallback.check(bucket_key, max_calls, window_s)

    async def reset(self) -> None:
        await self._fallback.reset()
        if self._client is not None:
            try:
                pattern = f"{self._key_prefix}:*"
                keys = [key async for key in self._client.scan_iter(match=pattern)]
                if keys:
                    await self._client.delete(*keys)
            except Exception as exc:
                log.warning("Redis rate limiter reset failed (%s).", type(exc).__name__)


class SlidingWindowRateLimiter:
    """Async sliding-window rate limiter supporting in-memory and Redis backends."""

    def __init__(
        self,
        backend: Optional[RateLimitBackend] = None,
        max_keys: int = _DEFAULT_MAX_KEYS,
    ) -> None:
        self._backend: RateLimitBackend = backend or InMemorySlidingWindowBackend(
            max_keys=max_keys
        )

    @property
    def backend(self) -> RateLimitBackend:
        return self._backend

    async def check(
        self, bucket_key: str, max_calls: int, window_s: float
    ) -> RateLimitResult:
        """Check and consume a quota slot if allowed."""
        return await self._backend.check(bucket_key, max_calls, window_s)

    async def enforce(
        self,
        bucket_key: str,
        max_calls: int,
        window_s: float,
        detail: Optional[str] = None,
    ) -> None:
        """Enforce rate limit, raising HTTP 429 with Retry-After header when exceeded."""
        result = await self.check(bucket_key, max_calls, window_s)
        if not result.allowed:
            msg = detail or (
                f"Rate limit exceeded. Maximum {max_calls} requests "
                f"per {max(1, int(math.ceil(window_s)))}s."
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=msg,
                headers={"Retry-After": str(result.reset_after_s)},
            )

    async def reset(self) -> None:
        """Clear all rate-limit buckets."""
        await self._backend.reset()


class StreamConnectionTracker:
    """Tracks concurrent WebSocket / streaming connections per owner key."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, owner_key: str, max_concurrent: int) -> bool:
        """Attempt to acquire a stream slot for ``owner_key``."""
        if max_concurrent <= 0:
            return False
        async with self._lock:
            current = self._counts.get(owner_key, 0)
            if current >= max_concurrent:
                return False
            self._counts[owner_key] = current + 1
            return True

    async def release(self, owner_key: str) -> None:
        """Release a previously acquired stream slot for ``owner_key``."""
        async with self._lock:
            current = self._counts.get(owner_key, 0)
            if current <= 1:
                self._counts.pop(owner_key, None)
            else:
                self._counts[owner_key] = current - 1

    def active_count(self, owner_key: str) -> int:
        """Return active concurrent stream count for ``owner_key``."""
        return self._counts.get(owner_key, 0)

    async def reset(self) -> None:
        """Clear all tracked connection counts."""
        async with self._lock:
            self._counts.clear()


_rate_limiter: Optional[SlidingWindowRateLimiter] = None
_rate_limiter_redis_url: Optional[str] = None
_stream_tracker: Optional[StreamConnectionTracker] = None


def _build_default_backend(redis_url: str) -> RateLimitBackend:
    max_keys = int(os.getenv("HAHLOU_RATE_LIMIT_MAX_KEYS", str(_DEFAULT_MAX_KEYS)))
    in_memory = InMemorySlidingWindowBackend(max_keys=max_keys)
    if not redis_url:
        return in_memory
    try:
        import redis.asyncio  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        log.warning(
            "HAHLOU_REDIS_URL is set but redis.asyncio is not installed; "
            "falling back to in-memory rate limiter."
        )
        return in_memory
    return RedisSlidingWindowBackend(redis_url=redis_url, fallback=in_memory)


def get_rate_limiter() -> SlidingWindowRateLimiter:
    """Return the process-wide SlidingWindowRateLimiter singleton."""
    global _rate_limiter, _rate_limiter_redis_url
    redis_url = os.getenv("HAHLOU_REDIS_URL", "").strip()
    if _rate_limiter is None or _rate_limiter_redis_url != redis_url:
        _rate_limiter = SlidingWindowRateLimiter(
            backend=_build_default_backend(redis_url)
        )
        _rate_limiter_redis_url = redis_url
    return _rate_limiter


def get_stream_tracker() -> StreamConnectionTracker:
    """Return the process-wide StreamConnectionTracker singleton."""
    global _stream_tracker
    if _stream_tracker is None:
        _stream_tracker = StreamConnectionTracker()
    return _stream_tracker
