"""Deterministic comfort and value scoring for flight options (docs/process/PLAN_AMENDMENT_FLIGHTS.md A2.4, version fs-3: A16.ASK 4,
no comfort or value number unless the stop count is STATED; an estimated duration is never scored).

Pure functions: no LLM, no network, no clock. Every string written to ``reasons``, ``missing`` and
``violates_prefs`` is generated here from a fixed vocabulary plus validated codes (IATA), so it is safe to
feed to an LLM later. Nothing from page text is copied.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from app.models.common import Confidence
from app.models.sections import (
    FlightLabel,
    FlightOption,
    FlightPicks,
    FlightScoring,
    FlightSegment,
    OfferKind,
    PriceBasis,
    StopsBasis,
)

if TYPE_CHECKING:
    from app.config import Settings
    from app.models.request import FlightPrefs

SCORING_VERSION = "fs-3"
WARN_NO_OPTION_MATCHES_PREFS = "NO_OPTION_MATCHES_PREFS"
WARN_COMFORT_NOT_DETERMINED = "COMFORT_NOT_DETERMINED"

_IATA3 = re.compile(r"[A-Z]{3}")
_PICK_LABELS = (FlightLabel.CHEAPEST, FlightLabel.BEST_VALUE, FlightLabel.MOST_COMFORTABLE)
_BASIS_RANK = {PriceBasis.QUOTED: 0, PriceBasis.ESTIMATED_RANGE: 1, PriceBasis.OBSERVED_UNVERIFIED: 2}
_INF = float("inf")
_PRICE_TIE = Decimal("1.01")  # within 1% counts as a tie
_SCORE_TIE = 1  # within 1 point counts as a tie
_MAX_REASONS = 5


@dataclass(frozen=True)
class ScoringConfig:
    """All tunables. Defaults are the plan's; ``from_settings`` maps the FLIGHT_* env vars."""

    w_price: float = 0.5
    w_comfort: float = 0.3
    w_duration: float = 0.2
    pen_stop: float = 12.0
    pen_tight: float = 10.0
    tight_intl_min: int = 60
    tight_domestic_min: int = 45
    pen_long_layover: float = 2.5
    long_layover_min: int = 180
    cap_long_layover: float = 20.0
    pen_overnight: float = 15.0
    pen_redeye: float = 8.0
    pen_early: float = 5.0
    pen_late: float = 4.0
    pen_excess_10min: float = 1.0
    cap_excess: float = 30.0
    pen_self_transfer: float = 15.0
    pen_airport_change: float = 20.0
    pen_bag: float = 5.0
    bonus_preferred: float = 5.0
    pen_unknown_stops: float = 12.0
    unknown_stops_comfort_cap: int = 55
    pen_unknown_layover: float = 5.0
    pen_unknown_redeye: float = 2.0
    pen_unknown_bags: float = 2.5

    def __post_init__(self) -> None:
        ws = (self.w_price, self.w_comfort, self.w_duration)
        if min(ws) < 0 or sum(ws) <= 0:
            raise ValueError("flight weights must be >= 0 and sum to more than 0")

    @classmethod
    def from_settings(cls, s: Settings) -> ScoringConfig:
        return cls(
            w_price=s.flight_w_price,
            w_comfort=s.flight_w_comfort,
            w_duration=s.flight_w_duration,
            pen_stop=s.flight_pen_stop,
            pen_tight=s.flight_pen_tight,
            tight_intl_min=s.flight_tight_intl_min,
            tight_domestic_min=s.flight_tight_domestic_min,
            pen_long_layover=s.flight_pen_long_layover,
            long_layover_min=s.flight_long_layover_min,
            cap_long_layover=s.flight_cap_long_layover,
            pen_overnight=s.flight_pen_overnight,
            pen_redeye=s.flight_pen_redeye,
            pen_early=s.flight_pen_early,
            pen_late=s.flight_pen_late,
            pen_excess_10min=s.flight_pen_excess_10min,
            cap_excess=s.flight_cap_excess,
            pen_self_transfer=s.flight_pen_self_transfer,
            pen_airport_change=s.flight_pen_airport_change,
            pen_bag=s.flight_pen_bag,
            bonus_preferred=s.flight_bonus_preferred,
            pen_unknown_stops=s.flight_pen_unknown_stops,
            unknown_stops_comfort_cap=s.flight_unknown_stops_comfort_cap,
            pen_unknown_layover=s.flight_pen_unknown_layover,
            pen_unknown_redeye=s.flight_pen_unknown_redeye,
            pen_unknown_bags=s.flight_pen_unknown_bags,
        )


@dataclass(frozen=True)
class ScoringPrefs:
    """The user's flight preferences, decoupled from the request model.

    ``cabin_class`` is carried for completeness; it does not change any formula (fares are compared
    within one cabin).
    """

    cabin_class: str = "ECONOMY"
    max_stops: int | None = None
    preferred_airlines: tuple[str, ...] = ()
    avoid_overnight: bool = False
    checked_bags: int = 0

    @classmethod
    def from_flight_prefs(cls, p: FlightPrefs) -> ScoringPrefs:
        return cls(
            cabin_class=str(p.cabin_class),
            max_stops=p.max_stops,
            preferred_airlines=tuple(str(a).upper() for a in p.preferred_airlines),
            avoid_overnight=p.avoid_overnight,
            checked_bags=p.checked_bags,
        )


@dataclass
class ScoringResult:
    options: list[FlightOption]
    picks: FlightPicks
    scoring: FlightScoring
    warnings: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers


def _round_half_up(x: float | Decimal) -> int:
    return int(Decimal(str(x)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _clamp(v: int, lo: int = 0, hi: int = 100) -> int:
    return max(lo, min(hi, v))


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60}h {minutes % 60:02d}m"


def nonstop_estimate_minutes(distance_km: float | None) -> int | None:
    """great_circle_km / 800 * 60 + 30, rounded half up. None when the distance is unknown."""
    if distance_km is None or distance_km <= 0:
        return None
    return _round_half_up(Decimal(str(distance_km)) / 800 * 60 + 30)


def _parse_local(value: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _direction_time_penalty(segs: Sequence[FlightSegment], cfg: ScoringConfig) -> tuple[float, bool, bool] | None:
    """(penalty, early_departure, late_arrival) for one direction, or None when times are unknown."""
    if not segs:
        return None
    dep = _parse_local(segs[0].depart_at_local)
    arr = _parse_local(segs[-1].arrive_at_local)
    if dep is None and arr is None:
        return None
    pen = 0.0
    early = late = False
    if dep is not None and dep.hour < 6:
        pen += cfg.pen_early
        early = True
    if arr is not None and (arr.hour >= 23 or arr.hour < 5):
        pen += cfg.pen_late
        late = True
    return pen, early, late


def _paying_price(o: FlightOption, paying: int, *, low: bool = False) -> Decimal | None:
    """Price per paying traveler in the request currency, or None if unusable."""
    m = o.price_low if (low and o.price_low is not None) else o.price
    if m is None or m.amount <= 0:
        return None
    amt = Decimal(m.amount)
    # A range option's price is the median; scope refers to what the number covers.
    if o.price_scope.value == "TOTAL_ALL_TRAVELERS" and paying > 1:
        amt = amt / paying
    return amt


def _is_outlier(o: FlightOption) -> bool:
    return bool(o.price_observations) and all(p.outlier for p in o.price_observations)


def _preferred_all_segments(o: FlightOption, preferred: Iterable[str]) -> bool:
    pref = {a.upper() for a in preferred}
    if not pref:
        return False
    segs = [*o.outbound, *o.inbound]
    codes = [s.carrier_code.upper() for s in segs] if segs else [c.upper() for c in o.carriers]
    return bool(codes) and all(c in pref for c in codes)


@dataclass
class _Comfort:
    score: int | None
    confidence: Confidence
    reasons: list[str]
    missing: list[str]


def _stops_stated(o: FlightOption) -> bool:
    """fs-3: stops count only when a source states them (price observation or route info), or for a concrete itinerary.
    An assumed hub routing or an unknown count is never scored."""
    return o.stops is not None and (o.stops_basis is StopsBasis.STATED or o.kind is OfferKind.ITINERARY)


def _comfort(
    o: FlightOption,
    prefs: ScoringPrefs,
    cfg: ScoringConfig,
    d_ref: int | None,
    domestic: bool,
) -> _Comfort:
    if not _stops_stated(o):
        why = "Routing is assumed, not stated in a source" if o.stops is not None else "Number of stops not stated"
        return _Comfort(None, Confidence.LOW, [why], ["stops"])
    pen = 0.0
    bonus = 0.0
    missing: list[str] = []
    reasons_hi: list[str] = []  # negatives, in priority order
    reasons_lo: list[str] = []  # positives and notes
    known = {"stops": False, "duration": False, "layover": False, "overnight": False, "red_eye": False}
    bags_requested = prefs.checked_bags > 0
    via = [v for v in o.via_iata if _IATA3.fullmatch(v)]
    via_txt = f" in {via[0]}" if via else ""

    # --- stops
    if o.stops is None:
        pen += cfg.pen_unknown_stops
        missing.append("stops")
        reasons_hi.append("Number of stops unknown")
    else:
        known["stops"] = True
        pen += cfg.pen_stop * o.stops
        if o.stops == 0:
            reasons_lo.append("Non-stop")
        else:
            reasons_hi.append(f"{o.stops} stop" + ("s" if o.stops > 1 else ""))

    # --- layovers (only meaningful with at least one stop)
    if o.stops == 0:
        known["layover"] = known["overnight"] = True
    elif o.longest_layover_minutes is None:
        pen += cfg.pen_unknown_layover  # also when stops are unknown (fs-2)
        missing.append("layover")
    else:
        known["layover"] = True
        lay = o.longest_layover_minutes
        tight_limit = cfg.tight_domestic_min if domestic else cfg.tight_intl_min
        if lay < tight_limit:
            pen += cfg.pen_tight
            reasons_hi.append(f"Tight connection{via_txt} ({_hhmm(lay)})")
        if lay > cfg.long_layover_min:
            started = math.ceil((lay - cfg.long_layover_min) / 30)
            pen += min(cfg.cap_long_layover, cfg.pen_long_layover * started)
            reasons_hi.append(f"Long layover{via_txt} ({_hhmm(lay)})")
    if o.stops != 0:
        if o.overnight_layover is None:
            if o.stops is None or "layover" not in missing:
                missing.append("overnight")
        else:
            known["overnight"] = True
            if o.overnight_layover:
                pen += cfg.pen_overnight
                lay_txt = f" ({_hhmm(o.longest_layover_minutes)})" if o.longest_layover_minutes else ""
                reasons_hi.insert(0, f"Overnight layover{via_txt}{lay_txt}")

    # --- red-eye
    if o.red_eye is None:
        pen += cfg.pen_unknown_redeye
        missing.append("red_eye")
    else:
        known["red_eye"] = True
        if o.red_eye:
            pen += cfg.pen_redeye * (2 if prefs.avoid_overnight else 1)
            reasons_hi.append("Red-eye flight")

    # --- departure / arrival times, averaged over the directions that have segments
    dirs = [r for r in (_direction_time_penalty(o.outbound, cfg), _direction_time_penalty(o.inbound, cfg)) if r]
    if dirs:
        pen += sum(d[0] for d in dirs) / len(dirs)
        if any(d[1] for d in dirs):
            reasons_hi.append("Departure in the early hours")
        if any(d[2] for d in dirs):
            reasons_hi.append("Late-night arrival")

    # --- excess duration
    if o.total_duration_minutes is not None and o.total_duration_minutes > 0:
        known["duration"] = not o.duration_is_estimated
        if d_ref is not None and o.total_duration_minutes > d_ref:
            started = math.ceil((o.total_duration_minutes - d_ref) / 10)
            pen += min(cfg.cap_excess, cfg.pen_excess_10min * started)
    else:
        missing.append("duration")

    # --- self transfer / airport change (unknown = no penalty, not tracked)
    if o.self_transfer:
        pen += cfg.pen_self_transfer
        reasons_hi.append("Self-transfer (separate tickets)")
    if o.airport_change:
        pen += cfg.pen_airport_change
        reasons_hi.append("Airport change at connection")

    # --- bags
    if bags_requested:
        if o.checked_bags_included is None:
            pen += cfg.pen_unknown_bags
            missing.append("bags")
        else:
            short = max(0, prefs.checked_bags - o.checked_bags_included)
            if short:
                pen += cfg.pen_bag * short
                reasons_hi.append(
                    f"Checked bags: {prefs.checked_bags} requested, {o.checked_bags_included} included"
                )

    # --- preferred airline
    if _preferred_all_segments(o, prefs.preferred_airlines):
        bonus += cfg.bonus_preferred
        reasons_lo.append("Preferred airline on all segments")

    score = _clamp(_round_half_up(100 - pen + bonus))
    if o.stops is None:
        score = min(score, cfg.unknown_stops_comfort_cap)

    tracked = [*known.values()]
    if bags_requested:
        tracked.append(o.checked_bags_included is not None)
    ratio = sum(tracked) / len(tracked)
    conf = Confidence.HIGH if ratio >= 0.8 else Confidence.MEDIUM if ratio >= 0.5 else Confidence.LOW
    if o.stops is None:
        conf = Confidence.LOW
    return _Comfort(score, conf, [*reasons_hi, *reasons_lo], missing)


def _violations(o: FlightOption, prefs: ScoringPrefs) -> list[str]:
    out: list[str] = []
    if prefs.max_stops is not None and o.stops is not None and o.stops > prefs.max_stops:
        out.append("MAX_STOPS")
    if prefs.avoid_overnight and (o.overnight_layover is True or o.red_eye is True):
        out.append("AVOID_OVERNIGHT")
    return out


def _conf_rank(c: Confidence) -> int:
    return {Confidence.LOW: 0, Confidence.MEDIUM: 1, Confidence.HIGH: 2}[c]


# ----------------------------------------------------------------------------- public API


def score_flights(
    options: Sequence[FlightOption],
    prefs: ScoringPrefs | FlightPrefs | None = None,
    *,
    cfg: ScoringConfig | None = None,
    paying_travelers: int = 1,
    nonstop_estimate: int | None = None,
    domestic: bool = False,
) -> ScoringResult:
    """Score options, choose the three picks, label the winners.

    Returns copies; the inputs are not mutated. Options with a blank id get ``opt-<n>`` (1-based).
    ``nonstop_estimate`` is minutes (see ``nonstop_estimate_minutes``); ``paying_travelers`` divides
    TOTAL_ALL_TRAVELERS prices; ``domestic`` selects the tight-connection threshold.
    """
    cfg = cfg or ScoringConfig()
    if prefs is None:
        sp = ScoringPrefs()
    elif isinstance(prefs, ScoringPrefs):
        sp = prefs
    else:
        sp = ScoringPrefs.from_flight_prefs(prefs)
    paying = max(1, paying_travelers)

    opts = [o.model_copy(deep=True) for o in options]
    for i, o in enumerate(opts, 1):
        if not o.id:
            o.id = f"opt-{i}"
    scoring = FlightScoring(
        version=SCORING_VERSION, w_price=cfg.w_price, w_comfort=cfg.w_comfort, w_duration=cfg.w_duration
    )
    if not opts:
        return ScoringResult([], FlightPicks(), scoring, [])

    warnings: list[str] = []
    viol = {o.id: _violations(o, sp) for o in opts}
    eligible = [o for o in opts if not viol[o.id]]
    if not eligible:
        warnings.append(WARN_NO_OPTION_MATCHES_PREFS)
        eligible = list(opts)
    elig_ids = {o.id for o in eligible}

    # --- reference values
    durations = [o.total_duration_minutes for o in opts if o.total_duration_minutes and o.total_duration_minutes > 0]
    refs = [*durations, *([nonstop_estimate] if nonstop_estimate and nonstop_estimate > 0 else [])]
    d_ref_global = min(refs) if refs else None

    price: dict[str, Decimal | None] = {}
    price_low: dict[str, Decimal | None] = {}
    for o in opts:
        usable = not _is_outlier(o)
        price[o.id] = _paying_price(o, paying) if usable else None
        price_low[o.id] = _paying_price(o, paying, low=True) if usable else None
    priced_elig = [price[o.id] for o in eligible if price[o.id] is not None]
    p_min = min(priced_elig) if priced_elig else None  # type: ignore[type-var]

    for o in opts:
        o.violates_prefs = viol[o.id]
        c = _comfort(o, sp, cfg, d_ref_global, domestic)
        o.comfort_score = c.score
        o.comfort_confidence = c.confidence
        missing = list(c.missing)

        pi = price[o.id]
        if pi is not None and p_min is not None:
            o.price_score = _clamp(_round_half_up(Decimal(100) * p_min / pi))
        else:
            o.price_score = None
            missing.insert(0, "price")

        d = o.total_duration_minutes
        if d and d > 0 and not o.duration_is_estimated:
            ref = d_ref_global if d_ref_global is not None else d
            o.duration_score = _clamp(_round_half_up(Decimal(100) * ref / d))
        else:
            o.duration_score = None

        if o.price_score is None or o.comfort_score is None:
            o.value_score = None  # fs-3: no value number without a price and a comfort rating
        else:
            parts = [(cfg.w_price, o.price_score), (cfg.w_comfort, o.comfort_score)]
            if o.duration_score is not None:
                parts.append((cfg.w_duration, o.duration_score))
            wtot = sum(Decimal(str(w)) for w, _ in parts)
            val = sum(Decimal(str(w)) * sc for w, sc in parts) / wtot if wtot else Decimal(0)
            o.value_score = _clamp(_round_half_up(val))

        reasons = list(c.reasons)
        for v in o.violates_prefs:
            reasons.insert(0, "Exceeds maximum stops" if v == "MAX_STOPS" else "Conflicts with avoid-overnight")
        o.reasons = reasons[:_MAX_REASONS]
        o.missing = missing

    picks = _choose_picks(opts, elig_ids, price, price_low)
    if eligible and picks.most_comfortable_id is None:
        warnings.append(WARN_COMFORT_NOT_DETERMINED)
    _apply_labels(opts, picks)
    return ScoringResult(opts, picks, scoring, warnings)


def _dur_key(o: FlightOption) -> float:
    return float(o.total_duration_minutes) if o.total_duration_minutes else _INF


def _choose_picks(
    opts: list[FlightOption],
    elig_ids: set[str],
    price: dict[str, Decimal | None],
    price_low: dict[str, Decimal | None],
) -> FlightPicks:
    elig = [o for o in opts if o.id in elig_ids]
    cheapest_id = best_value_id = None

    # Cheapest: min price (price_low for ranges), outliers already excluded (price None).
    pool = [o for o in elig if price_low[o.id] is not None]
    if pool:
        best = min(price_low[o.id] for o in pool)  # type: ignore[type-var]
        tied = [o for o in pool if price_low[o.id] <= best * _PRICE_TIE]  # type: ignore[operator]
        tied.sort(
            key=lambda o: (
                -(o.comfort_score or 0),
                _dur_key(o),
                _BASIS_RANK.get(o.price_basis, 9),
                -len(o.price_observations),
                o.id,
            )
        )
        cheapest_id = tied[0].id

    # Best value: max value_score.
    pool = [o for o in elig if o.value_score is not None]
    if pool:
        best_v = max(o.value_score or 0 for o in pool)
        tied = [o for o in pool if (o.value_score or 0) >= best_v - _SCORE_TIE]
        tied.sort(key=lambda o: (price[o.id] if price[o.id] is not None else _INF, -(o.comfort_score or 0), o.id))
        best_value_id = tied[0].id

    # Most comfortable (fs-2): options with unknown stops are never in the pool.
    # T1: stops known and confidence >= MEDIUM; T2: stops known.
    known = [o for o in elig if o.comfort_score is not None and o.stops is not None]
    pool = [o for o in known if _conf_rank(o.comfort_confidence) >= 1] or known
    comfortable_id = None
    if pool:
        best_c = max(o.comfort_score or 0 for o in pool)
        tied = [o for o in pool if (o.comfort_score or 0) >= best_c - _SCORE_TIE]
        tied.sort(key=lambda o: (_dur_key(o), price[o.id] if price[o.id] is not None else _INF, o.id))
        comfortable_id = tied[0].id

    return FlightPicks(cheapest_id=cheapest_id, best_value_id=best_value_id, most_comfortable_id=comfortable_id)


def _apply_labels(opts: list[FlightOption], picks: FlightPicks) -> None:
    won = {
        FlightLabel.CHEAPEST: picks.cheapest_id,
        FlightLabel.BEST_VALUE: picks.best_value_id,
        FlightLabel.MOST_COMFORTABLE: picks.most_comfortable_id,
    }
    for o in opts:
        keep = [lbl for lbl in o.labels if lbl not in _PICK_LABELS]
        mine = [lbl for lbl in _PICK_LABELS if won[lbl] == o.id]
        o.labels = [*mine, *keep]
        if o.labels:
            o.label = o.labels[0]
