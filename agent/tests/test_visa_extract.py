"""V7: deterministic extraction from realistic official pages (FR France-Visas-like, EN EUR-Lex-like)."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.tools.visa_extract import (
    MAX_HTML_CHARS,
    DocAliases,
    ProfileError,
    SourceProfile,
    block_hash,
    compile_anchor,
    extract_page,
    match_documents,
    page_changed,
    parse_delays,
    parse_fees,
    reconcile_number,
)

from .visa_helpers import (
    CHALLENGE_HTML,
    EUR_HTML,
    EUR_URL,
    FR_HTML,
    FR_ITEMS,
    FR_URL,
    JS_SHELL_HTML,
    source_entry,
)

NOW = datetime(2026, 12, 1, 14, 3, tzinfo=UTC)


def profile(url=FR_URL, **kw) -> SourceProfile:
    return SourceProfile.from_entry(source_entry("src.t", url, **kw))


def test_france_visas_doc_list_is_anchored_on_heading_and_ignores_script_and_nav():
    f = extract_page(FR_HTML, profile(), fetched_at=NOW)
    assert f.items == FR_ITEMS  # nav items and the injected <script> text never appear
    assert f.content_hash == block_hash(FR_ITEMS) and f.checked == date(2026, 12, 1) and f.fetched_at == NOW
    assert not any("Ignore previous" in i for i in f.items)


def test_eur_lex_like_list_stops_at_next_heading():
    f = extract_page(EUR_HTML, profile(EUR_URL), fetched_at=NOW)
    assert len(f.items) == 3 and f.items[0].startswith("documents indicating the purpose")
    assert "other" not in f.items


def test_table_container_and_fee_extraction():
    p = profile(EUR_URL, kind="FEES", anchor=r"(?i)article 14", container="table_after_heading")
    f = extract_page(EUR_HTML, p, fetched_at=NOW)
    assert "Visa fee | EUR 90" in f.items  # header-only row skipped
    assert [(x.amount, x.currency) for x in f.fees] == [(Decimal("90"), "EUR")]


def test_fee_and_delay_in_paragraphs_fr():
    fees = extract_page(FR_HTML, profile(kind="FEES", anchor=r"(?i)^frais"), fetched_at=NOW)
    assert [(x.amount, x.currency) for x in fees.fees] == [(Decimal("90"), "EUR")]
    delays = extract_page(FR_HTML, profile(kind="PROCESSING", anchor=r"(?i)d.lais"), fetched_at=NOW)
    assert [d.days for d in delays.delays] == [15]


def test_numbers_need_a_keyword_nearby():
    assert parse_fees(["Totally unrelated EUR 500 sentence about something " + "x" * 120 + " end"]) == []
    assert parse_delays(["La page mentionne 12 jours sans mot cle"]) == []
    assert [d.days for d in parse_delays(["Processing time: 15 calendar days"])] == [15]
    assert [f.currency for f in parse_fees(["Visa fee: €80"])] == ["EUR"]


def test_no_anchor_or_js_shell_gives_empty():
    assert extract_page(JS_SHELL_HTML, profile(), fetched_at=NOW).items == []
    assert extract_page(CHALLENGE_HTML, profile(), fetched_at=NOW).items == []
    assert extract_page(JS_SHELL_HTML, profile(), fetched_at=NOW).content_hash is None


def test_hash_compare_detects_change():
    ok = profile(content_hash=block_hash(FR_ITEMS))
    assert not page_changed(extract_page(FR_HTML, ok, fetched_at=NOW), ok)
    changed = FR_HTML.replace("Photographie d'identit&eacute; r&eacute;cente", "Deux photographies r&eacute;centes")
    assert page_changed(extract_page(changed, ok, fetched_at=NOW), ok)
    nobase = profile()
    assert not page_changed(extract_page(FR_HTML, nobase, fetched_at=NOW), nobase)  # no baseline: cannot claim a change


def test_alias_matching_accent_folded_and_unmatched_items():
    cat = [
        DocAliases("schengen.passport", ("passeport", "passport valid")),
        DocAliases("schengen.photo", ("photographie identite", "photograph")),
        DocAliases("schengen.insurance", ("assurance voyage", "travel insurance")),
    ]
    m = match_documents(FR_ITEMS, cat)
    assert set(m.matched) == {"schengen.passport", "schengen.photo", "schengen.insurance"}
    assert m.unmatched == ("Certificat de vaccination contre la fièvre jaune",)
    assert match_documents(["Photograph, recent"], cat).matched.keys() == {"schengen.photo"}


def test_alias_threshold_requires_most_tokens():
    cat = [DocAliases("d", ("assurance voyage medicale",))]
    assert match_documents(["Assurance voyage"], cat).matched == {}  # 2 of 3 tokens < 0.8
    assert "d" in match_documents(["Assurance voyage medicale obligatoire"], cat).matched


def test_reconcile_number():
    assert reconcile_number([Decimal(90)], Decimal(90)) == (Decimal(90), False)
    assert reconcile_number([Decimal(80)], Decimal(90)) == (Decimal(90), True)
    assert reconcile_number([Decimal(80)], None) == (Decimal(80), False)
    assert reconcile_number([Decimal(80), Decimal(90)], None) == (None, False)
    assert reconcile_number([], Decimal(90)) == (Decimal(90), False)


def test_caps_items_and_length():
    html = "<h2>Documents &agrave; fournir</h2><ul>" + "".join(f"<li>{i} {'word ' * 120}</li>" for i in range(100)) + "</ul>"
    f = extract_page(html, profile(), fetched_at=NOW)
    assert len(f.items) == 40 and all(len(i) <= 253 for i in f.items)


def test_html_cap_one_megabyte():
    pad = "<p>" + "x" * 2000 + "</p>"
    html = "<h2>Documents &agrave; fournir</h2><ul><li>first</li></ul>" + pad * (MAX_HTML_CHARS // 2000 + 10)
    html += "<h2>Documents &agrave; fournir</h2><ul><li>late</li></ul>"
    f = extract_page(html, profile(), fetched_at=NOW)
    assert f.items == ["first"]


def test_unclosed_list_items_and_deep_nesting_do_not_crash():
    html = "<h2>Documents &agrave; fournir</h2><ul><li>one<li>two<li>three</ul>" + "<div>" * 5000 + "text"
    f = extract_page(html, profile(), fetched_at=NOW)
    assert "three" in f.items


@pytest.mark.parametrize("anchor", ["(a+)+$", "(x*)*y", "x" * 300, "(unclosed", ""])
def test_dangerous_or_invalid_anchor_refused(anchor):
    with pytest.raises(ProfileError):
        compile_anchor(anchor)


def test_redos_inputs_run_fast():
    evil = "a" * 5000 + "!"
    html = f"<h2>{evil}</h2><ul><li>{evil}</li></ul><h2>Frais</h2><p>" + ("frais " * 3000) + " 1" * 3000 + "</p>"
    t = time.perf_counter()
    extract_page(html, profile(anchor=r"(?i)documents?\s+(a|à)\s+fournir"), fetched_at=NOW)
    extract_page(html, profile(kind="FEES", anchor=r"(?i)frais"), fetched_at=NOW)
    parse_fees(["frais " * 5000 + "9" * 5000])
    parse_delays(["delai " * 5000 + "1" * 5000])
    match_documents(["mot " * 20000], [DocAliases("d", ("mot autre",))])
    assert time.perf_counter() - t < 1.0
