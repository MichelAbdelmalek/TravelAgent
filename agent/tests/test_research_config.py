"""A6.T2: secondary sources, never-fetch review platforms, JSON raw fetch, startup validation."""

import httpx
import pytest
import respx
from pydantic import ValidationError

from app.config import Settings
from app.models.common import Trust
from app.services import netguard
from app.services.link_policy import classify, is_never_fetch, load_official_domains
from app.services.usage import UsageTracker
from app.tools.web import JSON_CONTENT_TYPES, FetchPolicy, WebToolkit
from tests.conftest import SECRET

PUBLIC_IP = "93.184.216.34"
OSM = ("nominatim.openstreetmap.org", "overpass-api.de")


@pytest.fixture
def resolver(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


@pytest.fixture
async def toolkit(settings):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as http:
        yield WebToolkit(settings, http, UsageTracker(10**9), load_official_domains())


def test_secondary_hosts_grant_no_trust():
    off = load_official_domains()
    assert set(OSM) <= set(off.secondary)
    assert "en.wikipedia.org" not in off.secondary and "en.wikivoyage.org" not in off.secondary
    for h in OSM:
        assert classify(f"https://{h}/x", off) is Trust.UNKNOWN
        assert h not in off.all_government and h not in off.fetch_extra and h not in off.providers


async def test_visa_official_policy_rejects_secondary_hosts(toolkit, resolver):
    tool = next(t for t in toolkit.tools(max_searches=0, max_fetches=3, fetch_policy=FetchPolicy("official")) if t.name == "web_fetch")
    for h in OSM:
        with respx.mock(assert_all_called=False) as router:
            route = router.route().respond(200)
            out = await tool.execute({"url": f"https://{h}/search?q=x"})
            assert "error" in out and not route.called


@pytest.mark.parametrize("mode", ["open", "official", "allowlist"])
@pytest.mark.parametrize("host", ["www.tripadvisor.com", "maps.google.com", "www.yelp.com", "www.thefork.com", "www.google.com", "opentable.com", "zomato.com"])
async def test_review_platforms_rejected_by_every_fetch_path(toolkit, resolver, mode, host):
    policy = FetchPolicy(mode, frozenset({"tripadvisor.com", "google.com", host}))
    tool = next(t for t in toolkit.tools(max_searches=0, max_fetches=3, fetch_policy=policy) if t.name == "web_fetch")
    with respx.mock(assert_all_called=False) as router:
        route = router.route().respond(200, html="<p>x</p>")
        out = await tool.execute({"url": f"https://{host}/a"})
        assert "error" in out and not route.called
        from app.services.netguard import BlockedURL

        with pytest.raises(BlockedURL):
            await toolkit.fetch_raw(f"https://{host}/a", policy)
        assert not route.called
    assert is_never_fetch(f"https://{host}/a")


@respx.mock
async def test_fetch_raw_json_path_only_when_requested(toolkit, resolver):
    from app.services.netguard import UnsupportedContentType

    respx.get(f"https://{PUBLIC_IP}/search").respond(200, json=[{"lat": "1"}])
    policy = FetchPolicy("allowlist", frozenset({"nominatim.openstreetmap.org"}))
    with pytest.raises(UnsupportedContentType):
        await toolkit.fetch_raw("https://nominatim.openstreetmap.org/search?q=x", policy)
    resp = await toolkit.fetch_raw(
        "https://nominatim.openstreetmap.org/search?q=x", policy, allowed_content_types=JSON_CONTENT_TYPES, max_bytes=512_000
    )
    assert resp.status == 200 and resp.content_type == "application/json"


def _settings(**kw):
    return Settings(agent_hmac_secret=SECRET, **kw)


def test_startup_validation_of_osm_urls():
    assert _settings().place_verify_nominatim_url.startswith("https://nominatim.openstreetmap.org")
    with pytest.raises(ValidationError):
        _settings(place_verify_nominatim_url="https://evil.example/")
    with pytest.raises(ValidationError):
        _settings(place_verify_overpass_url="http://overpass-api.de/api/interpreter")
    with pytest.raises(ValidationError):
        _settings(place_verify_nominatim_url="https://user:pw@nominatim.openstreetmap.org/")
    ok = _settings(place_verify_nominatim_url="https://nominatim.lan.example/", place_verify_self_hosts="nominatim.lan.example")
    assert ok.place_verify_nominatim_url.endswith("/")


def test_bounds_and_defaults():
    s = _settings()
    assert s.entry_research_max_pairs == 4 and s.entry_research_max_searches == 8 and s.entry_research_max_fetches == 6 and s.dining_max_walk_min == 20 and s.dining_deep_llm_max_calls == 4
    assert "MENU_READ" in s.enrich_steps and "REVIEW_SUMMARY" in s.enrich_steps
    for kw in ({"entry_research_max_pairs": 7}, {"dining_menu_max_bytes": 2_000_000}, {"place_verify_deadline_s": 1000}):
        with pytest.raises(ValidationError):
            _settings(**kw)


# ----------------------------------------------------------------------------- A7 (cycle 1) settings


A7_DEFAULTS = {
    "LEAN_PLAN_ENABLED": "true", "LEAN_PLAN_TRIGGER": "OVER_OR_WITHIN", "LEAN_MAX_PAID_PER_DAY": "1",
    "LEAN_MAX_DAYTRIP_DAYS": "2", "LEAN_CLUSTER_KM": "10", "LEAN_MIN_NIGHTS": "2", "LEAN_ACTIVITY_FACTOR": "0.5",
    "LEAN_PEAK_FACTOR": "1.15", "LEAN_TEXT_MAX_TOKENS": "90", "NEARBY_CANDIDATES_ENABLED": "true",
    "NEARBY_RADIUS_KM": "40", "NEARBY_MAX_CANDIDATES": "8", "NEARBY_DEADLINE_S": "15",
    "VISA_APPOINTMENT_LEAD_DAYS": "21", "FLIGHT_STALE_PHRASE_DAYS": "45",
}


def test_a7_defaults_and_step_order(settings):
    s = settings
    assert s.lean_plan_enabled and s.lean_plan_trigger == "OVER_OR_WITHIN" and s.nearby_radius_km == 40
    steps = Settings(agent_hmac_secret=SECRET).enrich_steps
    assert "LEAN_TEXT" not in steps and steps.index("HOTELS") < steps.index("SYNTH")  # A8: removed from the default


@pytest.mark.parametrize(
    "field,bad",
    [("lean_max_paid_per_day", 4), ("lean_max_daytrip_days", 6), ("lean_cluster_km", 1), ("lean_min_nights", 0),
     ("lean_activity_factor", 1.5), ("lean_peak_factor", 0.9), ("lean_text_max_tokens", 10), ("nearby_radius_km", 100),
     ("nearby_max_candidates", 13), ("nearby_deadline_s", 1.0), ("visa_appointment_lead_days", 100),
     ("flight_stale_phrase_days", 3), ("lean_plan_trigger", "ALWAYS")],
)
def test_a7_bounds_are_enforced(field, bad):
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret=SECRET, **{field: bad})


def test_a7_compose_and_env_example_mirror_the_defaults():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in A7_DEFAULTS.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={re.escape(default)}\b", env, re.M), name
    default_steps = Settings(agent_hmac_secret=SECRET).llm_enrich_steps
    assert f"${{LLM_ENRICH_STEPS:-{default_steps}}}" in compose
    assert f"LLM_ENRICH_STEPS={default_steps} " in env


# ----------------------------------------------------------------------------- A8 (cycle 2) settings


def test_a8_defaults():
    s = Settings(agent_hmac_secret=SECRET)  # the shared fixture switches the OSM lookups off
    assert s.budget_tier_mid_min_ratio == 1.0 and s.hotels_tokens_per_city == 150 and s.nearby_min_km == 12
    assert s.nearby_daytrip_min_nights == 3 and s.rail_detour_factor == 1.25 and s.rail_max_km == 900
    assert s.intercity_enabled and s.place_verify_elsewhere_check and s.veg_osm_enabled
    assert "leisure=park" in s.lean_free_classes
    assert "LEAN_TEXT" not in s.enrich_steps


def test_lean_text_still_known_step_but_not_default():
    from app.orchestration.enrich import KNOWN_STEPS

    assert "LEAN_TEXT" in KNOWN_STEPS and "LEAN_TEXT" not in Settings(agent_hmac_secret=SECRET).enrich_steps


@pytest.mark.parametrize(
    "field,bad",
    [("budget_tier_mid_min_ratio", 0.5), ("budget_tier_mid_min_ratio", 1.5), ("hotels_tokens_per_city", 50),
     ("nearby_min_km", 2), ("nearby_min_km", 50), ("nearby_daytrip_min_nights", 1), ("rail_detour_factor", 0.9),
     ("rail_max_km", 100), ("veg_osm_max_per_city", 30), ("veg_osm_radius_km", 40), ("veg_osm_deadline_s", 1.0),
     ("lean_free_osm_classes", "Park=garden"), ("lean_free_osm_classes", ",".join(f"a=b{chr(97 + i)}" for i in range(13)))],
)
def test_a8_bounds_are_enforced(field, bad):
    with pytest.raises(ValidationError):
        _settings(**{field: bad})


def test_nearby_min_must_be_below_radius():
    with pytest.raises(ValidationError):
        _settings(nearby_min_km=40, nearby_radius_km=30)


A8_DEFAULTS = {
    "BUDGET_TIER_MID_MIN_RATIO": "1.0", "HOTELS_TOKENS_PER_CITY": "150", "PLACE_VERIFY_ELSEWHERE_CHECK": "true",
    "NEARBY_MIN_KM": "12", "NEARBY_DAYTRIP_MIN_NIGHTS": "3", "RAIL_DETOUR_FACTOR": "1.25", "RAIL_MAX_KM": "900",
    "INTERCITY_ENABLED": "true", "VEG_OSM_ENABLED": "true", "VEG_OSM_MAX_PER_CITY": "8", "VEG_OSM_RADIUS_KM": "4",
    "VEG_OSM_DEADLINE_S": "15",
}


def test_a8_compose_and_env_parity():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in A8_DEFAULTS.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={re.escape(default)}\b", env, re.M), name
    default_classes = Settings(agent_hmac_secret=SECRET).lean_free_osm_classes
    assert f"LEAN_FREE_OSM_CLASSES: ${{LEAN_FREE_OSM_CLASSES:-{default_classes}}}" in compose
    assert f"LEAN_FREE_OSM_CLASSES={default_classes} " in env


@pytest.mark.parametrize(
    "field,bad",
    [("osm_breaker_transient_s", 10), ("osm_breaker_transient_s", 900), ("osm_retry_backoff_s", 2), ("osm_retry_after_max_s", 5),
     ("place_verify_itinerary_s", 2), ("place_verify_dining_s", 1), ("place_verify_hotels_s", 100)],
)
def test_a9_bounds_are_enforced(field, bad):
    with pytest.raises(ValidationError):
        _settings(**{field: bad})


def test_a9_cross_field_rules():
    with pytest.raises(ValidationError):
        _settings(osm_retry_backoff_s=20, osm_retry_after_max_s=15)
    s = _settings()
    assert s.osm_breaker_transient_s == 120 and s.hotels_named is False and s.nearby_require_wikidata is True
    assert s.place_verify_overpass_url == "https://overpass-api.de/api/interpreter"


A9_DEFAULTS = {
    "OSM_BREAKER_TRANSIENT_S": "120", "OSM_RETRY_BACKOFF_S": "8", "OSM_RETRY_AFTER_MAX_S": "30",
    "PLACE_VERIFY_ITINERARY_S": "20", "PLACE_VERIFY_DINING_S": "10", "PLACE_VERIFY_HOTELS_S": "10",
    "HOTELS_NAMED": "false", "NEARBY_REQUIRE_WIKIDATA": "true",
}


def test_a9_compose_and_env_parity():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in A9_DEFAULTS.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={re.escape(default)}\b", env, re.M), name


A10_DEFAULTS = {
    "VISA_CHANNEL_FETCH_ENABLED": "true", "VISA_CHANNEL_FETCH_TIMEOUT_S": "12", "VISA_CHANNEL_CACHE_TTL": "604800",
    "OSM_OUTAGE_TRIPS": "2", "OSM_OUTAGE_WINDOW_S": "1800", "OSM_OUTAGE_MEMO_S": "900",
    "PLACE_VERIFY_HIT_CACHE_TTL": "2592000", "VEG_WEB_ENABLED": "true", "VEG_WEB_MAX_QUERIES_PER_CITY": "2",
    "VEG_WEB_MAX_PER_CITY": "6", "VEG_WEB_DEADLINE_S": "15", "SEASONAL_HIGHLIGHTS_ENABLED": "true",
    "SEASONAL_MAX_LOOKUPS": "4",
}


@pytest.mark.parametrize(
    "field,bad",
    [("visa_channel_fetch_timeout_s", 1), ("visa_channel_fetch_timeout_s", 60), ("visa_channel_cache_ttl", -1),
     ("visa_channel_cache_ttl", 99999999), ("osm_outage_trips", 1), ("osm_outage_trips", 9),
     ("osm_outage_window_s", 100), ("osm_outage_memo_s", 100), ("osm_outage_memo_s", 5000),
     ("place_verify_hit_cache_ttl", -5), ("veg_web_max_queries_per_city", 0), ("veg_web_max_queries_per_city", 3),
     ("veg_web_max_per_city", 9), ("veg_web_deadline_s", 1), ("seasonal_max_lookups", 9)],
)
def test_a10_bounds_are_enforced(field, bad):
    with pytest.raises(ValidationError):
        _settings(**{field: bad})


def test_a10_memo_must_exceed_transient_breaker():
    with pytest.raises(ValidationError):
        _settings(osm_breaker_transient_s=600, osm_outage_memo_s=400, osm_outage_trips=2)
    s = _settings()
    assert s.osm_outage_memo_s > s.osm_breaker_transient_s
    for name in ("visa_channel_fetch_enabled", "veg_web_enabled", "seasonal_highlights_enabled"):
        assert Settings.model_fields[name].default is True  # tests switch them off by env (conftest); production defaults on


def test_a10_compose_and_env_parity():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in A10_DEFAULTS.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={re.escape(default)}\b", env, re.M), name


def test_llm_reasoning_effort_setting():
    assert Settings.model_fields["llm_reasoning_effort"].default == ""
    for ok in ("", "none", "low", "medium", "high"):
        assert _settings(llm_reasoning_effort=ok).llm_reasoning_effort == ok
    with pytest.raises(ValidationError):
        _settings(llm_reasoning_effort="max")


def test_llm_reasoning_effort_compose_and_env_parity():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    assert "LLM_REASONING_EFFORT: ${LLM_REASONING_EFFORT:-}" in (root / "docker-compose.yml").read_text()
    assert re.search(r"^LLM_REASONING_EFFORT=$", (root / ".env.example").read_text(), re.M)
