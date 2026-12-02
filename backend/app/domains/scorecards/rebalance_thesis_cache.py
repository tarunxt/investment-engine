"""Short-lived cache of validated theses from identical public source packets."""
import hashlib
import json
import logging

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from .rebalance_rules import RULES_VERSION


log = logging.getLogger(__name__)
CACHE_TTL_SECONDS = 6 * 60 * 60
_MAX_ENTRY_BYTES = 2048


def cache_key(*, market, listing, as_of, profile, horizon, model, packet, evidence):
    # Include the original record, not just its prompt projection. Even a
    # provider revision outside the visible excerpt must invalidate the result.
    keys = evidence["allowed"]["cruxx"]
    identity = [
        "rebalance-lean-v1", RULES_VERSION, market, listing, packet.get("instrument_id"), packet.get("verified_listing"),
        as_of, profile, horizon, "deepseek", model,
        evidence, [(key, packet["refs"][key]) for key in keys],
    ]
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return "credx:rebalance:thesis:v1:" + hashlib.sha256(encoded.encode()).hexdigest()


class ThesisCache:
    def __init__(self):
        self.client = Redis.from_url(settings.redis_url, decode_responses=True,
                                     socket_connect_timeout=0.4, socket_timeout=0.4, retry_on_timeout=False)

    def read(self, keys):
        if not keys:
            return {}
        try:
            values = self.client.mget(list(keys.values()))
        except RedisError:
            log.warning("Rebalance thesis cache read unavailable", exc_info=True)
            return {}
        results = {}
        for listing, raw in zip(keys, values):
            if not raw or len(raw) > _MAX_ENTRY_BYTES:
                continue
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                results[listing] = value
        return results

    def write(self, results):
        if not results:
            return
        try:
            with self.client.pipeline(transaction=False) as pipe:
                for key, thesis in results.items():
                    data = json.dumps(thesis, ensure_ascii=False, separators=(",", ":"))
                    if len(data.encode()) <= _MAX_ENTRY_BYTES:
                        pipe.set(key, data, ex=CACHE_TTL_SECONDS, nx=True)
                pipe.execute()
        except RedisError:
            log.warning("Rebalance thesis cache write unavailable", exc_info=True)

    def close(self):
        try:
            self.client.close()
        except RedisError:
            log.warning("Rebalance thesis cache close unavailable", exc_info=True)
