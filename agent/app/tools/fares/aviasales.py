"""Aviasales Data API (Travelpayouts) fare source: cached, unverified prices with an affiliate Book link.

Response shape is taken from the plan's "Pinned provider facts" (marked VERIFY). Every field is optional: a
missing or malformed field is "not stated" (None / empty), never guessed. A row without a usable price or with
an IATA code that is not three capital letters is dropped.

Secrets: the token is sent only in the X-Access-Token header; the marker only inside the built Book link. Neither
is logged, put in an exception, a cache key or a returned object (the Book link itself carries the marker, as the
affiliate programme requires). Log lines carry only the allowlisted keys.

Failure handling (what ERROR means here): any failure to get a usable answer from the API (timeout, connection
error, TLS/DNS, redirect, non-JSON body, HTTP 5xx, 401/403) raises FareUnavailable(ERROR) AND trips the shared
breaker for this source, so the next plans skip it for FARE_BREAKER_TTL_S. HTTP 429 trips the breaker and raises
FareUnavailable(BREAKER_OPEN). fare_json cannot tell a non-JSON 429/5xx from garbage (it raises ERROR and loses
the status), so we trip on every FareUnavailable from it: a false trip only costs one breaker period. An empty or
success:false answer is a normal "no price" result (empty list) and does not trip.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import time
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.config import Settings
from app.models.common import Money
from app.models.sections import FareLeg, FareSkipReason, FareSource
from app.services import flight_data
from app.tools.fares.base import FareGate, FareOffer, FareQuery, FareUnavailable, fare_json

log = logging.getLogger(__name__)

SOURCE = FareSource.AVIASALES_CACHED
_HOSTS = frozenset({"api.travelpayouts.com"})
_BOOK_HOST = "www.aviasales.com"
_IATA = re.compile(r"^[A-Z]{3}$")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_PATH = re.compile(r"^/[A-Za-z0-9/_\-]+(\?[A-Za-z0-9=&%_.\-]*)?$")
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T(\d{2}:\d{2})")
_AIRLINE = re.compile(r"^[A-Z0-9]{2,3}$")
_FLIGHT_NO = re.compile(r"^[0-9]{1,4}[A-Z]?$")


def _safe_path(link: object) -> str | None:
    if not isinstance(link, str) or not _PATH.match(link) or link.startswith("//"):
        return None
    return link


def _build_url(base: str, link: object, marker: str | None) -> str | None:
    path = _safe_path(link)
    if path is None:
        return None
    parts = urlsplit(base.rstrip("/") + path)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "marker"]
    if marker:
        query.append(("marker", marker))
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query, safe="-._"), ""))
    check = urlsplit(url)
    if check.scheme != "https" or check.hostname != _BOOK_HOST or check.username or check.password or check.port:
        return None
    return url


def _local_time(value: object) -> str | None:
    """'YYYY-MM-DDTHH:MM' only when the string carries a time; a bare date is "not stated"."""
    if isinstance(value, str):
        m = _TIME.match(value)
        if m:
            return value[:16]
    return None


def _stops(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 5:
        return None
    return value


def _minutes(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _seen_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _iata(row: dict[str, Any], *keys: str, fallback: str) -> str | None:
    for key in keys:
        v = row.get(key)
        if v is not None:
            return v.strip().upper() if isinstance(v, str) and _IATA.match(v.strip().upper()) else None
    return fallback if _IATA.match(fallback) else None


def _map_row(row: object, *, origin: str, dest: str, adults: int, currency: str, base: str) -> FareOffer | None:
    if not isinstance(row, dict):
        return None
    raw = row.get("price")
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        return None
    try:
        price = Decimal(str(raw))
    except InvalidOperation:
        return None
    if not price.is_finite() or price <= 0:
        return None
    frm = _iata(row, "origin_airport", "origin", fallback=origin)
    to = _iata(row, "destination_airport", "destination", fallback=dest)
    if frm is None or to is None:
        return None
    airline = row.get("airline")
    code = airline.strip().upper() if isinstance(airline, str) and _AIRLINE.match(airline.strip().upper()) else None
    number = row.get("flight_number")
    number_s = str(number).strip().upper() if isinstance(number, int | str) and not isinstance(number, bool) else ""
    known = flight_data.get_airline(code)
    outbound = FareLeg(
        from_iata=frm,
        to_iata=to,
        depart_at_local=_local_time(row.get("departure_at")),
        stops=_stops(row.get("transfers")),
        carriers=[code] if code else [],
        carrier_names=[known.name if known else code] if code else [],
        flight_numbers=[f"{code}{number_s}"] if code and _FLIGHT_NO.match(number_s) else [],
        duration_minutes=_minutes(row.get("duration_to")),
    )
    inbound = None
    if row.get("return_at") or row.get("return_transfers") is not None:
        inbound = FareLeg(
            from_iata=to,
            to_iata=frm,
            depart_at_local=_local_time(row.get("return_at")),
            stops=_stops(row.get("return_transfers")),
            duration_minutes=_minutes(row.get("duration_back")),
        )
    return FareOffer(
        source=SOURCE,
        price_per_person=Money(amount=price, currency=currency),
        price_total=Money(amount=price * adults, currency=currency),
        outbound=outbound,
        inbound=inbound,
        checked_bags=None,
        cabin_bag=None,
        seen_at=_seen_at(row.get("found_at")),  # VERIFY: field name; None when the response states none
        expires_at=None,
        book_url=_build_url(base, row.get("link"), None),  # validated, no marker; the client adds it
        offer_ref=None,
    )


def _currency(body: dict[str, Any], fallback: str) -> str | None:
    c = body.get("currency", fallback)
    c = c.upper() if isinstance(c, str) else ""
    return c if _IATA.match(c) else None


def parse_prices(body: dict[str, Any], q: FareQuery, *, base: str) -> list[FareOffer]:
    """Pure: response body -> offers. Never raises on odd input; unusable rows are dropped."""
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list) or body.get("success") is False:
        return []
    currency = _currency(body, q.currency)
    if currency is None:
        return []
    rows = (_map_row(r, origin=q.origin, dest=q.dest, adults=q.adults, currency=currency, base=base) for r in data)
    return [o for o in rows if o is not None]


_NEARBY_MAX = 10
MONTH_MARGIN_S = 2.0  # room left for currency conversion inside the same deadline


def _leg_date(leg: FareLeg | None) -> date | None:
    stamp = leg.depart_at_local if leg else None
    if not stamp:
        return None
    try:
        return date.fromisoformat(stamp[:10])
    except ValueError:
        return None


def nearby_offers(offers: list[FareOffer], q: FareQuery, *, today: date) -> list[FareOffer]:
    """Pure: keep month rows whose real dates sit inside the nearby window of the requested trip.

    A row needs a stated time on both legs, a departure not before today, a departure within
    nearby_depart_days of the requested start, a return after departure and a trip length within
    nearby_length_days of the requested length. At most 10 rows, in the response's price order.
    """
    if q.ret is None or q.nearby_depart_days is None:
        return []
    max_length_diff = q.nearby_length_days if q.nearby_length_days is not None else 0
    want_length = (q.ret - q.depart).days
    kept: list[FareOffer] = []
    for o in offers:
        dep, ret = _leg_date(o.outbound), _leg_date(o.inbound)
        if dep is None or ret is None or dep < today or ret <= dep:
            continue
        if abs((dep - q.depart).days) > q.nearby_depart_days:
            continue
        if abs((ret - dep).days - want_length) > max_length_diff:
            continue
        kept.append(dataclasses.replace(o, dates_differ=(dep, ret) != (q.depart, q.ret)))
        if len(kept) == _NEARBY_MAX:
            break
    return kept


class AviasalesClient:
    source = SOURCE

    def __init__(self, http: httpx.AsyncClient | None, settings: Settings, gate: FareGate) -> None:
        self._http = http
        self._s = settings
        self._gate = gate

    # -- Book link -------------------------------------------------------------------------------------------
    def book_url(self, link: str | None) -> str | None:
        marker = self._s.travelpayouts_marker
        return _build_url(self._s.aviasales_book_base_url, link, marker)

    def _with_marker(self, url: str | None) -> str | None:
        if url is None:
            return None
        return self.book_url(url[len(self._s.aviasales_book_base_url.rstrip("/")) :])

    # -- requests --------------------------------------------------------------------------------------------
    async def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        token = self._s.travelpayouts_token
        if self._http is None or token is None or not token.get_secret_value():
            raise FareUnavailable(FareSkipReason.NOT_CONFIGURED)
        reason = self._gate.acquire(SOURCE)
        if reason is not None:
            self._log("refused", reason=reason.value)
            raise FareUnavailable(reason)
        url = f"{self._s.travelpayouts_base_url.rstrip('/')}{path}?{urlencode(params)}"
        started = time.monotonic()
        try:
            status, body = await fare_json(
                self._http,
                "GET",
                url,
                allowed_hosts=_HOSTS,
                headers={"X-Access-Token": token.get_secret_value()},
                body=None,
                timeout=self._s.fare_timeout_s,
            )
        except FareUnavailable:
            self._gate.trip(SOURCE)  # status is lost in fare_json: trip on every transport/parse failure
            self._log("error", reason=FareSkipReason.ERROR.value, started=started)
            raise
        if status == 429:
            self._gate.trip(SOURCE)
            self._log("http_429", reason=FareSkipReason.BREAKER_OPEN.value, started=started)
            raise FareUnavailable(FareSkipReason.BREAKER_OPEN)
        if status != 200:
            if status >= 500 or status in (401, 403):
                self._gate.trip(SOURCE)
            self._log(f"http_{status}", reason=FareSkipReason.ERROR.value, started=started)
            raise FareUnavailable(FareSkipReason.ERROR)
        return body

    def _log(self, status: str, *, reason: str | None = None, kept: int | None = None, started: float | None = None) -> None:
        extra: dict[str, Any] = {"source": SOURCE.value, "status": status}
        if reason:
            extra["reason"] = reason
        if kept is not None:
            extra["items_kept"] = kept
        if started is not None:
            extra["seconds"] = round(time.monotonic() - started, 2)
        log.info("fare_source", extra=extra)

    def _offers(self, body: dict[str, Any], q: FareQuery) -> list[FareOffer]:
        offers = parse_prices(body, q, base=self._s.aviasales_book_base_url)
        return [dataclasses.replace(o, book_url=self._with_marker(o.book_url)) for o in offers]

    async def search(self, q: FareQuery) -> list[FareOffer]:
        """Two requests: any stops, then direct only. A failure of the second keeps the first's offers."""
        if not (_IATA.match(q.origin) and _IATA.match(q.dest) and _IATA.match(q.currency.upper())):
            raise FareUnavailable(FareSkipReason.ERROR)
        out: list[FareOffer] = []
        search_started = time.monotonic()
        answered = 0
        for direct in (False, True):
            params = {
                "origin": q.origin,
                "destination": q.dest,
                "departure_at": q.depart.isoformat(),
                "return_at": q.ret.isoformat() if q.ret else "",
                "one_way": "false" if q.ret else "true",
                "direct": "true" if direct else "false",
                "currency": q.currency.lower(),
                "sorting": "price",
                "limit": "10",
                "page": "1",
            }
            if not q.ret:
                del params["return_at"]
            started = time.monotonic()
            try:
                body = await self._get("/aviasales/v3/prices_for_dates", params)
            except FareUnavailable:
                if out:
                    break
                raise
            offers = self._offers(body, q)
            self._log("ok" if offers else "empty", kept=len(offers), started=started)
            out.extend(offers)
            answered += 1
        if out or answered < 2 or q.ret is None or q.nearby_depart_days is None:
            return out
        if time.monotonic() - search_started + self._s.fare_timeout_s + MONTH_MARGIN_S > self._s.fare_deadline_s:
            self._log("month_skipped", reason="time_guard")
            return out  # a third request must not turn an empty answer into a hub-loop timeout
        params = {
            "origin": q.origin,
            "destination": q.dest,
            "departure_at": q.depart.isoformat()[:7],
            "one_way": "false",
            "direct": "false",
            "currency": q.currency.lower(),
            "sorting": "price",
            "limit": "30",
            "page": "1",
        }
        started = time.monotonic()
        try:
            body = await self._get("/aviasales/v3/prices_for_dates", params)
        except FareUnavailable as exc:
            if exc.reason == FareSkipReason.BUDGET_SPENT:
                raise  # the hub loop needs this to stop with BUDGET_CUT_SHORT
            self._log("month_failed", reason=exc.reason.value, started=started)
            return out  # the optional month request failing is "no fares", not an error
        kept = nearby_offers(self._offers(body, q), q, today=datetime.now(UTC).date())
        self._log("month_ok" if kept else "month_empty", kept=len(kept), started=started)
        return kept

    async def day_prices(self, origin: str, dest: str, month: str, length_days: int, currency: str) -> dict[date, FareOffer]:
        """Cheapest cached round trip per departure day of one month (one request), for the flexible-dates scan."""
        cur = currency.upper()
        if not (_IATA.match(origin) and _IATA.match(dest) and _IATA.match(cur) and _MONTH.match(month) and 1 <= length_days <= 60):
            raise FareUnavailable(FareSkipReason.ERROR)
        params = {
            "origin": origin,
            "destination": dest,
            "departure_at": month,
            "group_by": "departure_at",
            "min_trip_duration": str(length_days),
            "max_trip_duration": str(length_days),
            "direct": "false",
            "currency": cur.lower(),
        }
        started = time.monotonic()
        body = await self._get("/aviasales/v3/grouped_prices", params)
        data = body.get("data")
        out: dict[date, FareOffer] = {}
        if isinstance(data, dict) and body.get("success") is not False:
            # VERIFY: grouped_prices returns {"YYYY-MM-DD": {row}}; rows share the prices_for_dates fields.
            currency_ok = _currency(body, cur)
            for key, row in data.items():
                try:
                    day = date.fromisoformat(str(key)[:10])
                except ValueError:
                    continue
                if currency_ok is None:
                    continue
                o = _map_row(row, origin=origin, dest=dest, adults=1, currency=currency_ok, base=self._s.aviasales_book_base_url)
                if o is not None:
                    out[day] = dataclasses.replace(o, book_url=self._with_marker(o.book_url))
        self._log("ok" if out else "empty", kept=len(out), started=started)
        return out
