import hashlib
from pathlib import Path

import yaml

from app.services import flight_data as fd

DATA = Path(fd.__file__).resolve().parent.parent / "data"


def _raw():
    return yaml.safe_load((DATA / "country_hubs.yaml").read_text(encoding="utf-8"))


def test_france_hubs_ranked():
    assert [a.iata for a in fd.country_hubs("FR")][:2] == ["CDG", "NCE"]


def test_unknown_or_empty_country_is_empty():
    assert fd.country_hubs("ZZ") == []
    assert fd.country_hubs(None) == []
    assert fd.country_hubs("fr")[0].iata == "CDG"


def test_every_code_exists_with_matching_country():
    airports = fd.load_airports()
    for country, entry in _raw().items():
        for code in entry["airports"]:
            assert code in airports, (country, code)
            assert airports[code].country == country, (country, code)


def test_limits_draft_and_no_duplicates():
    seen = set()
    for country, entry in _raw().items():
        assert entry["checked_by"] == "draft", country
        assert 1 <= len(entry["airports"]) <= 6, country
        assert len(set(entry["airports"])) == len(entry["airports"]), country
        for code in entry["airports"]:
            assert code not in seen, code
            seen.add(code)
        assert len(fd.country_hubs(country)) == len(entry["airports"])


def test_required_countries_covered():
    want = ("AT BE BG HR CY CZ DK EE FI FR DE GR HU IS IE IT LV LT LU MT NL NO PL PT RO SI ES SE CH "
            "GB US TR EG LB AE").split()
    raw = _raw()
    for c in want:
        assert c in raw, c


def test_country_hubs_pinned_in_checksums():
    pinned = {ln.split()[1]: ln.split()[0] for ln in (DATA / "CHECKSUMS").read_text().splitlines()
              if ln and not ln.startswith("#")}
    assert pinned["country_hubs.yaml"] == hashlib.sha256((DATA / "country_hubs.yaml").read_bytes()).hexdigest()
