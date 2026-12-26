"""Persisted monthly call counter that keeps Google Places inside its free tier.

Fails closed: any doubt about the stored count means no call is made.
The count is incremented BEFORE the call. The file holds only month and count.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from app.config import Settings

log = logging.getLogger("app.places_budget")

_MONTH_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")


class Reserve(StrEnum):
    OK = "OK"
    CAP_REACHED = "CAP_REACHED"
    STORE_ERROR = "STORE_ERROR"


class _StoreError(Exception):
    pass


def _parse(raw: str) -> tuple[str, int]:
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise _StoreError from exc
    if not isinstance(data, dict) or set(data) != {"month", "count"}:
        raise _StoreError
    month, count = data["month"], data["count"]
    if not isinstance(month, str) or _MONTH_RE.fullmatch(month) is None:
        raise _StoreError
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        raise _StoreError
    return month, count


def _why(exc: BaseException) -> str:
    cause = exc.__cause__
    return type(cause).__name__ if cause is not None else type(exc).__name__


class PlacesBudget:
    def __init__(
        self,
        path: Path,
        cap: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._path = Path(path)
        self._cap = cap
        self._clock = clock
        self._lock = asyncio.Lock()
        self._why = ""

    def _month(self) -> str:
        return self._clock().astimezone(UTC).strftime("%Y-%m")

    def _load(self, now: str) -> tuple[str, int]:
        if not self._path.parent.is_dir():
            raise _StoreError
        try:
            raw = self._path.read_text()
        except FileNotFoundError:
            return now, 0
        except OSError as exc:
            raise _StoreError from exc
        return _parse(raw)

    def _reserve_sync(self) -> tuple[Reserve, int | None]:
        now = self._month()
        try:
            lock_fd = os.open(str(self._path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        except OSError as exc:
            self._why = type(exc).__name__
            return Reserve.STORE_ERROR, None
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            month, count = self._load(now)
            if month > now:
                raise _StoreError  # future month or backwards clock: fail closed
            if month < now:
                count = 0
            if count + 1 > self._cap:
                return Reserve.CAP_REACHED, count
            tmp = ""
            try:
                fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".usage-")
                with os.fdopen(fd, "w") as f:
                    json.dump({"month": now, "count": count + 1}, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self._path)
            except OSError as exc:
                self._why = type(exc).__name__
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                return Reserve.STORE_ERROR, None
            return Reserve.OK, count + 1
        except (_StoreError, OSError) as exc:
            self._why = _why(exc)
            return Reserve.STORE_ERROR, None
        finally:
            os.close(lock_fd)

    async def reserve(self) -> Reserve:
        async with self._lock:
            status, used = await asyncio.to_thread(self._reserve_sync)
        if status is Reserve.STORE_ERROR:
            log.info("places_budget status=%s used=%s reason=%s", status.value, used, self._why)
        else:
            log.info("places_budget status=%s used=%s", status.value, used)
        return status

    def used(self) -> int | None:
        try:
            month, count = self._load(self._month())
        except (_StoreError, OSError):
            return None
        now = self._month()
        if month > now:
            return None
        return count if month == now else 0


_SHARED: PlacesBudget | None = None


def shared_places_budget(settings: Settings) -> PlacesBudget:
    """One counter per process (the file lock covers several workers)."""
    global _SHARED
    if _SHARED is None:
        _SHARED = PlacesBudget(Path(settings.places_counter_path), settings.places_monthly_cap)
    return _SHARED
