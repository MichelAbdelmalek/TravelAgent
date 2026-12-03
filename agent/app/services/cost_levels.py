"""Rough per-country cost levels (hotel, food, activities, local transport) for budget gap-filling.

A7.1 adds optional keys per country (hostel bed, cheap food, day-trip transport, peak months); a missing key is None/empty.

`data/cost_levels.yaml` holds curated *rough planning figures* in USD, never quotes. Its SHA-256 is pinned in
`data/CHECKSUMS` and verified on first load; a mismatch raises `CostLevelsError` (fail closed: the budget
then simply has no table lines and reports the category as not estimated).

Lookup order: exact country, then the region that lists the country, else None (no global default).
All money maths is `Decimal`, rounded with `budget.q2`.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from pathlib import Path

import yaml

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_FILE = "cost_levels.yaml"
_FIELDS = ("hotel_room_night", "food_pp_day", "activities_pp_day", "local_transport_pp_day")


class CostLevelsError(RuntimeError):
    pass


class Tier(StrEnum):
    BUDGET = "budget"
    MID = "mid"
    HIGH = "high"


@dataclass(frozen=True)
class CostRates:
    """USD figures for one country and tier. hotel is per room-night, the rest per adult per day."""

    country: str
    tier: Tier
    hotel_room_night: Decimal
    food_pp_day: Decimal
    activities_pp_day: Decimal
    local_transport_pp_day: Decimal
    matched: str  # "country" or the region key
    # A7.1 optional table keys (BUDGET-tier only); None = not in the table, the code then falls back, nothing is invented
    hostel_bed_night: Decimal | None = None  # one dorm bed per night
    food_pp_day_cheap: Decimal | None = None  # supermarket, bakery and street food, per adult per day
    day_trip_transport_pp: Decimal | None = None  # return regional transport for one day trip, per adult
    peak_months: tuple[int, ...] = ()  # high-season months for airfares (empty = unknown)


def _verify(base: Path) -> bytes:
    try:
        pinned = None
        for line in (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) != 2:
                raise CostLevelsError("malformed CHECKSUMS line")
            if parts[1].lstrip("*") == _FILE:
                pinned = parts[0].lower()
        raw = (base / _FILE).read_bytes()
    except OSError as exc:
        raise CostLevelsError("cost levels data unreadable") from exc
    if not pinned:
        raise CostLevelsError("no pinned checksum for cost_levels.yaml")
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise CostLevelsError("checksum mismatch for cost_levels.yaml")
    return raw


_OPTIONAL = ("hostel_bed_night", "food_pp_day_cheap", "day_trip_transport_pp")  # A7.1: each optional, {budget: N}


@dataclass(frozen=True)
class _Entry:
    levels: dict[str, dict[Tier, Decimal]]
    optional: dict[str, Decimal]  # only the keys present in the table; never invented
    peak_months: tuple[int, ...]


def _entry(levels_node: object, peak_node: object) -> _Entry:
    if not isinstance(levels_node, dict):
        raise CostLevelsError("bad levels block")
    out: dict[str, dict[Tier, Decimal]] = {}
    for f in _FIELDS:
        row = levels_node.get(f)
        if not isinstance(row, dict):
            raise CostLevelsError(f"missing {f}")
        vals = {t: Decimal(str(row[t.value])) for t in Tier}
        if any(v <= 0 for v in vals.values()) or not (vals[Tier.BUDGET] <= vals[Tier.MID] <= vals[Tier.HIGH]):
            raise CostLevelsError(f"implausible {f}")
        out[f] = vals
    optional: dict[str, Decimal] = {}
    for f in _OPTIONAL:
        row = levels_node.get(f)
        if row is None:
            continue
        if not isinstance(row, dict) or "budget" not in row:
            raise CostLevelsError(f"bad {f}")
        v = Decimal(str(row["budget"]))
        if v <= 0:
            raise CostLevelsError(f"implausible {f}")
        optional[f] = v
    peaks: tuple[int, ...] = ()
    if peak_node is not None:
        if not isinstance(peak_node, list) or not all(isinstance(m, int) and 1 <= m <= 12 for m in peak_node):
            raise CostLevelsError("bad peak_months")
        peaks = tuple(sorted(set(peak_node)))
    return _Entry(out, optional, peaks)


@lru_cache
def _load(data_dir: str | None = None) -> tuple[dict[str, _Entry], dict[str, tuple[str, _Entry]]]:
    base = Path(data_dir) if data_dir else _DATA_DIR
    try:
        doc = yaml.safe_load(_verify(base))
        countries = {str(k).upper(): _entry(v["levels"], v.get("peak_months")) for k, v in doc["countries"].items()}
        by_country: dict[str, tuple[str, _Entry]] = {}
        for rkey, r in doc["regions"].items():
            ent = _entry(r["levels"], r.get("peak_months"))
            for c in r["countries"]:
                by_country.setdefault(str(c).upper(), (str(rkey), ent))
    except CostLevelsError:
        raise
    except (KeyError, TypeError, ValueError, yaml.YAMLError, ArithmeticError) as exc:
        raise CostLevelsError("cost levels data malformed") from exc
    return countries, by_country


def intercity_rail_rate(country: str | None, tier: Tier, data_dir: Path | None = None) -> Decimal | None:
    """USD per km per adult for intercity rail (A8.8), or None when the table has no figure for the country.
    A missing BUDGET figure falls back to the MID figure (the conservative, higher one); nothing else is guessed."""
    if not country:
        return None
    try:
        _load(str(data_dir) if data_dir else None)
        base = Path(data_dir) if data_dir else _DATA_DIR
        doc = yaml.safe_load(_verify(base))
        row = (doc.get("intercity_rail_per_km") or {}).get(country.strip().upper())
        if not isinstance(row, dict):
            return None
        v = row.get(tier.value)
        if v is None and tier is Tier.BUDGET:
            v = row.get("mid")
        d = Decimal(str(v)) if v is not None else None
        return d if d is not None and d > 0 else None
    except (CostLevelsError, ArithmeticError, TypeError, ValueError, yaml.YAMLError):
        return None


def max_rail_rate_usd_per_km(data_dir: Path | None = None) -> Decimal | None:
    """A9.8b. The highest `high` rate in `intercity_rail_per_km` (else the highest `mid`, else the highest `budget`);
    None when the table has none. A WARNING THRESHOLD only: never shown as a price."""
    try:
        _load(str(data_dir) if data_dir else None)
        base = Path(data_dir) if data_dir else _DATA_DIR
        table = yaml.safe_load(_verify(base)).get("intercity_rail_per_km") or {}
        for key in ("high", "mid", "budget"):
            vals = [Decimal(str(r[key])) for r in table.values() if isinstance(r, dict) and r.get(key) is not None]
            vals = [v for v in vals if v > 0]
            if vals:
                return max(vals)
        return None
    except (CostLevelsError, ArithmeticError, TypeError, ValueError, yaml.YAMLError):
        return None


def load_cost_levels(data_dir: Path | None = None) -> None:
    """Verify and load now (raises CostLevelsError). Mainly for tests and startup checks."""
    _load(str(data_dir) if data_dir else None)


def lookup(country: str | None, tier: Tier = Tier.MID, data_dir: Path | None = None) -> CostRates | None:
    """Rates for an ISO2 country: exact, else its region, else None. None also when the data fails verification."""
    if not country:
        return None
    iso = country.strip().upper()
    try:
        countries, regions = _load(str(data_dir) if data_dir else None)
    except CostLevelsError:
        return None
    if iso in countries:
        key, ent = "country", countries[iso]
    elif iso in regions:
        key, ent = regions[iso]
    else:
        return None
    lv = ent.levels
    return CostRates(
        country=iso, tier=tier, matched=key,
        hotel_room_night=lv["hotel_room_night"][tier], food_pp_day=lv["food_pp_day"][tier],
        activities_pp_day=lv["activities_pp_day"][tier], local_transport_pp_day=lv["local_transport_pp_day"][tier],
        hostel_bed_night=ent.optional.get("hostel_bed_night"),
        food_pp_day_cheap=ent.optional.get("food_pp_day_cheap"),
        day_trip_transport_pp=ent.optional.get("day_trip_transport_pp"),
        peak_months=ent.peak_months,
    )


def tier_for(min_stars: int | None, max_stars: int | None, hostel_only: bool = False) -> Tier:
    """Deterministic tier from the star preference: <=2 budget, 3 or none mid, >=4 high. Hostel-only is budget."""
    if hostel_only:
        return Tier.BUDGET
    stars = max_stars or min_stars
    if stars is None or stars == 3:
        return Tier.MID
    return Tier.BUDGET if stars <= 2 else Tier.HIGH


def _q2(v: Decimal) -> Decimal:
    from app.services.budget import q2  # lazy: budget imports this module

    return q2(v)


def hotel_cost(r: CostRates, rooms: int, nights: int) -> Decimal:
    return _q2(r.hotel_room_night * rooms * nights)


def food_cost(r: CostRates, weight: Decimal, days: int) -> Decimal:
    return _q2(r.food_pp_day * weight * days)


def activities_cost(r: CostRates, weight: Decimal, pace_mult: Decimal, days: int) -> Decimal:
    return _q2(r.activities_pp_day * weight * pace_mult * days)


def transport_cost(r: CostRates, riders: int, days: int) -> Decimal:
    return _q2(r.local_transport_pp_day * riders * days)


def daily_food_per_person(r: CostRates) -> Decimal:
    return _q2(r.food_pp_day)


def daily_transport_per_person(r: CostRates) -> Decimal:
    return _q2(r.local_transport_pp_day)
