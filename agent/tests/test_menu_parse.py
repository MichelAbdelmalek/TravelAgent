from decimal import Decimal as D

import pytest

from app.models.sections import PriceLevel
from app.services import cost_levels as cl
from app.tools import menu_parse as mp


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Pasta 12,50 €", [(D("12.50"), "EUR")]), ("Burger 9.90 EUR", [(D("9.90"), "EUR")]), ("Fish £14.50", [(D("14.50"), "GBP")]),
        ("Steak $28", [(D("28"), "USD")]), ("Rösti CHF 22.00", [(D("22.00"), "CHF")]), ("Kebab 85 TL", [(D("85"), "TRY")]),
        ("Soup 4€ and bread 2,50€", [(D("4"), "EUR"), (D("2.50"), "EUR")]), ("Table for 12 people", []), ("Open 2027", []),
        ("Wine 1.250 €", [(D("1250"), "EUR")]),
    ],
)
def test_price_tokens(text, want):
    got = mp.price_tokens(text)
    assert got == [w for w in want if w[0] <= 500] or (text.startswith("Wine") and got == [])


def test_out_of_range_prices_dropped():
    assert mp.price_tokens("Cheap 0,50 € Huge 9000 €") == []


def test_stats_need_three_prices_and_use_dominant_currency():
    toks = mp.price_tokens("A 10 € B 20 € C 30 € D 5 $")
    s = mp.price_stats(toks)
    assert s.currency == "EUR" and (s.low, s.median, s.high, s.count) == (D(10), D(20), D(30), 3)
    assert mp.price_stats(mp.price_tokens("A 10 € B 20 €")) is None and mp.price_stats([]) is None


def test_price_level_from_cost_table():
    tiers = tuple(cl.lookup("NL", t) for t in (cl.Tier.BUDGET, cl.Tier.MID, cl.Tier.HIGH))
    assert all(tiers)
    assert mp.price_level(D(5), None, tiers) is PriceLevel.BUDGET
    assert mp.price_level(D(12), None, tiers) is PriceLevel.MODERATE
    assert mp.price_level(D(18), None, tiers) is PriceLevel.EXPENSIVE
    assert mp.price_level(D(30), None, tiers) is PriceLevel.VERY_EXPENSIVE
    assert mp.price_level(D(12), None, None) is PriceLevel.UNKNOWN  # no table: nothing invented


def test_diet_lines_with_aliases_and_price_lines():
    text = "Welcome\nFalafel plate (vegan) 12,50 €\nSalade végétarienne 9 €\nPoulet halal 14 €\nSteak frites 18 €\nAbout us\nGlutenfreie Pasta 11 €"
    ml = mp.menu_lines(text)
    tags = dict(ml.diet_lines)
    assert tags["Falafel plate (vegan) 12,50 €"] == {"VEGAN"} and tags["Salade végétarienne 9 €"] == {"VEGETARIAN"}
    assert tags["Poulet halal 14 €"] == {"HALAL"} and tags["Glutenfreie Pasta 11 €"] == {"GLUTEN_FREE"}
    assert ml.price_lines == ["Steak frites 18 €"]
    assert "Welcome" not in ml.llm_text() and len(ml.llm_text()) <= 2000


def test_no_false_diet_words():
    assert mp.diet_tags_in("Veganesque burger") == frozenset()
    assert mp.diet_tags_in("Hamburger") == frozenset()


def test_llm_text_capped():
    ml = mp.menu_lines("\n".join(f"Dish number {i} halal vegan {'x' * 150}" for i in range(12)))
    assert len(ml.llm_text()) <= 2000


HTML = """<a href="/about">About</a><a href="https://other.example/menu">Menu</a><a href="/menu.pdf">Menu PDF</a>
<a href="/carte-du-jour">La carte</a><a href="http://shop.example/">Shop</a>"""


def test_menu_link_same_host_https_only_skips_pdf():
    assert mp.find_menu_link(HTML, "https://resto.example/") == "https://resto.example/carte-du-jour"
    assert mp.find_menu_link('<a href="/menu.pdf">Menu</a><a href="https://evil.example/menu">Menu</a>', "https://resto.example/") is None
    assert mp.find_menu_link('<a href="#menu">Menu</a><a href="mailto:a@b.c">Menu</a>', "https://resto.example/") is None
    assert mp.find_menu_link('<a href="/speisekarte">Speisen</a>', "https://resto.example/x") == "https://resto.example/speisekarte"
