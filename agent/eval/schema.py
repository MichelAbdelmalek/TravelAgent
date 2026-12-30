"""Eval brief schema and loader.

A brief is one traveller scenario: a PlanRequest payload plus what a correct plan must say.
`basis: confirmed` may only rest on curated rows a person signed off (CONFIRMED_ROWS).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.request import PlanRequest

# Rows with `checked_by: person` in agent/app/data/visa_requirements.yaml and visa_centres.yaml.
CONFIRMED_ROWS: frozenset[str] = frozenset(
    {
        "req.lb.schengen",
        "req.eg.schengen",
        "req.us.schengen",
        "centre.eg.nl",
        "centre.lb.nl",
        "centre.lb.de",
        "centre.lb.fr",
    }
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExpectedTraveler(_Strict):
    requirement: str
    apply_by: date | None = None
    documents: list[str] = Field(default_factory=list)


class Expected(_Strict):
    basis: Literal["confirmed", "unconfirmed"]
    per_traveler: dict[str, ExpectedTraveler] = Field(default_factory=dict)
    cost_tier: str | None = None
    lean_expected: bool | None = None
    must_say: list[str] = Field(default_factory=list)
    labels: dict[str, Literal["OFFICIAL", "ESTIMATED", "DRAFTED", "AI_WRITTEN"]] = Field(default_factory=dict)


class Brief(_Strict):
    id: str
    title: str
    request: dict[str, Any]
    expected: Expected
    notes: str = ""
    axes: list[str] = Field(default_factory=list)
    confirmed_rows: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Brief:
        PlanRequest.model_validate(self.request)
        if self.expected.basis == "confirmed":
            bad = sorted(set(self.confirmed_rows) - CONFIRMED_ROWS)
            if bad:
                raise ValueError(f"brief {self.id}: basis confirmed rests on unconfirmed rows: {', '.join(bad)}")
        return self


def load_briefs(dir: Path) -> list[Brief]:  # noqa: A002 - name fixed by the plan interface
    briefs: list[Brief] = []
    seen: dict[str, Path] = {}
    for path in sorted([*dir.glob("*.yaml"), *dir.glob("*.yml")]):
        brief = Brief.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if brief.id in seen:
            raise ValueError(f"duplicate brief id {brief.id!r} in {seen[brief.id].name} and {path.name}")
        seen[brief.id] = path
        briefs.append(brief)
    return sorted(briefs, key=lambda b: b.id)


def load_thresholds(path: Path) -> dict[str, float]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("thresholds file must be a mapping")
    out: dict[str, float] = {}
    for key, value in data.items():
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0.0 <= value <= 1.0:
            raise ValueError(f"threshold {key!r} must be a number from 0 to 1")
        out[str(key)] = float(value)
    return out
