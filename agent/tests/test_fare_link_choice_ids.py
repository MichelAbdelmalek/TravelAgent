"""Flight multi-airport, task 4: the book-link route accepts choice pick ids (fp_4 and up) that exist in the plan."""

from decimal import Decimal

import httpx

from app.models.common import Money
from app.models.fares import FareBookLink
from app.models.sections import FareLeg, FarePick, FarePickLabel, FareSource, FlightChoice, PriceBasis
from app.services import fare_links
from app.services.fare_links import FareLinkError
from app.tools.fares.base import FareGate
from app.tools.fares.duffel import DuffelClient

from .test_fare_links import _job, _limiter, _settings
from .test_routes_fare_link import _patch, _put


def _choice(pid):
    pick = FarePick(
        id=pid, labels=[FarePickLabel.CHEAPEST], source=FareSource.DUFFEL_LIVE, price_basis=PriceBasis.QUOTED,
        price_per_person=Money(amount=Decimal("620.00"), currency="EUR"), outbound=FareLeg(from_iata="BEY", to_iata="BER"),
    )
    return FlightChoice(airport_iata="BER", pick=pick)


def test_route_accepts_choice_id_and_wide_pattern(api, monkeypatch):
    job = _job(pick_id="fp_4")
    _put(api, job)
    _patch(monkeypatch, FareBookLink(url="https://links.duffel.com/s/abc"))
    assert api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_4/book-link", {}).status_code == 200
    assert api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_12/book-link", {}).status_code == 200
    assert api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_123/book-link", {}).status_code == 404
    assert api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_0x/book-link", {}).status_code == 404
    for bad in ("fp_0", "fp_00", "fp_07"):
        assert api.request("POST", f"/v1/plans/{job.job_id}/fares/{bad}/book-link", {}).status_code == 404, bad


async def test_create_book_link_finds_pick_in_flight_choices(settings, monkeypatch):
    s = _settings(settings)
    job = _job(pick_id="fp_4")
    flights = job.result.flights
    job.result.flights = flights.model_copy(update={"fare_picks": [], "flight_choices": [_choice("fp_4")]})
    async with httpx.AsyncClient() as http:
        duffel = DuffelClient(http, s, FareGate(60, 900))
        calls = []

        async def fake_get_offer(offer_id):
            calls.append(offer_id)
            return None  # reaches the offer lookup, so the pick was found; expired offer is the honest answer

        monkeypatch.setattr(duffel, "get_offer", fake_get_offer)
        try:
            await fare_links.create_book_link(job, "fp_4", duffel=duffel, settings=s, limiter=_limiter(), http=http)
        except FareLinkError as exc:
            assert exc.code == "OFFER_EXPIRED" and calls


async def test_pick_id_not_in_plan_is_not_found(settings):
    s = _settings(settings)
    job = _job(pick_id="fp_4")
    job.fare_offers = {"fp_4": "off_1", "fp_50": "off_2"}  # an offer ref alone is not enough: the id must be in the plan
    job.result.flights = job.result.flights.model_copy(update={"fare_picks": [], "flight_choices": [_choice("fp_4")]})
    async with httpx.AsyncClient() as http:
        duffel = DuffelClient(http, s, FareGate(60, 900))
        try:
            await fare_links.create_book_link(job, "fp_50", duffel=duffel, settings=s, limiter=_limiter(), http=http)
            raise AssertionError("expected NOT_FOUND")
        except FareLinkError as exc:
            assert exc.code == "NOT_FOUND"
