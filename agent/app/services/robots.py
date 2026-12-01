"""Cached robots.txt checks, fail-closed (A2.5.4).

The caller supplies `fetch(robots_url)`, which must go through `WebToolkit.fetch_raw` (SSRF guard, allowlist
policy, honest User-Agent). Policy:

* 2xx text/plain within the size cap: parsed with `urllib.robotparser`, cached `ttl_s` (24 h);
* anything else (404/other error status, 401/403, redirect off the allowlist, wrong type, too large,
  transport error, parse failure): the host is treated as DISALLOWED and that verdict is cached `failure_ttl_s`
  (a missing robots.txt is not taken as permission; we skip that host);
* `Crawl-delay` is exposed so the caller can space requests accordingly.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from app.services.netguard import BlockedURL, SafeResponse

logger = logging.getLogger(__name__)

ROBOTS_MAX_BYTES = 500_000
ROBOTS_TOKEN = "TravelAgentBot"  # noqa: S105 - user-agent product token, not a secret

RobotsFetcher = Callable[[str], Awaitable[SafeResponse]]


@dataclass(frozen=True)
class RobotsVerdict:
    allowed: bool
    crawl_delay: float | None = None
    reason: str = "ok"


@dataclass
class _Entry:
    parser: RobotFileParser | None
    expires: float
    reason: str
    crawl_delay: float | None


def robots_url_for(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    netloc = parts.hostname.lower() + (f":{parts.port}" if parts.port else "")
    return f"{parts.scheme}://{netloc}/robots.txt"


class RobotsCache:
    def __init__(
        self,
        fetch: RobotsFetcher,
        *,
        token: str = ROBOTS_TOKEN,
        ttl_s: float = 86400.0,
        failure_ttl_s: float = 3600.0,
        clock: Callable[[], float] = time.monotonic,
        max_hosts: int = 256,
    ) -> None:
        self._fetch = fetch
        self.token = token
        self.ttl_s = ttl_s
        self.failure_ttl_s = failure_ttl_s
        self._clock = clock
        self._max_hosts = max_hosts
        self._cache: dict[str, _Entry] = {}

    async def check(self, url: str) -> RobotsVerdict:
        robots_url = robots_url_for(url)
        if robots_url is None:
            return RobotsVerdict(False, None, "bad_url")
        entry = self._cache.get(robots_url)
        if entry is None or self._clock() >= entry.expires:
            entry = await self._load(robots_url)
            if len(self._cache) >= self._max_hosts:
                self._cache.pop(next(iter(self._cache)))
            self._cache[robots_url] = entry
        if entry.parser is None:
            return RobotsVerdict(False, None, entry.reason)
        try:
            ok = entry.parser.can_fetch(self.token, url)
        except Exception:  # noqa: BLE001 - fail closed
            return RobotsVerdict(False, None, "parse_error")
        return RobotsVerdict(ok, entry.crawl_delay, "ok" if ok else "disallowed")

    async def allowed(self, url: str) -> bool:
        return (await self.check(url)).allowed

    async def _load(self, robots_url: str) -> _Entry:
        now = self._clock()

        def closed(reason: str) -> _Entry:
            logger.info("robots fail-closed host=%s reason=%s", urlsplit(robots_url).hostname, reason)
            return _Entry(None, now + self.failure_ttl_s, reason, None)

        try:
            resp = await self._fetch(robots_url)
        except BlockedURL:
            return closed("fetch_blocked")
        except Exception:  # noqa: BLE001 - fail closed on anything unexpected
            return closed("fetch_error")
        if not 200 <= resp.status < 300:
            return closed(f"status_{resp.status}")
        if resp.content_type != "text/plain" or len(resp.body) > ROBOTS_MAX_BYTES:
            return closed("bad_response")
        try:
            parser = RobotFileParser()
            parser.parse(resp.body.decode("utf-8", errors="replace").splitlines())
            parser.modified()  # without this can_fetch() answers False for everything
            delay = parser.crawl_delay(self.token)
        except Exception:  # noqa: BLE001
            return closed("parse_error")
        return _Entry(parser, now + self.ttl_s, "ok", float(delay) if delay is not None else None)
