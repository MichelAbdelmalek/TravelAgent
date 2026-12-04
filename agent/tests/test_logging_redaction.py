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


async def test_orchestrator_run_logs_contain_no_prompt_output_url_or_request_field(orchestrator_cls, settings, monkeypatch, caplog):
    """Both orchestrators (classic and graph): a full hybrid job with planted request text and planted model output."""
    from app.models.request import PlanRequest

    from .conftest import load_example
    from .tabs_fixtures import dining_json, idea
    from .test_enrich_tabs import TabLLM, example_hotels, example_itin
    from .test_orchestrator_hybrid import make_env

    secret = "SECRET_NOTE_123"
    out_secret = "SECRETMODELOUTPUTXQ"
    d = load_example("plan-request.json")
    d["preferences"]["notes"] = secret
    d["dietary"] = {"tags": ["VEGETARIAN"], "allergies": [secret], "notes": secret}
    d["residence"]["permit_type"] = secret
    llm = TabLLM(
        itin=example_itin(),
        dining=dining_json([idea(title=out_secret), idea(city="Nice", title=out_secret + "B")]),
        hotels=example_hotels(),
        flights_text=f"{out_secret} summary",
    )
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    job = store.create(PlanRequest.model_validate(d))
    try:
        with caplog.at_level(logging.DEBUG):
            await orch.run(job)
    finally:
        await http.aclose()
    assert job.result is not None and out_secret in job.result.model_dump_json()  # the planted text really flowed
    text = "\n".join(JsonFormatter().format(r) for r in caplog.records if r.name.startswith("app."))
    assert text
    for needle in (secret, out_secret, "http", "Hotel Fictif", "Le Potager", str(job.job_id), "Paris"):
        assert needle not in text, needle


def test_skip_dates_are_logged_as_a_count_only(api, plan_request_json, caplog):
    """A14.5.3: no date string of `dates.skip_dates` reaches a log record, accepted or rejected."""
    plan_request_json["dates"] = {"mode": "EXACT", "start_date": "2027-05-01", "end_date": "2027-05-11",
                                  "skip_dates": ["2027-05-04", "2027-05-07"]}
    with caplog.at_level(logging.DEBUG):
        ok = api.request("POST", "/v1/plans", plan_request_json)
        assert ok.status_code == 202
        plan_request_json["dates"]["skip_dates"] = ["2027-05-04", "2027-05-04"]  # duplicate: rejected
        bad = api.request("POST", "/v1/plans", plan_request_json)
        assert bad.status_code == 400
    for s in ("2027-05-04", "2027-05-07"):
        assert s not in caplog.text
        assert all(s not in rec.getMessage() for rec in caplog.records)
