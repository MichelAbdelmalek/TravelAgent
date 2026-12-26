import asyncio
import json
import multiprocessing
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.services.places_budget import PlacesBudget, Reserve


def at(iso: str):
    d = datetime.fromisoformat(iso)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return lambda: d


def read(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "u.json").read_text())


async def test_first_use_creates_file(tmp_path):
    b = PlacesBudget(tmp_path / "u.json", cap=2, clock=at("2026-12-25"))
    assert await b.reserve() is Reserve.OK
    assert read(tmp_path) == {"month": "2026-12", "count": 1}
    assert b.used() == 1


async def test_cap_reached_no_write(tmp_path):
    b = PlacesBudget(tmp_path / "u.json", cap=2, clock=at("2026-12-25"))
    got = [await b.reserve() for _ in range(3)]
    assert got == [Reserve.OK, Reserve.OK, Reserve.CAP_REACHED]
    assert read(tmp_path)["count"] == 2


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"month":"2026-12"}',
        '{"month":"12-2026","count":1}',
        '{"month":"2026-12","count":-1}',
        '{"month":"2026-12","count":"3"}',
        '{"month":"2026-12","count":1,"x":1}',
    ],
)
async def test_corrupt_file_fails_closed(tmp_path, content):
    p = tmp_path / "u.json"
    p.write_text(content)
    b = PlacesBudget(p, cap=5, clock=at("2026-12-25"))
    assert await b.reserve() is Reserve.STORE_ERROR
    assert p.read_text() == content
    assert b.used() is None


async def test_missing_directory_fails_closed(tmp_path):
    b = PlacesBudget(tmp_path / "no" / "u.json", 5)
    assert await b.reserve() is Reserve.STORE_ERROR


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
async def test_unwritable_fails_closed(tmp_path):
    d = tmp_path / "ro"
    d.mkdir()
    (d / "u.json").write_text('{"month":"2026-12","count":1}')
    (d / "u.json.lock").write_text("")
    d.chmod(0o500)
    try:
        b = PlacesBudget(d / "u.json", 5, clock=at("2026-12-25"))
        assert await b.reserve() is Reserve.STORE_ERROR
    finally:
        d.chmod(0o700)


async def test_month_rollover_utc(tmp_path):
    (tmp_path / "u.json").write_text('{"month":"2026-12","count":800}')
    b = PlacesBudget(tmp_path / "u.json", 800, clock=at("2027-01-01T00:00:01+00:00"))
    assert await b.reserve() is Reserve.OK
    assert read(tmp_path) == {"month": "2027-01", "count": 1}


async def test_rollover_uses_utc_not_local(tmp_path):
    clock = at("2026-12-31T23:30:00-05:00")
    (tmp_path / "u.json").write_text('{"month":"2026-12","count":800}')
    b = PlacesBudget(tmp_path / "u.json", 800, clock=clock)
    assert await b.reserve() is Reserve.OK
    assert read(tmp_path)["month"] == "2027-01"


async def test_concurrent_reserves_never_exceed_cap(tmp_path):
    b = PlacesBudget(tmp_path / "u.json", cap=10)
    results = await asyncio.gather(*(b.reserve() for _ in range(25)))
    assert results.count(Reserve.OK) == 10
    assert read(tmp_path)["count"] == 10


def _worker(path: str) -> int:
    b = PlacesBudget(Path(path), cap=10)
    return sum(1 for _ in range(8) if asyncio.run(b.reserve()) is Reserve.OK)


def test_two_processes_share_cap(tmp_path):
    p = str(tmp_path / "u.json")
    with multiprocessing.get_context("spawn").Pool(2) as pool:
        oks = pool.map(_worker, [p, p])
    assert sum(oks) == 10
    assert read(tmp_path)["count"] == 10


async def test_count_above_cap_is_cap_reached(tmp_path):
    (tmp_path / "u.json").write_text('{"month":"2026-12","count":900}')
    b = PlacesBudget(tmp_path / "u.json", 800, clock=at("2026-12-25"))
    assert await b.reserve() is Reserve.CAP_REACHED
    assert read(tmp_path)["count"] == 900


@pytest.mark.parametrize(
    "month",
    ["2027-01", "9999-99", "2026-13", "0000-00", "2026-12\n", "２０２６-12", "2026-1", "2026-00"],
)
async def test_future_or_invalid_month_fails_closed(tmp_path, month):
    p = tmp_path / "u.json"
    content = json.dumps({"month": month, "count": 1})
    p.write_text(content)
    b = PlacesBudget(p, cap=5, clock=at("2026-12-25"))
    assert await b.reserve() is Reserve.STORE_ERROR
    assert p.read_text() == content
    assert b.used() is None


async def test_backwards_clock_fails_closed(tmp_path):
    p = tmp_path / "u.json"
    p.write_text('{"month":"2026-12","count":3}')
    b = PlacesBudget(p, cap=5, clock=at("2026-11-30"))
    assert await b.reserve() is Reserve.STORE_ERROR
    assert read(tmp_path) == {"month": "2026-12", "count": 3}
    assert b.used() is None


@pytest.mark.parametrize("target", ["os.replace", "tempfile.mkstemp", "os.fsync"])
async def test_write_failure_fails_closed(tmp_path, monkeypatch, target):
    p = tmp_path / "u.json"
    content = '{"month":"2026-12","count":1}'
    p.write_text(content)

    def boom(*a, **k):
        raise OSError("disk")

    mod, name = target.split(".")
    import os as _os
    import tempfile as _tf

    monkeypatch.setattr(_os if mod == "os" else _tf, name, boom)
    b = PlacesBudget(p, cap=5, clock=at("2026-12-25"))
    assert await b.reserve() is Reserve.STORE_ERROR
    assert p.read_text() == content
    assert [f.name for f in tmp_path.iterdir() if f.name.startswith(".usage-")] == []
