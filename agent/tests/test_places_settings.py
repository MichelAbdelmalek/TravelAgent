import pytest
from pydantic import ValidationError

from app.agents.base import BaseSpecialist
from app.config import Settings

KEY = "k" * 39
_mp: list = []


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("PLACES_ENABLED", "GOOGLE_PLACES_API_KEY", "PLACES_MONTHLY_CAP", "PLACES_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    _mp[:] = [monkeypatch]


def make_settings(**kw) -> Settings:
    for k, v in kw.items():
        _mp[0].setenv(k, v)
    return Settings(agent_hmac_secret="s" * 40, llm_base_url="http://llm.test/v1", searxng_url="http://searx.test")


def test_places_defaults():
    s = make_settings()
    assert (s.places_flag, s.places_monthly_cap, s.places_max_cities_per_plan) == (False, 800, 3)
    assert (s.places_timeout_s, s.places_breaker_ttl_s) == (8.0, 900)
    assert s.places_counter_path == "/data/places/usage.json"
    assert s.places_base_url == "https://places.googleapis.com"
    assert s.places_enabled is False


@pytest.mark.parametrize("cap", ["0", "901", "-1"])
def test_places_cap_bounds(cap):
    with pytest.raises(ValidationError):
        make_settings(PLACES_MONTHLY_CAP=cap)


def test_key_alone_does_not_enable():
    s = make_settings(GOOGLE_PLACES_API_KEY=KEY)
    assert s.places_enabled is False and s.places_key_missing is False


def test_flag_without_key_is_key_missing():
    s = make_settings(PLACES_ENABLED="true")
    assert s.places_enabled is False and s.places_key_missing is True


def test_flag_and_key_enable():
    s = make_settings(PLACES_ENABLED="true", GOOGLE_PLACES_API_KEY=KEY)
    assert s.places_enabled is True and s.places_key_missing is False


def test_places_base_url_pinned():
    with pytest.raises(ValidationError):
        make_settings(PLACES_BASE_URL="https://evil.example")


def test_key_not_in_repr():
    assert KEY not in repr(make_settings(PLACES_ENABLED="true", GOOGLE_PLACES_API_KEY=KEY))


def test_no_llm_places_tool():
    import app.tools.places as p

    assert not hasattr(BaseSpecialist, "places_tools")
    assert not hasattr(p, "places_tool")
