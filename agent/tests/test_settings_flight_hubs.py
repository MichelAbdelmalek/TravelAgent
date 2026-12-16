"""Flight multi-airport: the hub deadline must leave room inside the deterministic stage timeout."""

import pytest
from pydantic import ValidationError

from app.config import Settings


def _s(**kw):
    return Settings(agent_hmac_secret="x" * 40, llm_base_url="http://llm.test/v1", llm_api_key="k", searxng_url="http://s.test", **kw)


def test_defaults_validate_and_hub_max_is_four():
    s = _s()
    assert s.flight_hub_max == 4 and s.flight_hub_deadline_s + s.fare_deadline_s < s.deterministic_stage_timeout_s - 20


def test_deadline_too_large_for_stage_timeout_is_rejected():
    with pytest.raises(ValidationError):
        _s(flight_hub_deadline_s=60.0, fare_deadline_s=20.0, deterministic_stage_timeout_s=90.0)
    with pytest.raises(ValidationError):
        _s(flight_hub_deadline_s=121.0)
