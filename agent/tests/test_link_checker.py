import httpx
import pytest
import respx

from app.models.common import LinkCheck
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
    assert await checker.check("https://good.example/ok") is LinkCheck.OK


@respx.mock
async def test_head_not_allowed_falls_back_to_ranged_get(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/p").respond(405)
    route = respx.get(f"https://{PUBLIC_IP}/p").respond(206)
    assert await checker.check("https://good.example/p") is LinkCheck.OK
    assert route.calls[0].request.headers["range"] == "bytes=0-0"


@respx.mock
async def test_dead_link(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/gone").respond(404)
    respx.get(f"https://{PUBLIC_IP}/gone").respond(404)
    assert await checker.check("https://good.example/gone") is LinkCheck.BROKEN


@pytest.mark.parametrize("host", ["private.example", "meta.example", "lo.example"])
async def test_private_targets_are_never_contacted(checker, resolver, host):
    with respx.mock(assert_all_called=False) as router:
        any_route = router.route().respond(200)
        assert await checker.check(f"https://{host}/") is LinkCheck.NOT_CHECKED  # SSRF refusal: never contacted
        assert not any_route.called


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://localhost/", "http://ollama:11434/"])
async def test_literal_internal_urls_blocked(checker, resolver, url):
    with respx.mock(assert_all_called=False) as router:
        any_route = router.route().respond(200)
        assert await checker.check(url) is LinkCheck.NOT_CHECKED
        assert not any_route.called


@respx.mock
async def test_redirect_to_private_ip_is_blocked(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/r").respond(302, headers={"location": "https://meta.example/secret"})
    respx.get(f"https://{PUBLIC_IP}/r").respond(302, headers={"location": "https://meta.example/secret"})
    assert await checker.check("https://good.example/r") is LinkCheck.NOT_CHECKED


def _result_with_links(links):
    from app.models.result import PlanResult
    from app.models.sections import VisaSection

    visa = VisaSection(destination_country="FR", residence_country="LB", summary="x")
    visa.steps = []
    res = PlanResult.model_construct(visa=visa, flights=None, hotels=None, itinerary=None, dining=None, essentials=None)
    visa.application = None
    return res, links


@respx.mock
async def test_verify_result_sets_check_status(checker, resolver, monkeypatch):
    from app.models.common import Link, LinkCheck
    from app.services import link_checker as lc

    ok, dead, skipped = (Link(url=u, label="x") for u in (
        "https://good.example/ok", "https://good.example/gone", "https://www.tripadvisor.com/Search?q=x"))
    assert ok.check_status is LinkCheck.NOT_CHECKED
    respx.head(f"https://{PUBLIC_IP}/ok").respond(200)
    respx.head(f"https://{PUBLIC_IP}/gone").respond(404)
    respx.get(f"https://{PUBLIC_IP}/gone").respond(404)
    res, _ = _result_with_links([ok, dead, skipped])
    monkeypatch.setattr(lc, "iter_links", lambda section: [ok, dead, skipped])
    assert await checker.verify_result(res) == 2  # the review platform is never contacted
    assert ok.check_status is LinkCheck.OK and ok.verified is True
    assert dead.check_status is LinkCheck.BROKEN and dead.verified is False
    assert skipped.check_status is LinkCheck.NOT_CHECKED


@respx.mock
async def test_403_blocked_and_not_retried_with_other_headers(checker, resolver):
    head = respx.head(f"https://{PUBLIC_IP}/b").respond(403)
    get = respx.get(f"https://{PUBLIC_IP}/b").respond(200)
    assert await checker.check("https://gov.example/b") is LinkCheck.BLOCKED
    assert head.call_count == 1 and not get.called


@respx.mock
async def test_challenge_header_blocked(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/c").respond(520, headers={"server": "cloudflare", "cf-mitigated": "challenge"})
    assert await checker.check("https://gov.example/c") is LinkCheck.BLOCKED


@respx.mock
async def test_timeout_unreachable(checker, resolver):
    respx.head(f"https://{PUBLIC_IP}/t").mock(side_effect=httpx.ConnectTimeout("x"))
    respx.get(f"https://{PUBLIC_IP}/t").mock(side_effect=httpx.ConnectTimeout("x"))
    assert await checker.check("https://gov.example/t") is LinkCheck.UNREACHABLE


@respx.mock
async def test_provider_airline_and_rail_hosts_not_contacted(checker, resolver, monkeypatch):
    from app.models.common import Link
    from app.services import link_checker as lc

    links = [Link(url=u, label="x") for u in (
        "https://www.vfsglobal.com/germany/lebanon", "https://visa.vfsglobal.com/lbn/en/deu", "https://www.mea.com.lb/",
        "https://www.bahn.de/", "https://www.tripadvisor.com/x")]
    res, _ = _result_with_links(links)
    monkeypatch.setattr(lc, "iter_links", lambda section: links)
    with respx.mock(assert_all_called=False) as router:
        any_route = router.route().respond(200)
        assert await checker.verify_result(res) == 0
        assert not any_route.called
    assert all(ln.check_status is LinkCheck.NOT_CHECKED for ln in links)


def test_rail_operators_loaded_and_commercial():
    from app.models.common import Trust
    from app.services.link_policy import classify, is_link_check_excluded, load_official_domains

    off = load_official_domains()
    assert off.rail_operators["DE"]["domain"] == "bahn.de" and off.rail_operators["DE"]["url"] == "https://www.bahn.de/"
    assert classify("https://www.bahn.de/", off) is Trust.COMMERCIAL and is_link_check_excluded("https://int.bahn.de/x", off)
    assert not is_link_check_excluded("https://www.auswaertiges-amt.de/", off)
