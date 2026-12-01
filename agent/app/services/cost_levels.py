"""Rough per-country cost levels (hotel, food, activities, local transport) for budget gap-filling.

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


def _levels(node: object) -> dict[str, dict[Tier, Decimal]]:
    if not isinstance(node, dict):
        raise CostLevelsError("bad levels block")
    out: dict[str, dict[Tier, Decimal]] = {}
    for f in _FIELDS:
        row = node.get(f)
        if not isinstance(row, dict):
            raise CostLevelsError(f"missing {f}")
        vals = {t: Decimal(str(row[t.value])) for t in Tier}
        if any(v <= 0 for v in vals.values()) or not (vals[Tier.BUDGET] <= vals[Tier.MID] <= vals[Tier.HIGH]):
            raise CostLevelsError(f"implausible {f}")
        out[f] = vals
    return out


@lru_cache
def _load(data_dir: str | None = None) -> tuple[dict[str, dict[str, dict[Tier, Decimal]]], dict[str, tuple[str, dict[str, dict[Tier, Decimal]]]]]:
    base = Path(data_dir) if data_dir else _DATA_DIR
    try:
        doc = yaml.safe_load(_verify(base))
        countries = {str(k).upper(): _levels(v["levels"]) for k, v in doc["countries"].items()}
        by_country: dict[str, tuple[str, dict[str, dict[Tier, Decimal]]]] = {}
        for rkey, r in doc["regions"].items():
            lv = _levels(r["levels"])
            for c in r["countries"]:
                by_country.setdefault(str(c).upper(), (str(rkey), lv))
    except CostLevelsError:
        raise
    except (KeyError, TypeError, ValueError, yaml.YAMLError, ArithmeticError) as exc:
        raise CostLevelsError("cost levels data malformed") from exc
    return {k: v for k, v in countries.items()}, by_country  # type: ignore[return-value]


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
        key, lv = "country", countries[iso]  # type: ignore[assignment]
    elif iso in regions:
        key, lv = regions[iso]
    else:
        return None
    return CostRates(
        country=iso, tier=tier, matched=key,
        hotel_room_night=lv["hotel_room_night"][tier], food_pp_day=lv["food_pp_day"][tier],
        activities_pp_day=lv["activities_pp_day"][tier], local_transport_pp_day=lv["local_transport_pp_day"][tier],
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
