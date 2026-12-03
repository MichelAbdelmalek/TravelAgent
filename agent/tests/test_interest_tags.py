"""A7.5: the closed interest vocabulary maps free text to tags locally."""

from __future__ import annotations

import shutil

from app.services import interest_tags as it


def test_styles_and_free_text_map_to_closed_tags():
    tags = it.map_interests(["tulips"], ["NATURE"])
    assert "flowers_gardens" in tags and "nature" in tags
    assert set(tags) <= set(it.vocabulary())


def test_matching_is_case_diacritic_folded_and_whole_word():
    assert "flowers_gardens" in it.map_interests(["TULPEN"], [])
    assert "museums" in it.map_interests(["Musée d'art"], [])
    assert it.map_interests(["tulipstone", "artificial"], []) == []  # no sub-word matches
    assert it.map_interests(["ZZINTERESTXQ"], []) == []  # unknown text maps to nothing


def test_at_most_eight_tags_and_vocabulary_order():
    tags = it.map_interests(["tulips beaches hiking museums history markets nightlife food nature"], [])
    assert len(tags) <= 8 and tags == [t for t in it.vocabulary() if t in tags]


def test_osm_selectors_are_restricted_to_safe_characters():
    for sels in (it.osm_selectors(it.vocabulary()),):
        assert sels
        for sel in sels:
            for k, v in sel:
                assert it._SEL_PART.match(k) and it._SEL_PART.match(v)


def test_tampered_data_fails_closed(tmp_path):
    for f in ("interest_tags.yaml", "CHECKSUMS"):
        shutil.copy(it._DATA_DIR / f, tmp_path / f)
    (tmp_path / "interest_tags.yaml").write_text((tmp_path / "interest_tags.yaml").read_text() + "\n# tampered\n")
    assert it.load_tags(tmp_path) == {} and it.map_interests(["tulips"], ["NATURE"], tmp_path) == []


def test_match_text_ranks_items_without_sending_anything():
    assert it.match_text("Keukenhof tulip gardens") >= {"flowers_gardens"}


# ---- A10.9c: exclude_phrases ("beer gardens" means food, not flowers_gardens)
def test_beer_gardens_not_flowers():
    tags = it.map_interests(["museums, history, beer gardens"], ["CULTURE"])
    assert "flowers_gardens" not in tags and {"museums", "history", "food"} <= set(tags)


def test_gardens_still_flowers():
    assert "flowers_gardens" in it.map_interests(["botanical gardens"], [])
    assert "flowers_gardens" in it.map_interests(["beer gardens and botanical gardens"], [])  # the real garden keeps its tag


def test_tulip_fields_flowers():
    tags = it.map_interests(["tulip fields, Keukenhof, flower markets"], [])
    assert "flowers_gardens" in tags and "markets" in tags


def test_exclude_phrases_validated_and_fail_closed(tmp_path):
    import hashlib

    text = (it._DATA_DIR / "interest_tags.yaml").read_text(encoding="utf-8").replace(
        "exclude_phrases: {beer garden: food,", "exclude_phrases: {beer garden: nonexistent_tag,"
    )
    (tmp_path / "interest_tags.yaml").write_text(text, encoding="utf-8")
    (tmp_path / "CHECKSUMS").write_text(f"{hashlib.sha256(text.encode()).hexdigest()}  interest_tags.yaml\n", encoding="utf-8")
    assert it.load_tags(tmp_path) == {}  # an unknown target tag fails the whole vocabulary closed
