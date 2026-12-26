"""Compose and env example wiring for the Google Places counter (names only, no secrets)."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.yml"
ENV_EXAMPLE = ROOT / ".env.example"


def test_compose_places_volume_and_defaults():
    c = yaml.safe_load(COMPOSE.read_text())
    a = c["services"]["agent"]
    assert "places_usage:/data/places" in a["volumes"] and "places_usage" in c["volumes"]
    assert a["read_only"] is True
    assert a["environment"]["PLACES_ENABLED"].startswith("${PLACES_ENABLED:-false}")
    assert a["environment"]["PLACES_MONTHLY_CAP"] == "${PLACES_MONTHLY_CAP:-800}"
    assert "ports" not in a


def test_env_example_has_no_key_value():
    text = ENV_EXAMPLE.read_text()
    assert re.search(r"^GOOGLE_PLACES_API_KEY=\s*(#.*)?$", text, re.M)
    assert re.search(r"^PLACES_ENABLED=false\b", text, re.M)
