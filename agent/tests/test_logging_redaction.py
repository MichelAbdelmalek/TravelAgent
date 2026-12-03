import json
import logging

from app.logging_setup import JsonFormatter

from .conftest import SignedClient  # noqa: F401


def _record(msg="hello", **extra):
    rec = logging.LogRecord("t", logging.INFO, __file__, 1, msg, (), None)
    for k, v in extra.items():
        setattr(rec, k, v)
    return rec


def test_only_allowlisted_extras_are_emitted():
    out = json.loads(JsonFormatter().format(_record(job_id="j1", agent="VISA", notes="SECRET_NOTE_123", body="x", traveler="Ann")))
    assert out["job_id"] == "j1" and out["agent"] == "VISA"
    assert "notes" not in out and "body" not in out and "traveler" not in out


def test_exception_message_is_not_logged():
    try:
        raise ValueError("SECRET_NOTE_123 inside exception")
    except ValueError:
        import sys

        rec = _record()
        rec.exc_info = sys.exc_info()
    text = JsonFormatter().format(rec)
    assert "SECRET_NOTE_123" not in text and json.loads(text)["exc_type"] == "ValueError"


def test_job_with_secret_notes_leaves_no_trace_in_logs(api, plan_request_json, caplog):
    plan_request_json["preferences"]["notes"] = "SECRET_NOTE_123"
    plan_request_json["dietary"]["notes"] = "SECRET_NOTE_123"
    with caplog.at_level(logging.DEBUG):
        r = api.request("POST", "/v1/plans", plan_request_json)
        assert r.status_code == 202
        bad = api.request("POST", "/v1/plans", {**plan_request_json, "unexpected": "SECRET_NOTE_123"})
        assert bad.status_code == 400
    assert "SECRET_NOTE_123" not in caplog.text
    assert all("SECRET_NOTE_123" not in rec.getMessage() for rec in caplog.records)



async def test_ai_fallback_line_has_no_names(settings, caplog):
    """A12.6: the ai_fallback lines carry step, code and a closed detail only (no city, restaurant or model text)."""
    import logging as _logging

    from .test_enrich_tabs import FakeRuntime, good_scripts, run_enrich

    caplog.set_level(_logging.DEBUG)
    rt = FakeRuntime({**good_scripts(), "ITINERARY": TimeoutError("Berlin Munich Amsterdam Kopps"), "DINING": RuntimeError("Kopps")})
    await run_enrich(settings, rt)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("ai_fallback ")]
    assert lines
    for ln in lines:
        assert not any(n in ln for n in ("Berlin", "Munich", "Amsterdam", "Kopps", "Paris"))
