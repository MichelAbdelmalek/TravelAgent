"""Optional (enabled by default) link checker. Same SSRF guard as web_fetch.

HEAD first, then GET with Range. 2xx/3xx = alive. Applies to visa links and BOOKING links only
(max 40 per job, 8 concurrent). Dead links get verified=false.
"""

from __future__ import annotations

import asyncio

import httpx

from app.config import Settings
from app.models.common import Link, LinkKind
from app.models.result import PlanResult
from app.services.link_policy import iter_links
from app.services.netguard import BlockedURL, extra_blocked_hosts, safe_request

MAX_LINKS = 40
CONCURRENCY = 8


class LinkChecker:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self._http = http
        self._blocked = extra_blocked_hosts(settings.llm_base_url, settings.searxng_url)

    async def check(self, url: str) -> bool:
        for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
            try:
                resp = await safe_request(
                    self._http,
                    method,
                    url,
                    headers=headers,
                    timeout=5.0,
                    max_redirects=3,
                    extra_blocked=self._blocked,
                    read_body=False,
                )
            except BlockedURL:
                continue
            if resp.status < 400:
                return True
        return False

    async def verify_result(self, result: PlanResult) -> int:
        """Set `verified` on visa and BOOKING links in place. Returns the number of links checked."""
        targets: dict[str, list[Link]] = {}
        if result.visa is not None:
            for link in iter_links(result.visa):
                targets.setdefault(link.url, []).append(link)
        for section in (result.flights, result.hotels, result.itinerary, result.dining, result.essentials):
            if section is None:
                continue
            for link in iter_links(section):
                if link.kind == LinkKind.BOOKING:
                    targets.setdefault(link.url, []).append(link)
        urls = list(targets)[:MAX_LINKS]
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(u: str) -> None:
            async with sem:
                ok = await self.check(u)
            for link in targets[u]:
                link.verified = ok

        await asyncio.gather(*(one(u) for u in urls))
        return len(urls)
