"""A8.10: country facts loader (checksum fail closed), adapter logic (fixture rows), demonyms, aliases."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from app.services import country_facts as cf

REAL = Path(cf.__file__).resolve().parent.parent / "data"


def _dir(tmp_path: Path, text: str) -> Path:
    shutil.copy(REAL / "CHECKSUMS", tmp_path / "CHECKSUMS")
    (tmp_path / "country_facts.yaml").write_text(text)
    lines = [ln for ln in (tmp_path / "CHECKSUMS").read_text().splitlines() if "country_facts.yaml" not in ln]
    lines.append(hashlib.sha256(text.encode()).hexdigest() + "  country_facts.yaml")
    (tmp_path / "CHECKSUMS").write_text("\n".join(lines) + "\n")
    return tmp_path


FIXTURE = """
version: 1
countries:
  LB: {demonym: Lebanese, languages: [ar], plug_types: [C, D, G]}
  DE: {demonym: German, languages: [de], plug_types: [C, F], city_aliases: {"München": Munich}}
  EG: {plug_types: [C, F]}
  NL: {plug_types: [C, F]}
  XX: {demonym: Nowhere}
"""


def test_adapter_eg_nl_none_needed(tmp_path):
    d = _dir(tmp_path, FIXTURE)
    assert cf.adapter_needed("EG", "NL", d) is False


def test_adapter_lb_de_needed(tmp_path):
    d = _dir(tmp_path, FIXTURE)
    assert cf.adapter_needed("LB", "DE", d) is True  # {C, F} is not inside {C, D, G}


def test_adapter_unknown_generic_line(tmp_path):
    d = _dir(tmp_path, FIXTURE)
    assert cf.adapter_needed("LB", "XX", d) is None and cf.adapter_needed("LB", "ZZ", d) is None
    assert cf.adapter_needed(None, "DE", d) is None


def test_shipped_table_has_no_invented_plug_rows():
    assert all(not (f.plug_types) for f in cf._load(None).values())  # IEC was blocked; nothing is guessed
    assert cf.adapter_needed("LB", "DE") is None


def test_demonym_alias_and_language(tmp_path):
    d = _dir(tmp_path, FIXTURE)
    assert cf.demonym("LB", d) == "Lebanese" and cf.demonym("ZZ", d) is None
    assert cf.city_alias("DE", "München", d) == "Munich" and cf.city_alias("DE", "Munchen", d) == "Munich"
    assert cf.phrase_language("DE", d) == "de" and cf.phrase_language("EG", d) is None
    assert cf.demonym("LB") == "Lebanese" and cf.city_alias("DE", "Köln") == "Cologne"


def test_country_facts_checksum_fail_closed(tmp_path):
    d = _dir(tmp_path, FIXTURE)
    (d / "country_facts.yaml").write_text(FIXTURE + "\n  YY: {demonym: Tampered}\n")
    cf._load.cache_clear()
    assert cf.demonym("LB", d) is None and cf.adapter_needed("LB", "DE", d) is None
    with pytest.raises(cf.CountryFactsError):
        cf._load(str(d))


def test_malformed_values_are_rejected(tmp_path):
    bad = _dir(tmp_path, "version: 1\ncountries:\n  AA: {plug_types: [Z9]}\n")
    cf._load.cache_clear()
    assert cf.get("AA", bad) is None


def test_country_facts_pinned_in_checksums():
    pinned = {ln.split()[1]: ln.split()[0] for ln in (REAL / "CHECKSUMS").read_text().splitlines() if ln and not ln.startswith("#")}
    assert pinned["country_facts.yaml"] == hashlib.sha256((REAL / "country_facts.yaml").read_bytes()).hexdigest()


# ---- A9.9: transit pass and optional human rows
_DE = """
version: 1
countries:
  DE:
    demonym: German
    transit_pass:
      name: Deutschlandticket
      price: {amount: "66.80", currency: EUR}
      valid_from: "2027-01-01"
      previous_price: {amount: "63.00", currency: EUR}
      period: CALENDAR_MONTH
      coverage: "Local and regional public transport in Germany; not valid on IC, EC or ICE trains."
      source: https://www.bahn.de/angebot/regio/deutschland-ticket
      last_checked: "2026-12-02"
"""


def test_transit_pass_de_row():
    import datetime as dt

    row = cf.transit_pass("DE", dt.date(2027, 6, 14))
    assert row and row.name == "Deutschlandticket" and row.source.startswith("https://www.bahn.de/")
    assert str(cf.pass_price_on(row, dt.date(2027, 6, 14)).amount) == "66.80"
    assert str(cf.pass_price_on(row, dt.date(2026, 12, 20)).amount) == "63.00"
    assert cf.transit_pass("FR", dt.date(2027, 6, 14)) is None


def test_transit_pass_row_needs_source(tmp_path):
    bad = _DE.replace("      source: https://www.bahn.de/angebot/regio/deutschland-ticket\n", "")
    assert cf.get("DE", _dir(tmp_path, bad)) is None  # malformed -> fail closed
    sub = tmp_path / "x"
    sub.mkdir()
    assert cf.get("DE", _dir(sub, _DE.replace("www.bahn.de", "example.com"))) is None


def test_transit_pass_price_validated(tmp_path):
    assert cf.get("DE", _dir(tmp_path, _DE.replace('"66.80"', '"66.8"'))) is None


def test_emergency_rows_optional_and_validated(tmp_path):
    good = _DE + """    emergency_numbers:
      - {service: Police, number: "110", source: "https://european-union.europa.eu/x", last_checked: "2026-12-02"}
"""
    d = _dir(tmp_path, good)
    f = cf.get("DE", d)
    assert f and f.emergency_numbers[0].number == "110"
    assert cf.get("DE") is not None and cf.get("DE").emergency_numbers == ()  # none shipped
    no_src = _DE + """    emergency_numbers:
      - {service: Police, number: "110", last_checked: "2026-12-02"}
"""
    sub = tmp_path / "b"
    sub.mkdir()
    assert cf.get("DE", _dir(sub, no_src)) is None
    sub2 = tmp_path / "c"
    sub2.mkdir()
    unofficial = good.replace("european-union.europa.eu", "example.com")
    assert cf.get("DE", _dir(sub2, unofficial)) is None
    sub3 = tmp_path / "d"
    sub3.mkdir()
    long_note = _DE + '    border_note: {text: "' + "x" * 201 + '", source: "https://european-union.europa.eu/x", last_checked: "2026-12-02"}\n'
    assert cf.get("DE", _dir(sub3, long_note)) is None
