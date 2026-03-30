"""Redis-based rate limiting for inbound webhook requests.

Two layers:
- Per-phone:  10 messages per hour per phone number  (stops individual abuse)
- Global:    100 messages per minute across all leads (stops traffic bursts)
"""

import logging

import redis.asyncio as aioredis

from src.config import get_settings

logger = logging.getLogger(__name__)

# Limits
PHONE_HOURLY_LIMIT = 10
GLOBAL_MINUTE_LIMIT = 100

_redis: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis


async def check_rate_limit(phone_number: str) -> tuple[bool, str]:
    """
    Check both rate limits for an inbound message.

    Returns (allowed, reason).
    reason is empty string when allowed=True.
    """
    r = get_redis()

    # --- Per-phone: 10 messages / hour ---
    phone_key = f"ratelimit:phone:{phone_number}"
    phone_count = await r.incr(phone_key)
    if phone_count == 1:
        await r.expire(phone_key, 3600)
    if phone_count > PHONE_HOURLY_LIMIT:
        logger.warning(
            "Rate limit: per-phone exceeded",
            extra={"extra": {"phone": phone_number, "count": phone_count}},
        )
        return False, "per_phone_limit_exceeded"

    # --- Global burst: 100 messages / minute ---
    global_key = "ratelimit:global"
    global_count = await r.incr(global_key)
    if global_count == 1:
        await r.expire(global_key, 60)
    if global_count > GLOBAL_MINUTE_LIMIT:
        logger.warning(
            "Rate limit: global burst exceeded",
            extra={"extra": {"global_count": global_count}},
        )
        return False, "global_burst_limit_exceeded"

    return True, ""
