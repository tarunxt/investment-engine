"""Public Indian listing names, shared across dashboard viewers by ISIN."""

import asyncio
import logging

import httpx
from redis.exceptions import RedisError

from app.domains.zerodha.upstox_quote_guard import redis_client
from app.domains.zerodha.upstox_quotes import technical_instruments

log = logging.getLogger(__name__)
CACHE_KEY = "dashboard:india-company-names:v1"


async def refresh_india_company_names(cache, client):
    try:
        if await cache.exists(CACHE_KEY) or not await cache.set(CACHE_KEY + ":checked", "1", ex=3600, nx=True):
            return
        instruments = await asyncio.wait_for(technical_instruments(client), timeout=10)
        names = {}
        # Prefer the NSE name when a security is present on both exchanges.
        for listing, row in sorted(instruments.items()):
            name = row.get("name")
            if isinstance(name, str) and name.strip():
                names[row["isin"]] = name.strip()
        if names:
            async with cache.pipeline(transaction=True) as update:
                update.hset(CACHE_KEY, mapping=names)
                update.expire(CACHE_KEY, 7 * 86400)
                await update.execute()
    except (httpx.HTTPError, RedisError, OSError, RuntimeError, ValueError, TimeoutError):
        log.info("Dashboard India company names unavailable")


async def read_india_company_names(isins: set[str]) -> dict[str, str]:
    if not isins:
        return {}
    keys = sorted(isins)
    try:
        async with redis_client() as cache:
            names = await cache.hmget(CACHE_KEY, keys)
        return {isin: name for isin, name in zip(keys, names, strict=True) if name}
    except (RedisError, OSError, RuntimeError):
        log.info("Dashboard India company-name cache unavailable")
        return {}
