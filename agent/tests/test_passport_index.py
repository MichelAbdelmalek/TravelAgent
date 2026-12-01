"""Indicative entry-type lookup (V5b) with synthetic fixture rows. No network, no real dataset."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx
import yaml

from app.agents.trace import RunTrace
from app.services import passport_index as pi
from app.services.link_policy import Trust, classify, load_official_domains
from app.services.passport_index import (
    EntryType,
    EntryValue,
    PassportIndexError,
    load_passport_index,
    resolve_entry,
)
from app.services.usage import UsageTracker
from app.tools.deeplinks import (
    PASSPORT_INDEX_CHECKER_LABEL,
    PASSPORT_INDEX_CHECKER_URL,
    passport_index_checker_link,
)
from app.tools.web import FetchPolicy, WebToolkit

from .netguard_helpers import block_network

FIXTURE = Path(__file__).parent / "fixtures" / "passport_index_fixture.csv"
TODAY = date(2026, 12, 1)


def make_dir(tmp_path: Path, data_date=date(2026, 10, 1), csv_text: str | None = None, rows: int | None = None) -> Path:
    csv_raw = (csv_text if csv_text is not None else FIXTURE.read_text()).encode()
    n = rows if rows is not None else max(0, len(csv_raw.decode().strip().splitlines()) - 1)
    meta = {
        "source_repo": "synthetic/test", "commit_sha": "0" * 40, "file_url": "synthetic", "data_date": data_date,
        "downloaded_on": date(2026, 11, 1), "rows": n, "licence": "MIT", "upstream": "passportindex.org",
        "upstream_terms_verified": False,
    }
    files = {pi.CSV_FILE: csv_raw, pi.LICENCE_FILE: b"MIT licence text (test)\n", pi.META_FILE: yaml.safe_dump(meta).encode()}
    lines = []
    for name, raw in files.items():
        (tmp_path / name).write_bytes(raw)
        lines.append(f"{hashlib.sha256(raw).hexdigest()}  {name}")
    (tmp_path / "CHECKSUMS").write_text("\n".join(lines) + "\n")
    return tmp_path


@pytest.fixture
async def toolkit(settings):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as http:
        yield WebToolkit(settings, http, UsageTracker(10**9), load_official_domains())


def fetch_tool(tk, policy):
    return next(t for t in tk.tools(max_searches=1, max_fetches=3, fetch_policy=policy) if t.name == "web_fetch")


@pytest.fixture
def index(tmp_path, monkeypatch):
    block_network(monkeypatch)
    return load_passport_index(make_dir(tmp_path))


@pytest.mark.parametrize(
    ("p", "d", "etype", "days"),
    [
        ("LB", "FR", EntryType.VISA_REQUIRED, None),
        ("LB", "TR", EntryType.VISA_FREE, 90),
        ("LB", "JO", EntryType.VISA_ON_ARRIVAL, None),
        ("LB", "EG", EntryType.EVISA, None),
        ("LB", "AU", EntryType.ETA_REQUIRED, None),
        ("FR", "JP", EntryType.VISA_FREE, 90),
        ("FR", "TH", EntryType.VISA_FREE, None),  # 'visa free' has no day count
        ("XX", "YY", EntryType.NO_ADMISSION, None),
        ("FR", "FR", EntryType.NOT_REQUIRED_RESIDENT, None),
        ("LB", "ZZ", EntryType.UNKNOWN, None),  # covid ban
        ("LB", "QQ", EntryType.UNKNOWN, None),  # -1 for a different country is not the own-country convention
    ],
)
def test_value_mapping(index, p, d, etype, days):
    r = index.lookup(p, d)
    assert (r.entry_type, r.max_stay_days) == (etype, days)


def test_missing_pair_is_none_and_lookup_is_case_insensitive(index):
    assert index.lookup("LB", "NO") is None
    assert index.lookup("lb", "fr").entry_type is EntryType.VISA_REQUIRED


@pytest.mark.parametrize("raw", ["0", "99999", "abc", "", "visa  free", "90 days"])
def test_odd_values_are_unknown(raw):
    assert pi.map_value(raw, "LB", "FR").entry_type is EntryType.UNKNOWN


def test_checksum_mismatch_disables_lookup(tmp_path, monkeypatch):
    base = make_dir(tmp_path)
    (base / pi.CSV_FILE).write_text("passport,destination,requirement\nLB,FR,visa free\n")
    with pytest.raises(PassportIndexError):
        load_passport_index(base)
    assert pi.get_passport_index(base) is None


def test_absent_files_disable_lookup_and_resolution_degrades(tmp_path, monkeypatch):
    block_network(monkeypatch)
    assert pi.get_passport_index(tmp_path) is None  # no files, no CHECKSUMS at all
    assert pi.get_passport_index() is None  # shipped state: dataset not approved, files absent
    r = resolve_entry(["LB"], "FR", index=None, today=TODAY)
    assert r.entry_type is EntryType.UNKNOWN and r.origin == "NONE"
    assert [w.code for w in r.warnings] == ["ENTRY_DATA_UNAVAILABLE"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"csv_text": "a,b,c\nLB,FR,visa free\n"},  # header
        {"csv_text": "passport,destination,requirement\nlbn,FR,visa free\n"},  # not ISO2
        {"csv_text": "passport,destination,requirement\nLB,FR,visa free\nLB,FR,visa required\n"},  # duplicate
        {"rows": 99},  # meta row count mismatch
    ],
)
def test_invalid_dataset_rejected(tmp_path, kwargs):
    with pytest.raises(PassportIndexError):
        load_passport_index(make_dir(tmp_path, **kwargs))


def test_empty_licence_rejected(tmp_path):
    base = make_dir(tmp_path)
    (base / pi.LICENCE_FILE).write_bytes(b"  \n")
    lines = [ln for ln in (base / "CHECKSUMS").read_text().splitlines() if pi.LICENCE_FILE not in ln]
    lines.append(f"{hashlib.sha256(b'  \n').hexdigest()}  {pi.LICENCE_FILE}")
    (base / "CHECKSUMS").write_text("\n".join(lines))
    with pytest.raises(PassportIndexError, match="licence"):
        load_passport_index(base)


def test_add_months_and_staleness_boundary():
    assert pi.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert not pi.is_stale(date(2026, 6, 1), date(2026, 12, 1), 6)
    assert pi.is_stale(date(2026, 6, 1), date(2026, 12, 2), 6)
    assert pi.is_stale(date(2026, 6, 1), date(2026, 8, 2), 2)


def test_stale_dataset_adds_warning_only_when_used(tmp_path, monkeypatch):
    idx = load_passport_index(make_dir(tmp_path, data_date=date(2026, 1, 1)))
    r = resolve_entry(["LB"], "FR", index=idx, today=TODAY)
    assert r.stale and "ENTRY_DATA_STALE" in [w.code for w in r.warnings]
    r2 = resolve_entry(["LB"], "NO", index=idx, today=TODAY)  # nothing used from the dataset
    assert not r2.stale and "ENTRY_DATA_STALE" not in [w.code for w in r2.warnings]
    fresh = load_passport_index(make_dir(tmp_path, data_date=date(2026, 11, 1)))
    assert not resolve_entry(["LB"], "FR", index=fresh, today=TODAY).stale


def test_multi_nationality_picks_most_favourable(index):
    r = resolve_entry(["LB", "FR"], "JP", index=index, today=TODAY)
    assert (r.entry_type, r.best_nationality, r.max_stay_days, r.origin) == (EntryType.VISA_FREE, "FR", 90, "DATASET")
    assert r.incomplete  # LB->JP is not in the dataset
    assert [(n.nationality, n.entry_type) for n in r.by_nationality] == [("LB", EntryType.UNKNOWN), ("FR", EntryType.VISA_FREE)]
    # TR: both VISA_FREE; the tie prefers the longer stay (LB 90 days vs FR 'visa free' without a number), any order
    for order in (["LB", "FR"], ["FR", "LB"]):
        t = resolve_entry(order, "TR", index=index, today=TODAY)
        assert (t.best_nationality, t.max_stay_days) == ("LB", 90)
    # a visa-required passport never beats a visa-free one
    assert resolve_entry(["LB", "FR"], "FR", index=index, today=TODAY).best_nationality == "FR"


def test_own_country_is_citizen(index):
    r = resolve_entry(["FR", "LB"], "FR", index=index, today=TODAY)
    assert r.entry_type is EntryType.NOT_REQUIRED_RESIDENT and r.best_nationality == "FR"


def test_all_unknown_is_unknown(index):
    r = resolve_entry(["LB"], "ZZ", index=index, today=TODAY)
    assert r.entry_type is EntryType.UNKNOWN and r.best_nationality is None and r.incomplete


def test_no_admission_is_least_favourable_but_known(index):
    r = resolve_entry(["XX"], "YY", index=index, today=TODAY)
    assert r.entry_type is EntryType.NO_ADMISSION
    assert resolve_entry(["XX", "LB"], "YY", index=index, today=TODAY).entry_type is EntryType.NO_ADMISSION


def test_curated_overrides_dataset_and_warns_on_conflict(index):
    cur = {("LB", "FR"): EntryValue(EntryType.VISA_REQUIRED, 90), ("LB", "TR"): EntryValue(EntryType.EVISA)}
    r = resolve_entry(["LB"], "TR", index=index, curated=cur, today=TODAY)
    assert (r.entry_type, r.origin) == (EntryType.EVISA, "CURATED")
    conflict = [w for w in r.warnings if w.code == "VISA_DATA_CONFLICT"]
    assert len(conflict) == 1 and "VISA_FREE" in conflict[0].message and "EVISA" in conflict[0].message
    agree = resolve_entry(["LB"], "FR", index=index, curated=cur, today=TODAY)  # same type: no conflict
    assert agree.origin == "CURATED" and not [w for w in agree.warnings if w.code == "VISA_DATA_CONFLICT"]


def test_curated_beats_dataset_on_tie():
    idx = None
    cur = {("LB", "TR"): EntryValue(EntryType.VISA_FREE, 30), ("FR", "TR"): EntryValue(EntryType.VISA_FREE, 30)}
    r = resolve_entry(["LB", "FR"], "TR", index=idx, curated=cur, today=TODAY)
    assert r.origin == "CURATED" and r.entry_type is EntryType.VISA_FREE


def _prior(country, refused=False):
    return SimpleNamespace(country=country, refused=refused)


@pytest.mark.parametrize(
    ("country", "status", "prior", "expected"),
    [
        ("LB", "CITIZEN", [], False),
        ("LB", "RESIDENCE_PERMIT", [], True),  # non-citizen resident
        ("AE", "CITIZEN", [], True),  # AE resident
        ("FR", "CITIZEN", [], True),  # Schengen member
        ("LB", "CITIZEN", [_prior("US")], True),  # prior US visa
        ("LB", "CITIZEN", [_prior("US", refused=True)], False),  # refused visa does not count
        ("LB", "CITIZEN", [_prior("JP")], False),
        ("LB", "CITIZEN", [_prior("DE")], True),  # Schengen prior visa
    ],
)
def test_residence_warning_rules(country, status, prior, expected):
    assert pi.residence_may_change_rule(country, status, prior) is expected


def test_residence_warning_in_resolution(index):
    r = resolve_entry(["LB"], "FR", index=index, residence_country="AE", residence_status="CITIZEN", today=TODAY)
    w = [x for x in r.warnings if x.code == "RESIDENCE_MAY_CHANGE_RULE"]
    assert w and w[0].severity == "MEDIUM"
    plain = resolve_entry(["LB"], "FR", index=index, residence_country="LB", residence_status="CITIZEN", today=TODAY)
    assert not [x for x in plain.warnings if x.code == "RESIDENCE_MAY_CHANGE_RULE"]


def test_entry_types_align_with_requirement_enum():
    from app.models.sections import Requirement

    for t in EntryType:
        if t is not EntryType.NO_ADMISSION:  # added to Requirement by contract 1.3
            assert Requirement(t.value)


def test_checker_link_has_no_query_is_commercial_and_traceable():
    link = passport_index_checker_link()
    assert link.url == PASSPORT_INDEX_CHECKER_URL == "https://www.passportindex.org/travel-visa-checker/"
    assert "?" not in link.url and "=" not in link.url
    assert link.label == PASSPORT_INDEX_CHECKER_LABEL == "Check on Passport Index visa checker (indicative, not official)"
    assert link.kind.value == "INFO" and link.trust is Trust.COMMERCIAL
    trace = RunTrace()
    trace.add_url(link.url, link.label)
    assert link.url in trace.seen_urls


@pytest.mark.parametrize("url", ["https://passportindex.org/", "https://www.passportindex.org/travel-visa-checker/"])
def test_passportindex_is_commercial_never_official(url):
    assert classify(url) is Trust.COMMERCIAL
    assert classify("https://passportindex.org.evil.io/") is Trust.UNKNOWN
    off = load_official_domains()
    assert "passportindex.org" in off.commercial and "passportindex.org" not in off.all_government | off.providers


@respx.mock
async def test_visa_fetch_policies_reject_passportindex_without_any_request(toolkit):
    allow = FetchPolicy("allowlist", frozenset({"france-visas.gouv.fr"}))
    for policy in (FetchPolicy("official"), allow):
        for url in ("https://www.passportindex.org/travel-visa-checker/", "https://passportindex.org/"):
            out = await fetch_tool(toolkit, policy).execute({"url": url})
            assert "domain not allowed" in out["error"], (policy.mode, url)
    assert respx.calls.call_count == 0  # no request to passportindex.org or raw.githubusercontent.com


def test_no_network_during_lookup_and_link_build(tmp_path, monkeypatch):
    calls = block_network(monkeypatch)
    idx = load_passport_index(make_dir(tmp_path))
    resolve_entry(["LB", "FR"], "JP", index=idx, today=TODAY)
    passport_index_checker_link()
    assert calls == []
