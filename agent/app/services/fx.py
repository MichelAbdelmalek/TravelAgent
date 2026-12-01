"""Frankfurter FX rates (no key). Cached 6 h. Failure returns None (budget then marks lines ESTIMATED)."""

from __future__ import annotations

import datetime as dt

import httpx
from cachetools import TTLCache

from app.models.sections import FxRate


class FxService:
    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")
        self._cache: TTLCache[tuple[str, str], FxRate | None] = TTLCache(maxsize=256, ttl=6 * 3600)

    async def rate(self, from_ccy: str, to_ccy: str) -> FxRate | None:
        from_ccy, to_ccy = from_ccy.upper(), to_ccy.upper()
        if from_ccy == to_ccy:
            return FxRate(**{"from": from_ccy}, to=to_ccy, rate=1.0, as_of=None, source="identity")
        key = (from_ccy, to_ccy)
        if key in self._cache:
            return self._cache[key]
        result: FxRate | None = None
        try:
            resp = await self._http.get(
                f"{self._base}/latest", params={"from": from_ccy, "to": to_ccy}, timeout=10.0
            )
            if resp.status_code == 200:
                body = resp.json()
                rate = body.get("rates", {}).get(to_ccy)
                if rate:
                    as_of = None
                    try:
                        as_of = dt.date.fromisoformat(body.get("date", ""))
                    except ValueError:
                        pass
                    result = FxRate(**{"from": from_ccy}, to=to_ccy, rate=float(rate), as_of=as_of, source="ECB via Frankfurter")
        except (httpx.HTTPError, ValueError):
            result = None
        if result is not None:  # do not cache failures for long
            self._cache[key] = result
        return result
