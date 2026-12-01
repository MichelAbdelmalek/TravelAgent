from datetime import date

from app.models.common import CabinClass
from app.tools import deeplinks as dl

D1, D2 = date(2027, 5, 12), date(2027, 5, 22)


def test_google_flights_round_trip_with_child():
    assert dl.google_flights_url("DXB", "CDG", D1, D2, 1, 1, 0, CabinClass.ECONOMY, "USD", "en") == (
        "https://www.google.com/travel/flights?q=Flights%20from%20DXB%20to%20CDG%20on%202027-05-12"
        "%20through%202027-05-22%201%20adults%201%20children&curr=USD&hl=en"
    )


def test_google_flights_one_way_business():
    url = dl.google_flights_url("DXB", "CDG", D1, None, 2, 0, 0, CabinClass.BUSINESS, "EUR", "fr")
    assert "on%202027-05-12%20one%20way%202%20adults%20business%20class" in url
    assert url.endswith("&curr=EUR&hl=fr")


def test_google_flights_open_jaw():
    url = dl.google_flights_open_jaw_url("DXB", "CDG", D1, "NCE", "DXB", D2, "USD", "en")
    assert "Flights%20from%20DXB%20to%20CDG%20on%202027-05-12%20and%20from%20NCE%20to%20DXB%20on%202027-05-22" in url


def test_skyscanner_round_trip_and_one_way():
    assert dl.skyscanner_url("DXB", "CDG", D1, D2, 1, [7], 0, CabinClass.ECONOMY) == (
        "https://www.skyscanner.com/transport/flights/dxb/cdg/270512/270522/"
        "?adultsv2=1&childrenv2=7&cabinclass=economy&rtn=1&preferdirects=false"
    )
    one = dl.skyscanner_url("DXB", "CDG", D1, None, 2, [], 0, CabinClass.PREMIUM_ECONOMY)
    assert one == (
        "https://www.skyscanner.com/transport/flights/dxb/cdg/270512/"
        "?adultsv2=2&cabinclass=premiumeconomy&rtn=0&preferdirects=false"
    )


def test_skyscanner_multiple_children_use_pipe_separator():
    assert "childrenv2=7%7C3" in dl.skyscanner_url("DXB", "CDG", D1, D2, 1, [7, 3], 0, CabinClass.ECONOMY)


def test_kayak_variants():
    assert dl.kayak_url("DXB", "CDG", D1, D2, 1, [7], 0, CabinClass.ECONOMY) == (
        "https://www.kayak.com/flights/DXB-CDG/2027-05-12/2027-05-22/1adults/children-7?sort=bestflight_a"
    )
    assert dl.kayak_url("DXB", "CDG", D1, D2, 2, [], 0, CabinClass.BUSINESS) == (
        "https://www.kayak.com/flights/DXB-CDG/2027-05-12/2027-05-22/business/2adults?sort=bestflight_a"
    )
    # infants are approximated as age 1
    assert "/children-1" in dl.kayak_url("DXB", "CDG", D1, None, 1, [], 1, CabinClass.ECONOMY)


def test_booking_with_children_and_star_filter():
    assert dl.booking_search_url("Paris, France", D1, date(2027, 5, 18), 2, [7], 1, 3, 4, "USD", "en-us") == (
        "https://www.booking.com/searchresults.html?ss=Paris%2C%20France&checkin=2027-05-12&checkout=2027-05-18"
        "&group_adults=2&group_children=1&age=7&no_rooms=1&selected_currency=USD&lang=en-us"
        "&nflt=class%3D3%3Bclass%3D4"
    )


def test_booking_without_stars_has_no_filter():
    assert "nflt" not in dl.booking_search_url("Nice, France", D1, D2, 2, [], 1, None, None, "EUR")


def test_google_maps_with_and_without_place_id():
    assert dl.google_maps_search_url("Louvre Museum Paris", "ChIJ123") == (
        "https://www.google.com/maps/search/?api=1&query=Louvre%20Museum%20Paris&query_place_id=ChIJ123"
    )
    assert "query_place_id" not in dl.google_maps_search_url("x")


def test_directions_mode_mapping():
    for mode, expected in [("WALK", "walking"), ("METRO", "transit"), ("TRAIN", "transit"), ("TAXI", "driving"), ("CAR", "driving")]:
        assert f"travelmode={expected}" in dl.google_maps_directions_url("A", "B", mode)


def test_vfs_candidate():
    assert dl.vfs_country_page_candidate("AE", "FR") == "https://visa.vfsglobal.com/are/en/fra/"
    assert dl.vfs_country_page_candidate("ZZ", "FR") is None


def test_non_ascii_and_spaces_are_encoded():
    url = dl.google_hotels_url("São Paulo")
    assert "hotels%20in%20S%C3%A3o%20Paulo" in url and " " not in url


def test_visa_search_queries():
    qs = dl.visa_search_queries("United Arab Emirates", "France")
    assert any(q.endswith("site:tlscontact.com") for q in qs) and any("embassy" in q for q in qs)


def test_all_flight_engines_build_https_search_links_for_the_same_trip():
    hosts = {}
    for site, fn in dl.FLIGHT_ENGINES:
        url = fn("BEY", "CDG", D1, D2, 2, [7], 0, CabinClass.ECONOMY)
        assert url.startswith("https://"), site
        assert "BEY" in url.upper() and "CDG" in url.upper(), site
        hosts[site] = url.split("/")[2]
    assert set(hosts) == {"Skyscanner", "Kayak", "Momondo", "Cheapflights", "Expedia", "Kiwi.com"}
    assert hosts["Momondo"] == "www.momondo.com" and hosts["Kiwi.com"] == "www.kiwi.com"


def test_expedia_one_way_has_no_second_leg():
    url = dl.expedia_url("BEY", "CDG", D1, None)
    assert "trip=oneway" in url and "leg2" not in url


def test_roame_award_link_is_a_plain_site_link_added_once():
    assert dl.roame_url() == "https://roame.travel/"
    assert "Roame" not in [s for s, _ in dl.FLIGHT_ENGINES]  # not per-direction; appended once
