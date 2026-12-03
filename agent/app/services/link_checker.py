"""Optional (enabled by default) link checker. Same SSRF guard as web_fetch.

HEAD first, then GET with Range. Applies to visa links and BOOKING links only (max 40 per job, 8 concurrent).
Contract 1.6 (A8.4) `check_status`: OK (status < 400), BROKEN (404/410 or another error status), BLOCKED (401/403/429/451/503
or a challenge: the site refuses automatic checks; we never retry with other headers), UNREACHABLE (no response) and
NOT_CHECKED (never contacted: SSRF refusal, review platforms, authorized providers, airline sites, rail operators).
`verified` (= OK) is kept for compatibility.
"""

from __future__ import annotations

import asyncio

import httpx

from app.config import Settings
from app.models.common import Link, LinkCheck, LinkKind
from app.models.result import PlanResult
from app.services.link_policy import is_link_check_excluded, iter_links
from app.services.netguard import BlockedURL, RequestFailed, extra_blocked_hosts, safe_request

MAX_LINKS = 40
CONCURRENCY = 8


class LinkChecker:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self._http = http
        self._blocked = extra_blocked_hosts(settings.llm_base_url, settings.searxng_url)

    @staticmethod
    def _classify(status: int, headers: dict[str, str]) -> LinkCheck:
        if status < 400:
            return LinkCheck.OK
        if status in (404, 410):
            return LinkCheck.BROKEN
        server = headers.get("server", "").lower()
        challenged = headers.get("cf-mitigated", "").lower() == "challenge" or "cloudflare" in server or "akamai" in server
        if status in (401, 403, 429, 451, 503) or challenged:
            return LinkCheck.BLOCKED
        return LinkCheck.BROKEN

    async def check(self, url: str) -> LinkCheck:
        """HEAD, then GET with Range. The GET result wins when HEAD is 405/501. No retry with other headers."""
        result: LinkCheck | None = None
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
            except RequestFailed:
                result = LinkCheck.UNREACHABLE
                continue
            except BlockedURL:
                return LinkCheck.NOT_CHECKED  # SSRF refusal: we never contacted it
            result = self._classify(resp.status, resp.headers)
            if method == "HEAD" and resp.status in (405, 501):
                continue  # HEAD not supported: the GET result wins
            break  # OK, BROKEN and BLOCKED are final (a 403 is reported, never retried)
        return result or LinkCheck.NOT_CHECKED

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
        urls = [u for u in targets if not is_link_check_excluded(u)][:MAX_LINKS]
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(u: str) -> None:
            async with sem:
                status = await self.check(u)
            for link in targets[u]:
                link.verified = status is LinkCheck.OK
                link.check_status = status

        await asyncio.gather(*(one(u) for u in urls))
        return len(urls)
