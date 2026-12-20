"""Fare sources settings (milestone 1, Aviasales): defaults, secrets, bounds, host pinning, env parity."""

import pathlib
import re

import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings
from tests.conftest import SECRET

FARE_DEFAULTS = {
    "FARE_SOURCES_ENABLED": "false",
    "FARE_MAX_REQUESTS_PER_HOUR": "60",
    "FARE_BREAKER_TTL_S": "900",
    "FARE_CACHE_TTL_S": "3600",
    "FARE_TIMEOUT_S": "8",
    "FARE_DEADLINE_S": "20",
}


def _settings(**kw):
    return Settings(agent_hmac_secret=SECRET, **kw)


def test_fare_defaults_off(settings):
    assert settings.fare_sources_enabled is False and settings.aviasales_enabled is False
    assert (settings.fare_max_requests_per_hour, settings.fare_breaker_ttl_s, settings.fare_cache_ttl_s) == (60, 900, 3600)
    assert (settings.fare_timeout_s, settings.fare_deadline_s) == (8.0, 20.0)


def test_aviasales_needs_flag_token_and_marker(settings):
    s = settings.model_copy(update={"fare_sources_enabled": True, "travelpayouts_token": SecretStr("tp-tok-123")})
    assert s.aviasales_enabled is False
    assert s.model_copy(update={"travelpayouts_marker": "777"}).aviasales_enabled is True


def test_empty_token_is_none():
    assert _settings(travelpayouts_token="").travelpayouts_token is None


def test_secrets_not_in_repr_or_dump():
    s = _settings(travelpayouts_token="tp-tok-123", travelpayouts_marker="mk-456")
    assert "tp-tok-123" not in repr(s) and "mk-456" not in repr(s)
    assert "tp-tok-123" not in str(s.model_dump())


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("fare_max_requests_per_hour", 0),
        ("fare_max_requests_per_hour", 301),
        ("fare_breaker_ttl_s", 59),
        ("fare_cache_ttl_s", 21601),
        ("fare_timeout_s", 21),
        ("fare_deadline_s", 4),
    ],
)
def test_fare_bounds(field, bad):
    with pytest.raises(ValidationError):
        _settings(**{field: bad})


def test_base_url_must_be_the_provider_host():
    with pytest.raises(ValidationError):
        _settings(travelpayouts_base_url="https://api.travelpayouts.com.evil.example")
    with pytest.raises(ValidationError):
        _settings(travelpayouts_base_url="http://api.travelpayouts.com")
    with pytest.raises(ValidationError):
        _settings(aviasales_book_base_url="https://www.aviasales.com.evil.example")
    with pytest.raises(ValidationError):
        _settings(aviasales_book_base_url="https://user@www.aviasales.com")


def test_fare_compose_and_env_parity():
    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in FARE_DEFAULTS.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={re.escape(default)}\b", env, re.M), name
    for name in ("TRAVELPAYOUTS_TOKEN", "TRAVELPAYOUTS_MARKER"):
        assert f"{name}: ${{{name}:-}}" in compose, name
        assert re.search(rf"^{name}=\s*(#.*)?$", env, re.M), name


DUFFEL_DEFAULTS = {
    "DUFFEL_ENV": "test",
    "DUFFEL_SUPPLIER_TIMEOUT_MS": "10000",
    "DUFFEL_LINKS_ENABLED": "false",
    "FARE_LINK_MAX_PER_JOB_PER_HOUR": "5",
    "FARE_LINK_MAX_PER_HOUR": "60",
}


def test_duffel_defaults_test_env_links_off(settings):
    assert settings.duffel_token is None and settings.duffel_env == "test"
    assert settings.duffel_base_url == "https://api.duffel.com" and settings.duffel_version == "v2"
    assert settings.duffel_supplier_timeout_ms == 10000
    assert settings.duffel_links_enabled is False and settings.duffel_links_hosts == "links.duffel.com"
    assert settings.web_public_base_url == "http://127.0.0.1:8080"
    assert (settings.fare_link_max_per_job_per_hour, settings.fare_link_max_per_hour) == (5, 60)
    assert settings.duffel_enabled is False and settings.duffel_live_ready is False


@pytest.mark.parametrize(
    ("token", "env", "ready"),
    [("duffel_test_x", "live", False), ("duffel_live_x", "test", False), ("duffel_live_x", "live", True)],
)
def test_live_ready_needs_live_token_and_env(token, env, ready):
    s = _settings(fare_sources_enabled=True, duffel_token=token, duffel_env=env)
    assert s.duffel_live_ready is ready


def test_live_token_with_test_env_rejected_at_startup_or_false():
    s = _settings(fare_sources_enabled=True, duffel_token="duffel_live_x", duffel_env="test")
    assert s.duffel_live_ready is False
    assert _settings(duffel_token="duffel_live_x", duffel_env="live").duffel_live_ready is False  # flag off


def test_duffel_token_not_in_repr():
    s = _settings(duffel_token="duffel_test_secretvalue")
    assert "duffel_test_secretvalue" not in repr(s) and "duffel_test_secretvalue" not in str(s.model_dump())
    assert _settings(duffel_token="").duffel_token is None


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("duffel_supplier_timeout_ms", 1999),
        ("duffel_supplier_timeout_ms", 20001),
        ("fare_link_max_per_job_per_hour", 0),
        ("fare_link_max_per_job_per_hour", 21),
        ("fare_link_max_per_hour", 0),
        ("fare_link_max_per_hour", 301),
        ("duffel_env", "prod"),
        ("duffel_base_url", "https://api.duffel.com.evil.example"),
        ("duffel_base_url", "http://api.duffel.com"),
    ],
)
def test_duffel_bounds(field, bad):
    with pytest.raises(ValidationError):
        _settings(**{field: bad})


def test_duffel_compose_and_env_parity():
    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in DUFFEL_DEFAULTS.items():
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={re.escape(default)}\b", env, re.M), name
    assert "DUFFEL_TOKEN: ${DUFFEL_TOKEN:-}" in compose
    assert re.search(r"^DUFFEL_TOKEN=\s*(#.*)?$", env, re.M)


def test_fare_nearby_bounds():
    s = _settings()
    assert (s.fare_nearby_depart_days, s.fare_nearby_length_days) == (7, 3)
    for field, bad in (("fare_nearby_depart_days", 0), ("fare_nearby_depart_days", 15),
                       ("fare_nearby_length_days", -1), ("fare_nearby_length_days", 8)):
        with pytest.raises(ValidationError):
            _settings(**{field: bad})
    root = pathlib.Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text()
    env = (root / ".env.example").read_text()
    for name, default in (("FARE_NEARBY_DEPART_DAYS", "7"), ("FARE_NEARBY_LENGTH_DAYS", "3")):
        assert f"{name}: ${{{name}:-{default}}}" in compose, name
        assert re.search(rf"^{name}={default}\b", env, re.M), name


def test_replan_flag_default_and_parity():
    root = pathlib.Path(__file__).resolve().parents[2]
    assert _settings().flight_replan_enabled is False
    assert (root / "docker-compose.yml").read_text().count("FLIGHT_REPLAN_ENABLED: ${FLIGHT_REPLAN_ENABLED:-false}") == 2
    assert "FLIGHT_REPLAN_ENABLED=false" in (root / ".env.example").read_text()
