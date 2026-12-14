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
