from __future__ import annotations

import json
import time
from decimal import Decimal

import pytest

from app.models.common import Money, Source
from app.models.sections import ExtractionMethod, ObservedTripKind, PriceObservation
from app.tools import flight_extract as fx


def src(url: str = "https://www.example-air.com/fares") -> Source:
    return Source(url=url, title="t", domain=url.split("/")[2])


def ld(*docs: object) -> str:
    return "<html>" + "".join(
        f'<script type="application/ld+json">{json.dumps(d)}</script>' for d in docs
    ) + "</html>"


def obs(amount: str, cur: str = "USD", kind: ObservedTripKind = ObservedTripKind.ROUND_TRIP,
        converted: str | None = None) -> PriceObservation:
    return PriceObservation(
        amount=Money(amount=Decimal(amount), currency=cur),
        amount_converted=Money(amount=Decimal(converted), currency="USD") if converted else None,
        trip_kind=kind,
        source=src(),
    )


# ----------------------------------------------------------------------------- JSON-LD


def test_jsonld_offer():
    r = fx.extract_json_ld(ld({"@type": "Offer", "price": "612.50", "priceCurrency": "eur"}), src())
    assert len(r) == 1
    assert r[0].amount.amount == Decimal("612.50") and r[0].amount.currency == "EUR"
    assert r[0].extraction == ExtractionMethod.JSON_LD


def test_jsonld_aggregate_offer_low_price():
    doc = {"@type": "AggregateOffer", "lowPrice": 480, "highPrice": 900, "priceCurrency": "USD"}
    r = fx.extract_json_ld(ld(doc), src())
    assert [o.amount.amount for o in r] == [Decimal(480)]


def test_jsonld_flight_with_nested_offers_and_context():
    doc = {
        "@type": "Flight",
        "name": "Round trip BEY to CDG",
        "departureAirport": {"@type": "Airport", "iataCode": "BEY"},
        "arrivalAirport": {"@type": "Airport", "iataCode": "CDG"},
        "offers": {"@type": "Offer", "price": 350, "priceCurrency": "USD"},
    }
    r = fx.extract_json_ld(ld(doc), src())
    assert len(r) == 1
    assert "BEY" in r[0].context and r[0].trip_kind == ObservedTripKind.ROUND_TRIP


def test_jsonld_graph_and_product_with_price_specification():
    doc = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebPage", "name": "x"},
            {
                "@type": ["Product", "Thing"],
                "name": "Fare",
                "offers": [
                    {"@type": "Offer", "priceSpecification": {"price": "199", "priceCurrency": "GBP"}},
                    {"@type": "Offer", "price": "250", "priceCurrency": "GBP"},
                ],
            },
        ],
    }
    r = fx.extract_json_ld(ld(doc), src())
    assert sorted(o.amount.amount for o in r) == [Decimal(199), Decimal(250)]
    assert {o.amount.currency for o in r} == {"GBP"}


def test_jsonld_inherits_currency_from_aggregate():
    doc = {"@type": "AggregateOffer", "priceCurrency": "AED", "offers": [{"@type": "Offer", "price": 1500}]}
    r = fx.extract_json_ld(ld(doc), src())
    assert [(o.amount.amount, o.amount.currency) for o in r] == [(Decimal(1500), "AED")]


@pytest.mark.parametrize("bad", ["{not json", '{"@type":"Offer","price":', "", "[[[[", "null", '"str"'])
def test_jsonld_malformed_is_ignored(bad):
    html = f'<script type="application/ld+json">{bad}</script>'
    assert fx.extract_json_ld(html, src()) == []


def test_jsonld_rejects_bad_values():
    for price, cur in [(True, "USD"), (-5, "USD"), ("abc", "USD"), (10**9, "USD"), (100, "DOLLARS"), (100, "")]:
        doc = {"@type": "Offer", "price": price, "priceCurrency": cur}
        assert fx.extract_json_ld(ld(doc), src()) == []


def test_jsonld_oversize_block_skipped_and_others_kept():
    big = {"@type": "Offer", "price": 10, "priceCurrency": "USD", "pad": "x" * (fx.MAX_JSONLD_BLOCK_CHARS + 10)}
    ok = {"@type": "Offer", "price": 20, "priceCurrency": "USD"}
    r = fx.extract_json_ld(ld(big, ok), src())
    assert [o.amount.amount for o in r] == [Decimal(20)]


def test_jsonld_block_count_cap():
    docs = [{"@type": "Offer", "price": 100 + i, "priceCurrency": "USD"} for i in range(40)]
    r = fx.extract_json_ld(ld(*docs), src())
    assert len(r) == fx.MAX_JSONLD_BLOCKS


def test_jsonld_depth_bomb_rejected_without_crash():
    deep: object = {"@type": "Offer", "price": 5, "priceCurrency": "USD"}
    for _ in range(fx.MAX_JSON_DEPTH + 5):
        deep = {"x": deep}
    assert fx.extract_json_ld(ld(deep), src()) == []
    # Within the limit still works.
    shallow: object = {"@type": "Offer", "price": 5, "priceCurrency": "USD"}
    for _ in range(5):
        shallow = {"x": shallow}
    assert len(fx.extract_json_ld(ld(shallow), src())) == 1


def test_jsonld_huge_nesting_recursion_error_caught():
    body = "[" * 50_000 + "]" * 50_000
    html = f'<script type="application/ld+json">{body}</script>'
    assert fx.extract_json_ld(html, src()) == []  # > 100 KB cap or recursion error, never raises
    body = "[" * 40_000 + "]" * 40_000  # under the 100 KB cap, triggers RecursionError in json
    html = f'<script type="application/ld+json">{body}</script>'
    assert fx.extract_json_ld(html, src()) == []


def test_jsonld_unclosed_script_flood_is_fast():
    html = '<script type="application/ld+json">' * 50_000
    t0 = time.perf_counter()
    assert fx.extract_json_ld(html, src()) == []
    assert time.perf_counter() - t0 < 0.5


def test_jsonld_non_ld_script_ignored():
    html = '<script type="text/javascript">{"@type":"Offer","price":9,"priceCurrency":"USD"}</script>'
    assert fx.extract_json_ld(html, src()) == []


# ----------------------------------------------------------------------------- microdata


def test_microdata_meta_content():
    html = (
        '<div itemscope itemtype="https://schema.org/Offer">'
        '<meta itemprop="priceCurrency" content="USD"><meta itemprop="price" content="1,234.50">'
        "</div>"
    )
    r = fx.extract_microdata(html, src())
    assert len(r) == 1
    assert r[0].amount.amount == Decimal("1234.50")
    assert r[0].extraction == ExtractionMethod.MICRODATA


def test_microdata_text_value_and_low_price():
    html = (
        'Round trip fare <span itemprop="lowPrice">€ 299</span>'
        '<span itemprop="priceCurrency">EUR</span>'
    )
    # text value "€ 299" is not a plain number -> parse_amount fails, falls through to nothing
    assert fx.extract_microdata(html, src()) == []
    html2 = 'Round trip <span itemprop="lowPrice">299</span><span itemprop="priceCurrency">EUR</span>'
    r = fx.extract_microdata(html2, src())
    assert [(o.amount.amount, o.amount.currency) for o in r] == [(Decimal(299), "EUR")]
    assert r[0].trip_kind == ObservedTripKind.ROUND_TRIP


def test_microdata_requires_currency_and_ignores_garbage():
    assert fx.extract_microdata('<meta itemprop="price" content="100">', src()) == []
    assert fx.extract_microdata('<meta itemprop="price" content="abc"><meta itemprop="priceCurrency" content="USD">', src()) == []


# ----------------------------------------------------------------------------- snippet / page regex


def vals(r: list[PriceObservation]) -> list[tuple[Decimal, str]]:
    return [(o.amount.amount, o.amount.currency) for o in r]


def test_snippet_symbols_and_iso_codes():
    s = src("https://www.kayak.com/x")
    assert vals(fx.extract_snippet_regex("Flights from €450 round trip", s)) == [(Decimal(450), "EUR")]
    assert vals(fx.extract_snippet_regex("fares from £389", s)) == [(Decimal(389), "GBP")]
    assert vals(fx.extract_snippet_regex("only AED 2,150 return", s)) == [(Decimal(2150), "AED")]
    assert vals(fx.extract_snippet_regex("from 620 USD one way", s)) == [(Decimal(620), "USD")]
    assert vals(fx.extract_snippet_regex("fare ₹45,000", s)) == [(Decimal(45000), "INR")]
    assert vals(fx.extract_snippet_regex("350 EUR", s)) == [(Decimal(350), "EUR")]
    assert vals(fx.extract_snippet_regex("from 450€", s)) == [(Decimal(450), "EUR")]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,234.56", "1234.56"),
        ("1.234,56", "1234.56"),
        ("1 234", "1234"),
        ("1 234,50", "1234.50"),
        ("1.234", "1234"),
        ("1,234", "1234"),
        ("12,5", "12.50"),
        ("12.50", "12.50"),
        ("850", "850"),
        ("234,567", "234567"),
        ("234.567,89", "234567.89"),
    ],
)
def test_parse_amount_separators(raw, expected):
    assert fx.parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "abc", "0", "1,23,456", "9999999999", "-5", "1.", ".5"])
def test_parse_amount_rejects(raw):
    assert fx.parse_amount(raw) is None


def test_snippet_thousand_separator_styles_in_text():
    s = src("https://x.example.fr/")
    assert vals(fx.extract_snippet_regex("Vol à partir de €1.234,56", s)) == [(Decimal("1234.56"), "EUR")]
    assert vals(fx.extract_snippet_regex("from $1,234.56", s)) == [(Decimal("1234.56"), "USD")]


def test_snippet_rejects_miles_points_monthly_pct_tax_only():
    s = src()
    for t in (
        "Earn from USD 500 miles", "Pay USD 90 points", "Flexible plan $49/month", "$29 per month",
        "Save $20 %", "USD 300 km away", "taxes only $85 from NYC", "$120 pts",
    ):
        assert fx.extract_snippet_regex(t, s) == [], t


def test_trip_kind_round_vs_one_way():
    s = src()
    assert fx.extract_snippet_regex("Round trip from $420", s)[0].trip_kind == ObservedTripKind.ROUND_TRIP
    assert fx.extract_snippet_regex("from $420 return", s)[0].trip_kind == ObservedTripKind.ROUND_TRIP
    assert fx.extract_snippet_regex("One-way from $199", s)[0].trip_kind == ObservedTripKind.ONE_WAY
    assert fx.extract_snippet_regex("from $199 one way", s)[0].trip_kind == ObservedTripKind.ONE_WAY
    assert fx.extract_snippet_regex("from $199", s)[0].trip_kind == ObservedTripKind.UNKNOWN


def test_range_yields_two_observations():
    r = fx.extract_snippet_regex("Fares $450 - $620 round trip", src())
    assert vals(r) == [(Decimal(450), "USD"), (Decimal(620), "USD")]
    r = fx.extract_page_regex("EUR 300 to 410", src())
    assert vals(r) == [(Decimal(300), "EUR"), (Decimal(410), "EUR")]


def test_dollar_resolution_by_tld_locale_and_default():
    missing: set[str] = set()
    r = fx.extract_snippet_regex("from $500", src("https://www.qantas.com.au/x"), missing=missing)
    assert r[0].amount.currency == "AUD" and not missing
    r = fx.extract_snippet_regex("from $500", src("https://www.aircanada.ca/x"), missing=missing)
    assert r[0].amount.currency == "CAD" and not missing
    r = fx.extract_snippet_regex("from $500", src("https://www.kayak.com/x"), locale="en-NZ", missing=missing)
    assert r[0].amount.currency == "NZD" and not missing
    r = fx.extract_snippet_regex("from $500", src("https://www.kayak.com/x"), missing=missing)
    assert r[0].amount.currency == "USD" and missing == {"$_assumed_usd"}
    assert fx.extract_snippet_regex("from US$500", src("https://x.com.au/"))[0].amount.currency == "USD"
    assert fx.extract_snippet_regex("from A$500", src("https://x.com/"))[0].amount.currency == "AUD"
    assert fx.extract_snippet_regex("from ¥50000", src("https://x.jp/"))[0].amount.currency == "JPY"
    assert fx.extract_snippet_regex("from ¥5000", src("https://x.cn/"))[0].amount.currency == "CNY"


def test_snippet_length_cap_and_page_cap():
    s = src()
    assert fx.extract_snippet_regex("x" * 400 + " $500", s) == []
    assert fx.extract_page_regex("x" * (fx.MAX_PAGE_TEXT_CHARS + 10) + " $500", s) == []
    assert len(fx.extract_page_regex("x" * 1000 + " $500", s)) == 1


def test_extract_from_snippet_reports_missing():
    res = fx.extract_from_snippet("from $500", src("https://www.kayak.com/"))
    assert res.missing == ["$_assumed_usd"] and len(res.observations) == 1


def test_dedupe_same_figure():
    r = fx.extract_snippet_regex("$500 round trip, again $500 round trip", src())
    assert len(r) == 1


# ----------------------------------------------------------------------------- combined html


def test_extract_from_html_prefers_structured_then_falls_back_to_text():
    html = ld({"@type": "Offer", "price": 700, "priceCurrency": "USD"}) + "<p>Deal $50</p>"
    res = fx.extract_from_html(html, src())
    assert [o.extraction for o in res.observations] == [ExtractionMethod.JSON_LD]
    res = fx.extract_from_html("<html><body><p>Fares from <b>$512</b> round trip</p>"
                               "<script>var p='$9';</script></body></html>", src("https://a.com/"))
    assert [(o.amount.amount, o.extraction) for o in res.observations] == [(Decimal(512), ExtractionMethod.PAGE_REGEX)]
    assert res.missing == ["$_assumed_usd"]


# ----------------------------------------------------------------------------- sanitisation


def test_context_stripped_of_html_and_xss():
    evil = "<script>alert(1)</script><img src=x onerror=alert(2)> <b>Round trip</b> $500 &lt;svg onload=alert(3)&gt;"
    r = fx.extract_snippet_regex(evil[:300], src())
    assert r
    for o in r:
        assert "<" not in o.context and ">" not in o.context
        assert "alert(1)" not in o.context and "onerror" not in o.context
        assert len(o.context) <= 160
    assert fx.sanitize_context("<script>alert(1)</script>ok &lt;b&gt;x") == "ok x"
    assert "\x00" not in fx.sanitize_context("a\x00b\x07c")


def test_context_truncated_to_160():
    assert len(fx.sanitize_context("a " * 500)) <= 160
    page = ("word " * 100) + "$500" + (" word" * 100)
    assert len(fx.extract_page_regex(page, src())[0].context) <= 160


def test_jsonld_context_sanitised():
    doc = {"@type": "Product", "name": "<img src=x onerror=alert(1)>Fare",
           "offers": {"@type": "Offer", "price": 5, "priceCurrency": "USD"}}
    r = fx.extract_json_ld(ld(doc), src())
    assert r and "<" not in r[0].context and "alert(1)" not in r[0].context


# ----------------------------------------------------------------------------- ReDoS


ADVERSARIAL = [
    "1," * 500_000,
    "$" * 1_000_000,
    "1 " * 500_000,
    ("$1" + "," * 30 + "0") * 30_000,
    "9" * 1_000_000,
    "USD " * 250_000,
    "<" * 1_000_000,
    "<script type=ld+json>" * 50_000,
    "round trip " * 90_000,
    "1.234" * 200_000,
]


@pytest.mark.parametrize("payload", ADVERSARIAL, ids=range(len(ADVERSARIAL)))
def test_redos_public_entrypoints_fast_on_1mb(payload):
    s = src()
    t0 = time.perf_counter()
    fx.extract_snippet_regex(payload, s)
    fx.extract_page_regex(payload, s)
    fx.extract_microdata(payload, s)
    fx.extract_json_ld(payload, s)
    fx.extract_from_html(payload, s)
    elapsed = time.perf_counter() - t0
    # The 100 ms budget applies per extraction call; all five together get a loose 1 s bound.
    assert elapsed < 1.0


@pytest.mark.parametrize("payload", ADVERSARIAL[:6], ids=range(6))
def test_redos_regex_page_under_100ms(payload):
    t0 = time.perf_counter()
    fx.extract_page_regex(payload, src())
    assert time.perf_counter() - t0 < 0.1


def test_redos_snippet_1mb_under_100ms():
    t0 = time.perf_counter()
    fx.extract_snippet_regex("1," * 500_000, src())
    assert time.perf_counter() - t0 < 0.1


# ----------------------------------------------------------------------------- outliers


def test_outlier_range_filter_by_distance():
    # BEY-CDG ~ 3,300 km -> round trip allowed 0.02..1.2 USD/km*6600 = 132..7920 USD
    o = [obs("5"), obs("500"), obs("9000"), obs("2000")]
    r = fx.flag_outliers(o, distance_km=3300)
    assert [x.outlier for x in r] == [True, False, True, False]
    assert all(not x.outlier for x in o)  # inputs not mutated


def test_outlier_cabin_multiplier_and_one_way_doubling():
    o = [obs("500")]
    assert fx.flag_outliers(o, distance_km=3300, cabin="BUSINESS")[0].outlier is True  # min 528
    assert fx.flag_outliers(o, distance_km=3300, cabin="ECONOMY")[0].outlier is False
    ow = [obs("80", kind=ObservedTripKind.ONE_WAY)]  # x2 = 160 >= 132
    assert fx.flag_outliers(ow, distance_km=3300)[0].outlier is False
    assert fx.flag_outliers([obs("80")], distance_km=3300)[0].outlier is True


def test_outlier_uses_converted_amount():
    o = [obs("100000", cur="JPY", converted="650")]
    assert fx.flag_outliers(o, distance_km=3300)[0].outlier is False


def test_outlier_non_usd_without_rate_skipped_then_rate_used():
    o = [obs("2", cur="EUR")]
    assert fx.flag_outliers(o, distance_km=3300)[0].outlier is False
    assert fx.flag_outliers(o, distance_km=3300, usd_per_unit=1.1)[0].outlier is True


def test_outlier_median_rule():
    o = [obs("400"), obs("420"), obs("450"), obs("1500")]
    assert [x.outlier for x in fx.flag_outliers(o)] == [False, False, False, True]
    # fewer than 3 observations: no median rule
    assert [x.outlier for x in fx.flag_outliers([obs("100"), obs("5000")])] == [False, False]


def test_outlier_median_is_per_currency():
    o = [obs("100", "EUR"), obs("110", "EUR"), obs("100", "EUR"), obs("5000", "JPY")]
    assert not any(x.outlier for x in fx.flag_outliers(o))


def test_outlier_existing_flag_is_kept_and_empty_ok():
    o = obs("400").model_copy(update={"outlier": True})
    assert fx.flag_outliers([o])[0].outlier is True
    assert fx.flag_outliers([]) == []
