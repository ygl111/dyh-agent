"""Cross-process Redis request-rate and in-flight controls for every Provider."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
from threading import Lock
import time
from dataclasses import dataclass, field

from redis.asyncio import ConnectionPool, Redis

from resumematch.services.llm.base import LLMProviderError


logger = logging.getLogger(__name__)


_ACQUIRE = """
local time_parts = redis.call('TIME')
local now = time_parts[1] * 1000 + math.floor(time_parts[2] / 1000)
local inflight = KEYS[1]
local rate = KEYS[2]
local max_active = KEYS[3]
local token = ARGV[1]
local concurrency = tonumber(ARGV[2])
local rpm = tonumber(ARGV[3])
local lease_ms = tonumber(ARGV[4])
redis.call('ZREMRANGEBYSCORE', inflight, '-inf', now)
redis.call('ZREMRANGEBYSCORE', rate, '-inf', now - 60000)
local active = redis.call('ZCARD', inflight)
if active >= concurrency then return {0, 250, active} end
if redis.call('ZCARD', rate) >= rpm then
  local oldest = redis.call('ZRANGE', rate, 0, 0, 'WITHSCORES')
  return {0, math.max(1, tonumber(oldest[2]) + 60000 - now), active}
end
redis.call('ZADD', inflight, now + lease_ms, token)
redis.call('ZADD', rate, now, token)
active = active + 1
local max_seen = tonumber(redis.call('GET', max_active) or '0')
if active > max_seen then redis.call('SET', max_active, active, 'EX', 86400) end
redis.call('PEXPIRE', inflight, lease_ms * 2)
redis.call('EXPIRE', rate, 120)
return {1, 0, active}
"""

_RENEW = """
local time_parts = redis.call('TIME')
local now = time_parts[1] * 1000 + math.floor(time_parts[2] / 1000)
local score = redis.call('ZSCORE', KEYS[1], ARGV[1])
if not score then return 0 end
redis.call('ZADD', KEYS[1], now + tonumber(ARGV[2]), ARGV[1])
redis.call('PEXPIRE', KEYS[1], tonumber(ARGV[2]) * 2)
return 1
"""

_RELEASE = """
local removed = redis.call('ZREM', KEYS[1], ARGV[1])
return {removed, redis.call('ZCARD', KEYS[1])}
"""


@dataclass(slots=True)
class ProviderLease:
    redis: Redis
    key: str
    token: str
    lease_ms: int
    active_when_acquired: int
    wait_ms: int
    acquired_monotonic: float = field(default_factory=time.monotonic)
    _stop: asyncio.Event = field(default_factory=asyncio.Event)
    _lost: asyncio.Event = field(default_factory=asyncio.Event)
    _renewal: asyncio.Task | None = None

    def start_renewal(self) -> None:
        self._renewal = asyncio.create_task(self._renew_until_released())

    async def _renew_until_released(self) -> None:
        base_interval = max(0.05, self.lease_ms / 3000)
        last_ok = self.acquired_monotonic
        safety_margin_s = min(2.0, (self.lease_ms / 1000.0) * 0.2)
        next_wait = base_interval
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=next_wait)
                return
            except TimeoutError:
                pass
            try:
                renewed = await self.redis.eval(_RENEW, 1, self.key, self.token, self.lease_ms)
            except Exception:
                # Transient network blip: retry within remaining 2/3 TTL safety buffer
                remaining_s = (self.lease_ms / 1000.0) - (time.monotonic() - last_ok)
                if remaining_s <= safety_margin_s:
                    self._lost.set()
                    return
                next_wait = min(0.5, max(0.04, (remaining_s - safety_margin_s) / 4.0))
                continue
            if int(renewed) != 1:
                self._lost.set()
                return
            last_ok = time.monotonic()
            next_wait = base_interval

    async def wait_lost(self) -> None:
        await self._lost.wait()

    async def release(self) -> tuple[bool, int]:
        self._stop.set()
        if self._renewal is not None:
            self._renewal.cancel()
            await asyncio.gather(self._renewal, return_exceptions=True)
        result = await self.redis.eval(_RELEASE, 1, self.key, self.token)
        released = int(result[0]) == 1
        active = int(result[1])
        logger.info(
            "LLM Provider lease released provider_key=%s holder=%s released=%s active=%s wait_ms=%s held_ms=%s",
            self.key,
            hashlib.sha256(self.token.encode()).hexdigest()[:12],
            released,
            active,
            self.wait_ms,
            int((time.monotonic() - self.acquired_monotonic) * 1000),
            extra={
                "provider_gate_key": self.key,
                "lease_holder_id": hashlib.sha256(self.token.encode()).hexdigest()[:12],
                "lease_released": released,
                "active_provider_requests": active,
                "lease_wait_ms": self.wait_ms,
                "lease_held_ms": int((time.monotonic() - self.acquired_monotonic) * 1000),
            },
        )
        return released, active


_SHARED_POOLS: dict[str, ConnectionPool] = {}
_POOLS_LOCK = Lock()


def _get_shared_pool(redis_url: str) -> ConnectionPool:
    pool = _SHARED_POOLS.get(redis_url)
    if pool is None:
        with _POOLS_LOCK:
            pool = _SHARED_POOLS.get(redis_url)
            if pool is None:
                pool = ConnectionPool.from_url(redis_url, decode_responses=True)
                _SHARED_POOLS[redis_url] = pool
    return pool


class RedisProviderGate:
    def __init__(
        self,
        redis_url: str,
        concurrency: int,
        requests_per_minute: int,
        *,
        lease_seconds: int,
    ) -> None:
        self.redis = Redis(connection_pool=_get_shared_pool(redis_url))
        self.concurrency = concurrency
        self.requests_per_minute = requests_per_minute
        self.lease_ms = lease_seconds * 1000

    async def acquire(self, provider: str, *, wait_timeout: float) -> ProviderLease:
        token = secrets.token_urlsafe(24)
        safe = "".join(ch for ch in provider.lower() if ch.isalnum() or ch in "-_").strip()
        prefix = f"resumematch:llm:{safe}"
        inflight_key = f"{prefix}:inflight"
        rate_key = f"{prefix}:rate"
        max_active_key = f"{prefix}:max-active"
        started = time.monotonic()
        while time.monotonic() - started < wait_timeout:
            try:
                acquired, delay_ms, active = await self.redis.eval(
                    _ACQUIRE,
                    3,
                    inflight_key,
                    rate_key,
                    max_active_key,
                    token,
                    self.concurrency,
                    self.requests_per_minute,
                    self.lease_ms,
                )
            except Exception as exc:
                raise LLMProviderError(
                    "LLM_PROVIDER_GATE_UNAVAILABLE",
                    "The shared Provider request gate is unavailable",
                    retryable=False,
                ) from exc
            if int(acquired) == 1:
                lease = ProviderLease(
                    self.redis,
                    inflight_key,
                    token,
                    self.lease_ms,
                    int(active),
                    int((time.monotonic() - started) * 1000),
                )
                lease.start_renewal()
                logger.info(
                    "LLM Provider lease acquired provider=%s holder=%s active=%s limit=%s wait_ms=%s lease_ms=%s",
                    provider,
                    hashlib.sha256(token.encode()).hexdigest()[:12],
                    int(active),
                    self.concurrency,
                    lease.wait_ms,
                    self.lease_ms,
                    extra={
                        "provider_gate_key": inflight_key,
                        "lease_holder_id": hashlib.sha256(token.encode()).hexdigest()[:12],
                        "active_provider_requests": int(active),
                        "configured_provider_limit": self.concurrency,
                        "lease_wait_ms": lease.wait_ms,
                        "lease_ms": self.lease_ms,
                    },
                )
                return lease
            remaining = wait_timeout - (time.monotonic() - started)
            if remaining <= 0:
                break
            await asyncio.sleep(min(max(int(delay_ms) / 1000, 0.05), 1.0, remaining))
        raise LLMProviderError(
            "LLM_PROVIDER_RATE_LIMITED",
            "The configured Provider concurrency or request rate is currently full",
            retryable=True,
            retry_after_seconds=1.0,
        )

    async def aclose(self) -> None:
        # Disconnect client wrapper while preserving the process-wide shared ConnectionPool.
        await self.redis.aclose(close_connection_pool=False)
