import httpx
import pytest
import respx

from app.services import netguard
from app.services.link_checker import LinkChecker

PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def resolver(monkeypatch):
    table = {"private.example": ["192.168.1.10"], "meta.example": ["169.254.169.254"], "lo.example": ["127.0.0.1"]}

    async def fake(host):
        return table.get(host, [PUBLIC_IP])

    monkeypatch.setattr(netguard, "resolve_host", fake)


@pytest.fixture
async def checker(settings):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as http:
        yield LinkChecker(http, settings)


@respx.mock
async def test_alive_link(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/ok").respond(200)
    assert await checker.check("https://good.example/ok") is True


@respx.mock
async def test_head_not_allowed_falls_back_to_ranged_get(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/p").respond(405)
    route = respx.get(f"https://{PUBLIC_IP}/p").respond(206)
    assert await checker.check("https://good.example/p") is True
    assert route.calls[0].request.headers["range"] == "bytes=0-0"


@respx.mock
async def test_dead_link(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/gone").respond(404)
    respx.get(f"https://{PUBLIC_IP}/gone").respond(404)
    assert await checker.check("https://good.example/gone") is False


@pytest.mark.parametrize("host", ["private.example", "meta.example", "lo.example"])
async def test_private_targets_are_never_contacted(checker, resolver, host):
    with respx.mock(assert_all_called=False) as router:
        any_route = router.route().respond(200)
        assert await checker.check(f"https://{host}/") is False
        assert not any_route.called


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://localhost/", "http://ollama:11434/"])
async def test_literal_internal_urls_blocked(checker, resolver, url):
    with respx.mock(assert_all_called=False) as router:
        any_route = router.route().respond(200)
        assert await checker.check(url) is False
        assert not any_route.called


@respx.mock
async def test_redirect_to_private_ip_is_blocked(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/r").respond(302, headers={"location": "https://meta.example/secret"})
    respx.get(f"https://{PUBLIC_IP}/r").respond(302, headers={"location": "https://meta.example/secret"})
    assert await checker.check("https://good.example/r") is False
