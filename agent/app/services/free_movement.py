"""Free movement: EU, EEA and Swiss nationals need no visa for a Schengen state, Ireland or Cyprus.

A rule, like the own-country rule: no KB row, no source fact. The nationality list is in `visa_hints.yaml`; the
destinations are the Schengen members already used by the rest of the visa code, plus Ireland and Cyprus (EU
members outside Schengen, where EU/EEA/Swiss citizens still enter on a passport or national ID). Pure, no I/O after the first read.
"""

from __future__ import annotations

from functools import lru_cache

import yaml

from app.services.link_policy import _DATA_DIR, load_official_domains


@lru_cache
def free_movement_nationals() -> frozenset[str]:
    raw = yaml.safe_load((_DATA_DIR / "visa_hints.yaml").read_text(encoding="utf-8"))
    return frozenset(str(c).strip().upper() for c in raw.get("free_movement_nationals", []))


_EU_OUTSIDE_SCHENGEN = frozenset({"IE", "CY"})


def free_movement_destinations() -> frozenset[str]:
    return load_official_domains().schengen_members | _EU_OUTSIDE_SCHENGEN


def free_movement(nationality: str, destination: str) -> bool:
    nat, dest = nationality.strip().upper(), destination.strip().upper()
    return nat in free_movement_nationals() and dest in free_movement_destinations()
