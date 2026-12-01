"""TTL result cache keyed by a hash of PII-free inputs."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from cachetools import TTLCache
from pydantic import BaseModel


def cache_key(agent: str, prompt_version: str, model: str, inputs: dict[str, Any]) -> str:
    blob = json.dumps(
        {"agent": agent, "prompt_version": prompt_version, "model": model, "inputs": inputs},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


FLIGHT_RESEARCH_CACHE = "FLIGHT_RESEARCH"


def flight_research_key(
    origin_iata: str,
    dest_iata: str,
    return_origin_iata: str | None,
    month: str,
    cabin: str,
    version: str = "fs-1",
) -> str:
    """`flight_research|fs-1|ORIG|DEST|RET_ORIG|YYYY-MM|cabin`. Carries no traveler data (A2.5.8)."""
    return "|".join(
        [
            "flight_research",
            version,
            origin_iata.strip().upper(),
            dest_iata.strip().upper(),
            (return_origin_iata or "-").strip().upper(),
            month,
            cabin.strip().upper(),
        ]
    )


class ResultCache:
    def __init__(self, ttls: dict[str, int], maxsize: int = 256) -> None:
        self._caches: dict[str, TTLCache[str, BaseModel]] = {
            agent: TTLCache(maxsize=maxsize, ttl=ttl) for agent, ttl in ttls.items()
        }

    def register(self, agent: str, ttl: int, maxsize: int = 256) -> None:
        """Add a cache namespace if it does not exist yet (idempotent; keeps existing entries and TTL)."""
        if agent not in self._caches:
            self._caches[agent] = TTLCache(maxsize=maxsize, ttl=max(1, ttl))

    def get(self, agent: str, key: str) -> BaseModel | None:
        cache = self._caches.get(agent)
        if cache is None:
            return None
        hit = cache.get(key)
        return hit.model_copy(deep=True) if hit is not None else None

    def put(self, agent: str, key: str, value: BaseModel) -> None:
        cache = self._caches.get(agent)
        if cache is not None:
            cache[key] = value.model_copy(deep=True)
