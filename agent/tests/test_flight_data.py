import hashlib
import shutil

import httpx
import pytest

from app.models.common import Trust
from app.services import flight_data as fd
from app.services.link_policy import classify, load_official_domains
from app.services.usage import UsageTracker
from app.tools.web import FetchPolicy, WebToolkit


def test_checksums_verify_and_data_loads():
    fd.verify_checksums()
    airports = fd.load_airports()
    assert len(airports) >= 200
    for code in ("BEY", "DXB", "CDG", "ORY", "LHR", "FRA", "IST", "DOH", "AUH", "CAI", "AMM", "LCA", "NCE", "MRS", "LYS"):
        assert code in airports, code
    assert all(len(a.iata) == 3 and a.iata.isupper() for a in airports.values())
    assert all(-90 <= a.lat <= 90 and -180 <= a.lon <= 180 for a in airports.values())
    assert all(len(a.country) == 2 for a in airports.values())


def test_airports_have_valid_timezones():
    zoneinfo = pytest.importorskip("zoneinfo")
    for a in fd.load_airports().values():
        try:
            zoneinfo.ZoneInfo(a.tz)
        except zoneinfo.ZoneInfoNotFoundError:
            pytest.skip("no system tz database")


def test_checksum_mismatch_fails_closed(tmp_path):
    for name in ("airports.csv", "airlines.yaml", "CHECKSUMS"):
        shutil.copy(fd._DATA_DIR / name, tmp_path / name)
    fd.verify_checksums(tmp_path)
    (tmp_path / "airports.csv").write_text("iata,name,city,country,lat,lon,tz\nXXX,x,x,XX,0,0,UTC\n")
    with pytest.raises(fd.FlightDataError):
        fd.verify_checksums(tmp_path)
    (tmp_path / "CHECKSUMS").unlink()
    with pytest.raises(fd.FlightDataError):
        fd.verify_checksums(tmp_path)


def test_checksums_file_matches_sha256():
    lines = [ln.split() for ln in (fd._DATA_DIR / "CHECKSUMS").read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    pinned = {name: digest for digest, name in lines}
    for name in ("airports.csv", "airlines.yaml"):
        assert hashlib.sha256((fd._DATA_DIR / name).read_bytes()).hexdigest() == pinned[name]


def test_airlines_curated():
    airlines = fd.load_airlines()
    assert 50 <= len(airlines) <= 90
    assert airlines["AF"].domains == ("airfrance.com",)
    assert "mea.com.lb" in airlines["ME"].domains
    assert fd.get_airline("ek").name == "Emirates"
    assert fd.get_airline("ZZ") is None
    assert all(len(c) == 2 for c in airlines)


def test_airline_domains_commercial_and_in_sync():
    official = load_official_domains()
    listed = {d for a in fd.load_airlines().values() for d in a.domains}
    assert listed <= set(official.commercial)
    for d in sorted(listed):
        assert classify(f"https://www.{d}/", official) == Trust.COMMERCIAL, d
    assert classify("https://www.emirates.com.evil.io/", official) == Trust.UNKNOWN


async def test_visa_fetch_policy_rejects_airline_domains(settings):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as http:
        tk = WebToolkit(settings, http, UsageTracker(10**9), load_official_domains())
        tools = tk.tools(max_searches=1, max_fetches=3, fetch_policy=FetchPolicy("official"))
        tool = next(t for t in tools if t.name == "web_fetch")
        for url in ("https://www.emirates.com/", "https://www.airfrance.com/en", "https://www.mea.com.lb/"):
            out = await tool.execute({"url": url})
            assert "domain not allowed" in out["error"], url


def test_great_circle_known_distances():
    assert fd.distance_km("BEY", "CDG") == pytest.approx(3_190, abs=60)
    assert fd.distance_km("JFK", "LHR") == pytest.approx(5_540, abs=60)
    assert fd.distance_km("BEY", "BEY") == 0
    assert fd.distance_km("BEY", "ZZZ") is None
    assert fd.distance_km("dxb", "doh") == fd.distance_km("DOH", "DXB")


def test_nonstop_estimate_and_route_facts():
    assert fd.nonstop_estimate_minutes(0) == 30
    assert fd.nonstop_estimate_minutes(800) == 90
    assert fd.nonstop_estimate_minutes(3330) % 5 == 0
    facts = fd.route_facts("BEY", "CDG")
    assert facts.distance_km and 3_100 < facts.distance_km < 3_300
    assert facts.nonstop_estimate_minutes and 240 < facts.nonstop_estimate_minutes < 300
    assert facts.attribution
    empty = fd.route_facts("BEY", "ZZZ")
    assert empty.distance_km is None and empty.nonstop_estimate_minutes is None
