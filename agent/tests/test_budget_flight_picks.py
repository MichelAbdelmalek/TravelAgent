from decimal import Decimal

import pytest

from app.models.common import BudgetItem, DataSource, Money
from app.models.sections import (
    FlightLabel,
    FlightOption,
    FlightPicks,
    FlightSection,
    PriceBasis,
    PriceScope,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services.budget import BudgetCalculator, flight_figure, pick_flight_option
from app.services.link_policy import load_official_domains

from .test_budget import FakeFx, req_with


def usd(x):
    return Money(amount=Decimal(x), currency="USD")


def opt(id_, price, basis=PriceBasis.OBSERVED_UNVERIFIED, low=None, high=None, **kw):
    return FlightOption(
        id=id_, price=usd(price) if price is not None else None, price_basis=basis,
        price_low=usd(low) if low is not None else None,
        price_high=usd(high) if high is not None else None, **kw,
    )


async def flight_line(flights, fx=None, **budget):
    req = req_with(**budget)
    brief = deterministic_brief(req, load_official_domains())
    b = await BudgetCalculator(fx or FakeFx(1.0)).compute(req, brief, flights=flights)
    return b, next((ln for ln in b.lines if ln.category == BudgetItem.FLIGHTS), None), req


def test_best_value_pick_beats_cheapest():
    fs = FlightSection(options=[opt("a", 300), opt("b", 500), opt("c", 400)],
                       picks=FlightPicks(cheapest_id="a", best_value_id="b"))
    assert pick_flight_option(fs).id == "b"


def test_falls_back_to_cheapest_pick_then_min():
    fs = FlightSection(options=[opt("a", 300), opt("b", 200)], picks=FlightPicks(cheapest_id="a"))
    assert pick_flight_option(fs).id == "a"
    assert pick_flight_option(FlightSection(options=[opt("a", 300), opt("b", 200)])).id == "b"


def test_pick_id_without_figure_is_skipped():
    fs = FlightSection(options=[opt("a", None), opt("b", 200)], picks=FlightPicks(best_value_id="a"))
    assert pick_flight_option(fs).id == "b"


def test_range_uses_upper_end():
    o = opt("a", 500, PriceBasis.ESTIMATED_RANGE, low=400, high=700)
    assert flight_figure(o) == (Decimal(700), "USD")
    assert flight_figure(opt("a", None, PriceBasis.ESTIMATED_RANGE, low=400, high=700))[0] == Decimal(700)
    assert flight_figure(opt("a", 500, PriceBasis.QUOTED, low=400, high=700))[0] == Decimal(500)


def test_no_priced_options_returns_none():
    assert pick_flight_option(FlightSection(options=[opt("a", None)])) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("basis", [PriceBasis.ESTIMATED_RANGE, PriceBasis.OBSERVED_UNVERIFIED])
async def test_unverified_basis_never_quoted(basis):
    fs = FlightSection(data_source=DataSource.WEB_SEARCH, options=[opt("a", 500, basis, low=400, high=600)],
                       picks=FlightPicks(best_value_id="a"))
    _, ln, _ = await flight_line(fs)
    assert ln.basis.value == "ESTIMATED"


@pytest.mark.asyncio
async def test_quoted_basis_is_quoted():
    fs = FlightSection(options=[opt("a", 500, PriceBasis.QUOTED, price_scope=PriceScope.TOTAL_ALL_TRAVELERS)])
    _, ln, _ = await flight_line(fs)
    assert ln.basis.value == "QUOTED"
    assert ln.amount.amount == Decimal("500.00")


@pytest.mark.asyncio
async def test_per_person_and_fx_and_label_fallback():
    o = opt("a", 100, PriceBasis.ESTIMATED_RANGE, low=80, high=120, price_scope=PriceScope.PER_PERSON,
            label=FlightLabel.BEST_VALUE)
    fs = FlightSection(options=[o])
    b, ln, req = await flight_line(fs, fx=FakeFx(2.0), **{})
    n = len(req.travelers)
    if req.budget.currency == "USD":
        assert ln.amount.amount == Decimal(120 * n).quantize(Decimal("0.01"))
    else:
        assert ln.amount.amount == Decimal(240 * n).quantize(Decimal("0.01"))
        assert b.fx_rates_used


@pytest.mark.asyncio
async def test_deterministic():
    fs = FlightSection(options=[opt("a", 300), opt("b", 300)])
    r1 = (await flight_line(fs))[1].amount
    r2 = (await flight_line(fs))[1].amount
    assert r1 == r2


# ---- flight multi-airport, task 5: flight_choices never change the single flight figure (pins; no red run possible,
# no reader of the figure looks at flight_choices)
def _with_choices(fs: FlightSection) -> FlightSection:
    from app.models.sections import FarePickLabel, FlightChoice

    from .test_budget_fare_picks import pick

    choices = [
        FlightChoice(airport_iata="BER", pick=pick(FarePickLabel.CHEAPEST, 90, i=4)),
        FlightChoice(airport_iata="MUC", pick=pick(FarePickLabel.BEST_BALANCE, 95, i=5)),
    ]
    return fs.model_copy(update={"flight_choices": choices})


def _flight_texts(req, brief, fs):
    import json

    from app.orchestration.fallbacks import deterministic_highlights
    from app.orchestration.synthesizer import flights_summary_payload

    return (
        json.dumps(flights_summary_payload(req, fs), default=str),
        " | ".join(deterministic_highlights(req, brief, flights=fs)),
    )


@pytest.mark.asyncio
async def test_choices_do_not_change_figure_when_picks_exist():
    from app.models.sections import FarePickLabel

    from .test_budget_fare_picks import pick, web_option

    base = FlightSection(options=[web_option(520)], fare_picks=[pick(FarePickLabel.BEST_BALANCE, 480)])
    with_c = _with_choices(base)
    b0, l0, req = await flight_line(base)
    b1, l1, _ = await flight_line(with_c)
    assert l1.amount == l0.amount
    assert b1.model_dump() == b0.model_dump()
    assert pick_flight_option(with_c).id == "fp_1"
    brief = deterministic_brief(req, load_official_domains())
    t0, h0 = _flight_texts(req, brief, base)
    t1, h1 = _flight_texts(req, brief, with_c)
    assert (t1, h1) == (t0, h0)
    assert "480" in t1 and "90" not in t1.replace("1900", "")


@pytest.mark.asyncio
async def test_choices_without_picks_leave_budget_identical():
    base = FlightSection(options=[opt("a", 300), opt("b", 500)], picks=FlightPicks(cheapest_id="a", best_value_id="b"))
    b0, _, req = await flight_line(base)
    b1, _, _ = await flight_line(_with_choices(base))
    assert b1.model_dump() == b0.model_dump()
    # country-only hub mode: no options, no picks, only choices -> same budget as an empty section
    empty = FlightSection()
    e0, _, _ = await flight_line(empty)
    e1, el, _ = await flight_line(_with_choices(empty))
    assert e1.model_dump() == e0.model_dump()
    assert el is None or "90" not in str(el.amount)


@pytest.mark.asyncio
async def test_nearby_choices_never_change_budget_or_summary():
    from app.models.sections import FarePickLabel, FlightChoice

    from .test_budget_fare_picks import pick, web_option

    def nearby(fs):
        cs = [FlightChoice(airport_iata="BER", pick=pick(FarePickLabel.CHEAPEST, 90, i=4), dates_differ=True),
              FlightChoice(airport_iata="MUC", pick=pick(FarePickLabel.BEST_BALANCE, 95, i=5), dates_differ=True)]
        return fs.model_copy(update={"flight_choices": cs})

    empty = FlightSection()
    e0, l0, req = await flight_line(empty)
    e1, l1, _ = await flight_line(nearby(empty))
    assert e1.model_dump() == e0.model_dump() and (l1 is None) == (l0 is None)
    brief = deterministic_brief(req, load_official_domains())
    assert _flight_texts(req, brief, nearby(empty)) == _flight_texts(req, brief, empty)
    base = FlightSection(options=[web_option(520)], fare_picks=[pick(FarePickLabel.BEST_BALANCE, 480)])
    b0, m0, _ = await flight_line(base)
    b1, m1, _ = await flight_line(nearby(base))
    assert m1.amount == m0.amount and b1.model_dump() == b0.model_dump()
    assert pick_flight_option(nearby(base)).id == "fp_1"
    assert _flight_texts(req, brief, nearby(base)) == _flight_texts(req, brief, base)


# ---- flight pick and re-plan, task 3: a chosen pick is the one flight figure
def _chosen_choices(chosen, amounts=(400, 300), picks=None, ccy="USD", converted=None):
    from app.models.sections import FarePickLabel, FlightChoice

    from .test_budget_fare_picks import pick

    choices = [
        FlightChoice(airport_iata="BER", pick=pick(FarePickLabel.CHEAPEST, amounts[0], i=4, ccy=ccy, converted=converted)),
        FlightChoice(airport_iata="MUC", pick=pick(FarePickLabel.BEST_BALANCE, amounts[1], i=5, ccy=ccy, converted=converted)),
    ]
    return FlightSection(fare_picks=picks or [], flight_choices=choices, chosen_flight_id=chosen)


@pytest.mark.asyncio
async def test_chosen_choice_is_the_budget_line():
    b, ln, req = await flight_line(_chosen_choices("fp_4"))
    assert ln is not None and ln.amount.amount == Decimal(400) * b.travelers_count
    assert ln.description.startswith("Flights: Your chosen flight, ")
    b0, l0, _ = await flight_line(_chosen_choices(None))
    assert l0 is not None and l0.description.startswith("Distance-based rough estimate to ")  # no fare: the hub estimate, not the chosen line


@pytest.mark.asyncio
async def test_chosen_wins_everywhere():
    from app.models.sections import FarePickLabel
    from app.services.flight_figure import fare_pick_option, pick_cheapest_option

    from .test_budget_fare_picks import pick

    picks = [pick(FarePickLabel.BEST_BALANCE, 500, i=1), pick(FarePickLabel.CHEAPEST, 350, i=2)]
    fs = _chosen_choices("fp_5", picks=picks)
    assert pick_flight_option(fs).id == "fp_5"
    assert pick_cheapest_option(fs).id == "fp_5"
    assert fare_pick_option(fs, FarePickLabel.CHEAPEST).id == "fp_5"
    from app.services.flight_figure import best_balance_pick_text

    assert best_balance_pick_text(fs).startswith("Your chosen flight:")
    b, ln, req = await flight_line(fs, amount=Decimal(100))
    assert ln.amount.amount == Decimal(300) * b.travelers_count
    from app.models.sections import BudgetStatus

    assert b.status == BudgetStatus.OVER
    assert not any("cheapest flight option" in s for s in b.savings_tips or [])
    brief = deterministic_brief(req, load_official_domains())
    t, h = _flight_texts(req, brief, fs)
    assert "Your chosen flight" in t and "Your chosen flight" in h
    assert "Best balance fare pick" not in t + h
    lean, ll, _ = await _lean_line(fs)
    assert ll is not None and "300" in str(ll.amount.amount / lean.travelers_count)


async def _lean_line(flights):
    from app.config import get_settings
    from app.services.budget import CostProfile
    from app.services.lean_plan import LeanParams

    req = req_with()
    brief = deterministic_brief(req, load_official_domains())
    b = await BudgetCalculator(FakeFx(1.0), lean=LeanParams.from_settings(get_settings())).compute(
        req, brief, flights=flights, profile=CostProfile.LEAN
    )
    return b, next((ln for ln in b.lines if ln.category == BudgetItem.FLIGHTS), None), req


@pytest.mark.asyncio
async def test_chosen_in_other_currency_without_conversion_is_ignored():
    fs = _chosen_choices("fp_4", ccy="EUR")
    assert pick_flight_option(fs, "USD") is None
    _, ln, _ = await flight_line(fs)
    assert ln is not None and ln.description.startswith("Distance-based rough estimate to ")  # the unusable choice adds no chosen line


@pytest.mark.asyncio
async def test_unusable_chosen_keeps_label_picks():
    from app.models.sections import FarePickLabel, FlightChoice
    from app.services.flight_figure import best_balance_pick_text, pick_cheapest_option

    from .test_budget_fare_picks import pick, web_option

    base = FlightSection(
        options=[web_option(520)],
        fare_picks=[pick(FarePickLabel.BEST_BALANCE, 480, i=1), pick(FarePickLabel.CHEAPEST, 350, i=2)],
    )
    eur = FlightChoice(airport_iata="BER", pick=pick(FarePickLabel.CHEAPEST, 100, i=4, ccy="EUR"))
    pinned = base.model_copy(update={"flight_choices": [eur], "chosen_flight_id": "fp_4"})
    plain = base.model_copy(update={"flight_choices": [eur]})
    b0, _, req = await flight_line(plain, amount=Decimal(100))
    b1, _, _ = await flight_line(pinned, amount=Decimal(100))
    assert b1.model_dump() == b0.model_dump()
    assert pick_flight_option(pinned, "USD").id == "fp_1" and pick_cheapest_option(pinned, "USD").id == "fp_2"
    assert best_balance_pick_text(pinned, "USD") == best_balance_pick_text(plain, "USD")
    assert best_balance_pick_text(pinned, "USD").startswith("Best balance fare pick")
    brief = deterministic_brief(req, load_official_domains())
    assert _flight_texts(req, brief, pinned) == _flight_texts(req, brief, plain)


@pytest.mark.asyncio
async def test_unknown_chosen_id_changes_nothing():
    from app.models.sections import FarePickLabel

    from .test_budget_fare_picks import pick, web_option

    base = FlightSection(options=[web_option(520)], fare_picks=[pick(FarePickLabel.BEST_BALANCE, 480)])
    pinned = base.model_copy(update={"chosen_flight_id": "fp_9"})
    b0, _, req = await flight_line(base)
    b1, _, _ = await flight_line(pinned)
    assert b1.model_dump() == b0.model_dump()
    assert pick_flight_option(pinned).id == "fp_1"
    brief = deterministic_brief(req, load_official_domains())
    assert _flight_texts(req, brief, pinned) == _flight_texts(req, brief, base)
