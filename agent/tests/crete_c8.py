"""Cycle 8 (A14) fixture: the Crete brief of the review (EG to GR, two adults, 20 Oct to 5 Nov 2027)."""

from __future__ import annotations

import copy
import json
from decimal import Decimal

from app.models.common import BudgetItem
from app.models.request import PlanRequest
from app.services.link_policy import load_official_domains

from .test_budget import load_example

COVERS = ["FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"]


def crete_payload(covers=None, nationalities=(("EG",), ("US",)), interests=None, extra_prefs=None, dates_extra=None) -> dict:
    d = copy.deepcopy(load_example("plan-request.json"))
    d["residence"] = {"country": "EG", "status": "CITIZEN"}
    d["origin"] = {"city": "Cairo", "airport_iata": "CAI"}
    d["destination"] = {"country": "GR", "cities": ["Rethymno"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-10-20", "end_date": "2027-11-05", **(dates_extra or {})}
    d["travelers"] = [
        {"ref": "t1", "age_at_departure": 35, "age_group": "ADULT", "nationalities": list(nationalities[0]),
         "passport_expiry": "2030-01-01", "prior_visas": []},
        {"ref": "t2", "age_at_departure": 33, "age_group": "ADULT", "nationalities": list(nationalities[1]),
         "passport_expiry": "2030-01-01", "prior_visas": []},
    ]
    d["budget"] = {"amount": 3400, "currency": "USD", "scope": "TOTAL", "covers": list(covers or COVERS)}
    d["dietary"] = {"tags": [], "allergies": [], "notes": ""}
    d["preferences"]["interests"] = list(interests if interests is not None else [])
    d["preferences"]["accommodation"] = {"min_stars": None, "max_stars": None, "types": [], "rooms": 1, "must_have": [],
                                          **(extra_prefs or {})}
    d["preferences"]["flights"]["preferred_airlines"] = []
    d["preferences"]["notes"] = ""
    return d


def crete_request(**kw) -> PlanRequest:
    return PlanRequest.model_validate(crete_payload(**kw))


__all__ = ["crete_payload", "crete_request", "COVERS", "BudgetItem", "Decimal", "json", "load_official_domains"]
