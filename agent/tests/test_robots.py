from __future__ import annotations

import pytest

from app.services.netguard import BlockedURL, SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer
from app.services.robots import ROBOTS_MAX_BYTES, RobotsCache, robots_url_for

URL = "https://www.example-air.com/fares/paris"


def resp(body: str | bytes = "", status: int = 200, ctype: str = "text/plain") -> SafeResponse:
    b = body.encode() if isinstance(body, str) else body
    return SafeResponse(status=status, url="https://www.example-air.com/robots.txt", content_type=ctype, body=b, headers={})


class Fetcher:
    def __init__(self, result: SafeResponse | Exception) -> None:
        self.result = result
        self.calls: list[str] = []

    async def __call__(self, url: str) -> SafeResponse:
        self.calls.append(url)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_robots_url_for():
    assert robots_url_for("https://WWW.Example-Air.com/a/b?x=1") == "https://www.example-air.com/robots.txt"
    assert robots_url_for("http://a.example.com:8080/x") == "http://a.example.com:8080/robots.txt"
    assert robots_url_for("ftp://a.example.com/") is None


async def test_allow_and_disallow_rules():
    f = Fetcher(resp("User-agent: *\nDisallow: /private/\n"))
    rc = RobotsCache(f)
    assert await rc.allowed(URL) is True
    assert await rc.allowed("https://www.example-air.com/private/x") is False


async def test_disallow_all_and_our_agent_group():
    assert await RobotsCache(Fetcher(resp("User-agent: *\nDisallow: /\n"))).allowed(URL) is False
    ours = "User-agent: TravelAgentBot\nDisallow: /fares\n\nUser-agent: *\nDisallow:\n"
    assert await RobotsCache(Fetcher(resp(ours))).allowed(URL) is False


async def test_empty_robots_allows():
    assert await RobotsCache(Fetcher(resp(""))).allowed(URL) is True


@pytest.mark.parametrize(
    "result",
    [
        resp("", status=404),
        resp("", status=403),
        resp("", status=500),
        resp("", status=301),
        resp("User-agent: *\nDisallow:\n", ctype="text/html"),
        resp(b"x" * (ROBOTS_MAX_BYTES + 1)),
        BlockedURL("internal host"),
        RuntimeError("boom"),
    ],
)
async def test_fail_closed(result):
    rc = RobotsCache(Fetcher(result))
    verdict = await rc.check(URL)
    assert verdict.allowed is False and verdict.reason != "ok"


async def test_cached_24h_then_refetched():
    clock = Clock()
    f = Fetcher(resp("User-agent: *\nDisallow:\n"))
    rc = RobotsCache(f, ttl_s=86400, clock=clock)
    await rc.allowed(URL)
    await rc.allowed("https://www.example-air.com/other")
    assert len(f.calls) == 1
    clock.t = 86399
    await rc.allowed(URL)
    assert len(f.calls) == 1
    clock.t = 86401
    await rc.allowed(URL)
    assert len(f.calls) == 2


async def test_failure_cached_briefly_and_per_host():
    clock = Clock()
    f = Fetcher(resp("", status=404))
    rc = RobotsCache(f, failure_ttl_s=3600, clock=clock)
    assert not await rc.allowed(URL)
    assert not await rc.allowed(URL)
    assert len(f.calls) == 1
    assert not await rc.allowed("https://other.example-air.com/x")
    assert len(f.calls) == 2
    clock.t = 3601
    await rc.allowed(URL)
    assert len(f.calls) == 3


async def test_crawl_delay_exposed():
    rc = RobotsCache(Fetcher(resp("User-agent: *\nCrawl-delay: 7\nDisallow:\n")))
    v = await rc.check(URL)
    assert v.allowed and v.crawl_delay == 7.0


def test_breaker_opens_expires_and_is_per_host():
    clock = Clock()
    b = CircuitBreaker(ttl_s=3600, clock=clock)
    assert not b.is_open("a.example.com")
    b.trip("A.example.com", "status_429")
    assert b.is_open("a.example.com") and not b.is_open("b.example.com")
    clock.t = 3599
    assert b.is_open("a.example.com")
    clock.t = 3601
    assert not b.is_open("a.example.com")


async def test_pacer_spaces_requests_per_host():
    clock = Clock()
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)
        clock.t += s

    p = HostPacer(2.0, clock=clock, sleep=sleep)
    async with p.slot("a.example.com"):
        pass
    assert slept == []
    async with p.slot("a.example.com"):
        pass
    assert slept == [2.0]
    async with p.slot("b.example.com"):
        pass
    assert slept == [2.0]
    p.raise_interval("a.example.com", 5)
    assert p.wait_needed("a.example.com") == 5.0
