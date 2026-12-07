"""A15 T1: only `checked_by: person` confirms a curated row."""

from __future__ import annotations

from datetime import date

from app.services.link_policy import load_official_domains
from app.services.visa_centres import resolve_centre
from app.services.visa_kb import (
    Confidence,
    DocStatus,
    KbEntry,
    KbSource,
    get_kb,
    kb_rule_problems,
    person_confirmed,
)

TODAY = date(2026, 12, 5)
VFS = "https://visa.vfsglobal.com/lbn/en/deu"


def row(checked_by, conf=Confidence.MEDIUM, last_checked=date(2026, 12, 2), quote=None):
    data = {"residence": "LB", "destination": "DE", "channel": "VFS_GLOBAL", "provider_urls": [VFS]}
    if quote is not None:
        data["quote"] = quote
    return KbEntry(
        id="centre.lb.de", file="visa_centres.yaml", collection="centres",
        sources=(KbSource("https://beirut.diplo.de/lb-de/service/05-visaeinreise/2548734-2548734"),),
        last_checked=last_checked, checked_by=checked_by, confidence=conf, status_default=DocStatus.REQUIRED, data=data,
    )


def resolve(entry):
    return resolve_centre("LB", "DE", entry=entry, official=load_official_domains(), today=TODAY, stale_days=180)


def test_agent_curation_row_is_not_confirmed():
    assert not person_confirmed(row("agent_curation"))
    r = resolve(row("agent_curation"))
    assert r.channel == "VFS_GLOBAL" and not r.channel_confirmed and r.verify and r.confidence == "LOW"


def test_person_row_is_confirmed():
    assert person_confirmed(row("person"))
    r = resolve(row("person"))
    assert r.channel_confirmed and r.confidence == "MEDIUM"


def test_high_confidence_requires_person():
    fails, _ = kb_rule_problems([row("agent_curation", conf=Confidence.HIGH, quote="x")])  # a centres row
    assert any("HIGH" in f for f in fails)
    assert not kb_rule_problems([row("person", conf=Confidence.HIGH)])[0]


def test_agent_curation_requires_quote():
    fails, _ = kb_rule_problems([row("agent_curation", last_checked=date(2026, 12, 5))])
    assert any("quote" in f for f in fails)
    assert not kb_rule_problems([row("agent_curation", last_checked=date(2026, 12, 5), quote="in person at the centre")])[0]
    fails, warns = kb_rule_problems([row("agent_curation")])  # legacy row: warning only
    assert not fails and warns


def test_shipped_kb_passes_rules_and_centres_are_unconfirmed():
    kb = get_kb()
    assert not kb_rule_problems(kb.entries)[0]
    for e in kb.collection("centres"):
        if e.id in ("centre.eg.nl", "centre.lb.de", "centre.lb.nl", "centre.lb.fr"):  # confirmed by a person on 2026-12-06 (H14)
            assert e.checked_by == "person"
            continue
        assert e.checked_by != "person"  # the other shipped centres are not person-confirmed yet
