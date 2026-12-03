import pytest

from app.services import place_match as pm

BOX = pm.BBox(52.28, 4.73, 52.43, 5.07)  # Amsterdam-ish


def cand(name, lat=52.37, lon=4.89, **tags):
    return pm.OsmCandidate(name, lat, lon, tags, "node", 42)


def test_sanitize_name():
    assert pm.sanitize_name("  Café  de l'Opéra <script> ") == "Café de l'Opéra script"
    assert pm.sanitize_name("x" * 200) == "x" * 80
    assert pm.sanitize_name("!!") is None and pm.sanitize_name(None) is None
    assert '"' not in pm.sanitize_name('Say "hi"; DROP')


@pytest.mark.parametrize(
    ("a", "b", "ok"),
    [
        ("Café de Jaren", "Cafe de Jaren", True),
        ("The Louvre Museum", "Louvre Museum", True),
        ("Restaurant Hawelka", "Hawelka", True),
        ("Joe's Pizza", "Joes Pizza", True),
        ("Anne Frank House", "Anne Frank Huis", True),
        ("Blue Door", "Red Window", False),
        ("Museum", "Museum of Art and Design", False),
    ],
)
def test_similarity_threshold(a, b, ok):
    assert (pm.name_similarity(a, b) >= pm.SIMILARITY_MIN) is ok


def test_similarity_identity_and_empty():
    assert pm.name_similarity("A B", "b a") == 1.0
    assert pm.name_similarity("", "x") == 0.0


def test_bbox_and_haversine():
    assert BOX.contains(52.37, 4.89) and not BOX.contains(48.85, 2.35)
    assert pm.haversine_km(52.37, 4.89, 52.37, 4.89) == 0
    assert 430 < pm.haversine_km(52.37, 4.89, 48.85, 2.35) < 440
    assert pm.parse_bbox(["52.28", "52.43", "4.73", "5.07"]) == BOX
    assert pm.parse_bbox(["a", "b", "c", "d"]) is None and pm.parse_bbox(["10", "50", "0", "40"]) is None


@pytest.mark.parametrize(
    ("kind", "tags", "ok"),
    [
        ("restaurant", {"amenity": "restaurant"}, True), ("restaurant", {"amenity": "cafe"}, True),
        ("restaurant", {"tourism": "hotel"}, False), ("hotel", {"tourism": "guest_house"}, True),
        ("hotel", {"amenity": "restaurant"}, False), ("attraction", {"tourism": "museum"}, True),
        ("attraction", {"historic": "castle"}, True), ("attraction", {"amenity": "place_of_worship"}, True),
        ("attraction", {"amenity": "bank"}, False), ("area", {"place": "suburb"}, True), ("area", {"amenity": "cafe"}, False),
        ("area", {"highway": "pedestrian"}, True), ("area", {"highway": "pedestrian", "area": "yes"}, True),
        ("area", {"highway": "residential"}, False),  # A12.4b
    ],
)
def test_type_consistency(kind, tags, ok):
    assert pm.type_consistent(kind, tags) is ok


def test_match_requires_name_type_and_location():
    good = cand("Cafe de Jaren", amenity="cafe")
    far = cand("Cafe de Jaren", lat=48.85, lon=2.35, amenity="cafe")
    wrong_type = cand("Cafe de Jaren", tourism="hotel")
    other = cand("Totally Different", amenity="cafe")
    assert pm.match("restaurant", "Café de Jaren", [other, wrong_type, far, good], BOX) is good
    assert pm.match("restaurant", "Café de Jaren", [far], BOX) is None
    assert pm.match("restaurant", "Café de Jaren", [wrong_type], BOX) is None
    assert pm.match("restaurant", "Café de Jaren", [other], BOX) is None


def test_match_without_bbox_uses_3km_radius():
    near = cand("Cafe X", lat=52.375, lon=4.895, amenity="cafe")
    far = cand("Cafe X", lat=52.5, lon=5.5, amenity="cafe")
    assert pm.match("restaurant", "Cafe X", [far, near], None, center=(52.37, 4.89)) is near
    assert pm.match("restaurant", "Cafe X", [far], None, center=(52.37, 4.89)) is None


def test_diet_tags_and_lines():
    tags = {"diet:halal": "yes", "diet:vegan": "only", "diet:kosher": "no", "diet:vegetarian": "limited"}
    assert pm.diet_evidence(tags) == {"vegan": "only", "halal": "yes"}
    assert pm.diet_evidence_lines(tags) == ["OSM: diet:vegan=only", "OSM: diet:halal=yes"]
    assert pm.diet_evidence_lines({}) == []


def test_website_and_hours():
    assert pm.website_of({"contact:website": "example.org/menu"}) == "https://example.org/menu"
    assert pm.website_of({}) is None
    assert pm.opening_hours_hint({"opening_hours": "Mo-Su  09:00-18:00"}) == "Mo-Su 09:00-18:00"
    assert len(pm.opening_hours_hint({"opening_hours": "x" * 500})) == 120


def test_overpass_query_escaping_and_cap():
    q = pm.build_overpass_query(["Cafe (Old).", 'Bad"name'], BOX)
    # A9.2f (changed from a single name key): a union over name, name:en and alt_name
    assert q.startswith("[out:json][timeout:20];(nwr[\"name\"~\"^(") and q.endswith("out tags center 50;")
    assert '(52.28000,4.73000,52.43000,5.07000)' in q and '\\\\(Old\\\\)' in q and "Bad name" in q
    many = pm.build_overpass_queries([f"Name {i}" for i in range(60)], BOX)
    assert len(many) >= 5 and all(pm.OVERPASS_MAX_NAMES >= 12 for _ in many)
    assert pm.build_overpass_query(["!!"], BOX) is None


def test_parse_overpass_and_nominatim():
    ov = {"elements": [{"type": "node", "id": 7, "lat": 1.0, "lon": 2.0, "tags": {"name": "A", "amenity": "cafe"}},
                       {"type": "way", "id": 8, "center": {"lat": 3.0, "lon": 4.0}, "tags": {"name": "B"}},
                       {"type": "node", "id": 9, "tags": {"name": "no position"}}, "junk"]}
    got = pm.candidates_from_overpass(ov)
    assert [c.name for c in got] == ["A", "B"] and got[1].url == "https://www.openstreetmap.org/way/8"
    assert pm.candidates_from_overpass(None) == []
    nm = [{"lat": "1", "lon": "2", "name": "Cafe", "category": "amenity", "type": "cafe", "osm_type": "node", "osm_id": 5,
           "extratags": {"website": "https://x.example"}}, {"lat": "bad", "lon": "2"}]
    n = pm.candidates_from_nominatim(nm)
    assert len(n) == 1 and n[0].tags["amenity"] == "cafe" and n[0].tags["website"] == "https://x.example"


# ---- A9.2: name variants, transliteration, types, district names, query union
def test_match_name_en_brandenburg_gate():
    c = cand("Brandenburger Tor", 52.5163, 13.3777, **{"name:en": "Brandenburg Gate", "barrier": "city_gate", "tourism": "attraction"})
    berlin = pm.BBox(52.33, 13.08, 52.68, 13.76)
    assert pm.match("attraction", "Brandenburg Gate", [c], berlin, (52.52, 13.405)) is c
    assert pm.match("any", "Brandenburg Gate", [c], berlin, (52.52, 13.405)) is c


def test_match_nymphenburg_palace_name_en():
    c = cand("Schloss Nymphenburg", 48.1583, 11.2503, **{"name:en": "Nymphenburg Palace", "tourism": "attraction"})
    munich = pm.BBox(48.06, 11.0, 48.25, 11.72)
    assert pm.match("attraction", "Nymphenburg Palace", [c], munich, (48.137, 11.575)) is c


def test_marienplatz_square_type_ok():
    c = cand("Marienplatz", 48.1374, 11.5755, place="square")
    assert pm.type_consistent("any", c.tags) and pm.type_consistent("area", c.tags) and pm.type_consistent("attraction", c.tags)
    got = pm.candidates_from_nominatim([{"lat": "48.1374", "lon": "11.5755", "name": "Marienplatz", "category": "place", "type": "square", "osm_type": "node", "osm_id": 3}])
    assert pm.match("any", "Marienplatz", got, pm.BBox(48.06, 11.36, 48.25, 11.72), (48.137, 11.575)) is not None


def test_translit_muenchen():
    assert pm.name_similarity("Cafe Muenchner Freiheit", "Café Münchner Freiheit") >= 0.85
    assert pm.translit("Straße Müller") == "strasse mueller"


def test_alt_name_split():
    c = cand("Museumsinsel", 52.52, 13.40, alt_name="Museumsinsel;Museum Island", tourism="attraction")
    assert "Museum Island" in pm.name_variants(c)
    assert pm.match("attraction", "Museum Island", [c], pm.BBox(52.33, 13.08, 52.68, 13.76), (52.52, 13.405)) is c


def test_berlin_food_market_still_not_found():
    c = cand("Markthalle Neun", 52.50, 13.43, amenity="marketplace")
    assert pm.match("any", "Berlin Food Market", [c], pm.BBox(52.33, 13.08, 52.68, 13.76), (52.52, 13.405)) is None


def test_name_variants_capped_and_deduplicated():
    c = cand("A Name", **{"name:en": "a name", "alt_name": ";".join(f"Alt {i}" for i in range(12))})
    v = pm.name_variants(c)
    assert len(v) == 8 and v.count("A Name") == 1


def test_overpass_query_union_keys():
    q = pm.build_overpass_query(["Museum Garten"], BOX)
    assert 'nwr["name"~' in q and 'nwr["name:en"~' in q and 'nwr["alt_name"~' in q
    assert "(u|ù|ú|û|ü" in q and "(ss|ß)" not in q
    import re

    for val in re.findall(r'~"\^\((.*?)\)\$"', q):
        assert "[" not in val  # alternation, never bracket classes


def test_overpass_diacritic_digraphs():
    assert "(ue|ü|Ü)" in pm.overpass_diacritic_regex("Muenchen")
    assert "(ss|ß)" in pm.overpass_diacritic_regex("Strasse")


def test_overpass_query_length_split():
    names = [("Schloss Nymphenburg Gartenanlage Muenchen " + str(i)).ljust(75, "x") for i in range(12)]
    qs = pm.build_overpass_queries(names, BOX)
    from urllib.parse import quote

    assert len(qs) > 1 and all(len(quote(q, safe="")) <= 6000 for q in qs)


def test_similarity_threshold_unchanged():
    assert pm.SIMILARITY_MIN == 0.85 and pm.CITY_RADIUS_KM == 3.0


def test_generic_area_names_are_folded():
    assert {"old town", "altstadt", "innenstadt", "downtown"} <= pm.GENERIC_AREA_NAMES



def test_marienplatz_area_matches():
    """A12.4b: Nominatim maps Marienplatz to highway=pedestrian; as a hotel area it is a consistent type."""
    munich = pm.BBox(48.06, 11.36, 48.25, 11.72)
    cands = pm.candidates_from_nominatim([{
        "lat": "48.1374", "lon": "11.5755", "name": "Marienplatz", "category": "highway", "type": "pedestrian",
        "osm_type": "way", "osm_id": 603,
    }])
    assert pm.match("area", "Marienplatz", cands, munich, (48.137, 11.575)) is not None
