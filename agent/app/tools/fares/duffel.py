"""Duffel fare source: live, bookable offers (one offer request per search, one offer re-read per verify).

Response shape is HAND-WRITTEN from Duffel's public API (UNVERIFIED until Task 21 replaces the fixtures with
recorded responses). Every field is optional: a missing or malformed field is "not stated"; an offer without a
usable price, with a bad IATA code or with an unparsable leg is dropped.

Live gate: search()/get_offer() make NO http call unless settings.duffel_live_ready (a duffel_live_ token AND
DUFFEL_ENV=live). Offers with live_mode false are dropped unless the caller passes allow_test=True to parse_offers
(tests and manual test-environment runs only).

Privacy: the request body carries only airport codes, dates, passenger counts/ages, cabin and max_connections; no
names, emails or other PII. Secrets: the token is read with get_secret_value() only to build the Authorization
header. It is never logged, put in an exception, a cache key or a returned object. Log lines carry only the
allowlisted keys (no dates, prices, IATA codes, offer ids or URLs).
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings
from app.models.common import Money
from app.models.sections import FareLeg, FareSkipReason, FareSource
from app.tools.fares.base import FareGate, FareOffer, FareQuery, FareTooLarge, FareUnavailable, fare_json

log = logging.getLogger(__name__)

SOURCE = FareSource.DUFFEL_LIVE
_HOSTS = frozenset({"api.duffel.com"})
_IATA = re.compile(r"[A-Z]{3}")
_AIRLINE = re.compile(r"[A-Z0-9]{2,3}")
_FLIGHT_NO = re.compile(r"[0-9]{1,4}[A-Z]?")
_OFFER_ID = re.compile(r"off_[A-Za-z0-9]{4,64}")
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_GONE = (404, 410, 422)
_MAX_BYTES = 8_000_000  # a return_offers=true response is far larger than the 1 MB default


def _code(value: object, pattern: re.Pattern[str]) -> str | None:
    if isinstance(value, str) and pattern.fullmatch(value.strip().upper()):
        return value.strip().upper()
    return None


def _local(value: object) -> str | None:
    if isinstance(value, str) and _TIME.match(value):
        return value[:16]
    return None


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _dicts(value: object) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _leg(slice_: object) -> FareLeg | None:
    segs = _dicts(slice_.get("segments") if isinstance(slice_, dict) else None)
    if not segs:
        return None
    frm = _code((segs[0].get("origin") or {}).get("iata_code") if isinstance(segs[0].get("origin"), dict) else None, _IATA)
    to_raw = segs[-1].get("destination")
    to = _code(to_raw.get("iata_code") if isinstance(to_raw, dict) else None, _IATA)
    if frm is None or to is None:
        return None
    via: list[str] = []
    for s in segs[:-1]:
        d = s.get("destination")
        v = _code(d.get("iata_code") if isinstance(d, dict) else None, _IATA)
        if v is None:
            return None
        via.append(v)
    carriers: list[str] = []
    names: list[str] = []
    numbers: list[str] = []
    for s in segs:
        mc = s.get("marketing_carrier")
        code = _code(mc.get("iata_code") if isinstance(mc, dict) else None, _AIRLINE)
        if code is None:
            continue
        if code not in carriers:
            carriers.append(code)
            name = mc.get("name") if isinstance(mc, dict) else None
            names.append(name.strip()[:80] if isinstance(name, str) and name.strip() else code)
        no = s.get("marketing_carrier_flight_number")
        no_s = str(no).strip().upper() if isinstance(no, int | str) and not isinstance(no, bool) else ""
        if _FLIGHT_NO.fullmatch(no_s):
            numbers.append(f"{code}{no_s}")
    return FareLeg(
        from_iata=frm,
        to_iata=to,
        depart_at_local=_local(segs[0].get("departing_at")),
        arrive_at_local=_local(segs[-1].get("arriving_at")),
        stops=len(segs) - 1 if len(segs) - 1 <= 5 else None,
        via_iata=via,
        carriers=carriers,
        carrier_names=names,
        flight_numbers=numbers,
    )


def _bags(first_slice: object) -> tuple[int | None, bool | None]:
    """(checked bags every passenger has, any carry-on) from the first slice; None when nothing is stated."""
    checked: list[int] = []
    carry: list[bool] = []
    for seg in _dicts(first_slice.get("segments") if isinstance(first_slice, dict) else None):
        for p in _dicts(seg.get("passengers")):
            bags = _dicts(p.get("baggages"))
            if "baggages" not in p:
                continue
            c = 0
            has_carry = False
            for b in bags:
                q = b.get("quantity")
                q = q if isinstance(q, int) and not isinstance(q, bool) and q >= 0 else 0
                if b.get("type") == "checked":
                    c += q
                elif b.get("type") == "carry_on" and q > 0:
                    has_carry = True
            checked.append(c)
            carry.append(has_carry)
    if not checked:
        return None, None
    return min(checked), any(carry)


def _passenger_count(offer: dict[str, Any]) -> int:
    n = len(_dicts(offer.get("passengers")))
    if n:
        return n
    slices = _dicts(offer.get("slices"))
    segs = _dicts(slices[0].get("segments")) if slices else []
    return len(_dicts(segs[0].get("passengers"))) if segs else 0


def _map_offer(offer: dict[str, Any], *, allow_test: bool) -> FareOffer | None:
    if offer.get("live_mode") is not True and not allow_test:
        return None
    oid = offer.get("id")
    if not isinstance(oid, str) or not _OFFER_ID.fullmatch(oid):
        return None
    amount_raw = offer.get("total_amount")
    cur = _code(offer.get("total_currency"), _IATA)
    if isinstance(amount_raw, bool) or not isinstance(amount_raw, int | float | str) or cur is None:
        return None
    try:
        total = Decimal(str(amount_raw))
    except InvalidOperation:
        return None
    n = _passenger_count(offer)
    if not total.is_finite() or total <= 0 or n < 1:
        return None
    slices = _dicts(offer.get("slices"))
    if not slices or len(slices) > 2:
        return None
    try:
        out = _leg(slices[0])
        back = _leg(slices[1]) if len(slices) == 2 else None
        if out is None or (len(slices) == 2 and back is None):
            return None
        checked, cabin = _bags(slices[0])
        return FareOffer(
            source=SOURCE,
            price_per_person=Money(amount=(total / n).quantize(Decimal("0.01")), currency=cur),
            price_total=Money(amount=total, currency=cur),
            outbound=out,
            inbound=back,
            checked_bags=checked,
            cabin_bag=cabin,
            seen_at=None,
            expires_at=_when(offer.get("expires_at")),
            book_url=None,
            offer_ref=oid,
        )
    except (ValueError, InvalidOperation):  # pydantic validation of a leg or price
        return None


def parse_offers(body: dict[str, Any], *, allow_test: bool = False) -> list[FareOffer]:
    """Pure: offer_request response -> offers. Never raises on odd input; unusable offers are dropped."""
    data = body.get("data") if isinstance(body, dict) else None
    rows = _dicts(data.get("offers")) if isinstance(data, dict) else []
    mapped = (_map_offer(r, allow_test=allow_test) for r in rows)
    return [o for o in mapped if o is not None]


class DuffelClient:
    source = SOURCE

    def __init__(self, http: httpx.AsyncClient | None, settings: Settings, gate: FareGate) -> None:
        self._http = http
        self._s = settings
        self._gate = gate

    def _log(self, status: str, *, reason: str | None = None, kept: int | None = None,
             dropped: int | None = None, started: float | None = None) -> None:
        extra: dict[str, Any] = {"source": SOURCE.value, "status": status}
        if reason:
            extra["reason"] = reason
        if kept is not None:
            extra["items_kept"] = kept
        if dropped is not None:
            extra["items_dropped"] = dropped
        if started is not None:
            extra["seconds"] = round(time.monotonic() - started, 2)
        log.info("fare_source", extra=extra)

    async def _call(self, method: str, path: str, body: dict[str, Any] | None) -> tuple[int, dict[str, Any]]:
        token = self._s.duffel_token
        if self._http is None or token is None or not token.get_secret_value():
            raise FareUnavailable(FareSkipReason.NOT_CONFIGURED)
        reason = self._gate.acquire(SOURCE)
        if reason is not None:
            self._log("refused", reason=reason.value)
            raise FareUnavailable(reason)
        url = f"{self._s.duffel_base_url.rstrip('/')}{path}"
        headers = {
            "Duffel-Version": self._s.duffel_version,
            "Authorization": f"Bearer {token.get_secret_value()}",
            "Content-Type": "application/json",
        }
        started = time.monotonic()
        try:
            status, data = await fare_json(
                self._http, method, url, allowed_hosts=_HOSTS, headers=headers, body=body,
                timeout=self._s.fare_timeout_s + self._s.duffel_supplier_timeout_ms / 1000,
                max_bytes=_MAX_BYTES,
            )
        except FareTooLarge:  # not a provider outage: no breaker
            self._log("too_large", reason=FareSkipReason.ERROR.value, started=started)
            raise
        except FareUnavailable:
            self._gate.trip(SOURCE)
            self._log("error", reason=FareSkipReason.ERROR.value, started=started)
            raise
        if status == 429:
            self._gate.trip(SOURCE)
            self._log("http_429", reason=FareSkipReason.BREAKER_OPEN.value, started=started)
            raise FareUnavailable(FareSkipReason.BREAKER_OPEN)
        if status in _GONE and method == "GET":
            self._log(f"http_{status}", started=started)
            return status, data
        if status not in (200, 201):
            if status >= 500 or status in (401, 403):
                self._gate.trip(SOURCE)
            self._log(f"http_{status}", reason=FareSkipReason.ERROR.value, started=started)
            raise FareUnavailable(FareSkipReason.ERROR)
        return status, data

    @staticmethod
    def _request_body(q: FareQuery) -> dict[str, Any]:
        slices = [{"origin": q.origin, "destination": q.dest, "departure_date": q.depart.isoformat()}]
        if q.ret:
            slices.append({"origin": q.dest, "destination": q.origin, "departure_date": q.ret.isoformat()})
        passengers: list[dict[str, Any]] = [{"type": "adult"} for _ in range(q.adults)]
        passengers += [{"age": a} for a in q.child_ages]
        passengers += [{"age": 0} for _ in range(q.infants)]
        return {
            "data": {
                "slices": slices,
                "passengers": passengers,
                "cabin_class": q.cabin.lower(),
                "max_connections": 1,
            }
        }

    async def search(self, q: FareQuery) -> list[FareOffer]:
        if not self._s.duffel_live_ready:
            return []
        if not (_IATA.fullmatch(q.origin) and _IATA.fullmatch(q.dest)) or q.adults < 1:
            raise FareUnavailable(FareSkipReason.ERROR)
        params = {"return_offers": "true", "supplier_timeout": str(self._s.duffel_supplier_timeout_ms)}
        started = time.monotonic()
        _, body = await self._call("POST", f"/air/offer_requests?{urlencode(params)}", self._request_body(q))
        total = len(_dicts((body.get("data") or {}).get("offers"))) if isinstance(body.get("data"), dict) else 0
        offers = parse_offers(body)
        self._log("ok" if offers else "empty", kept=len(offers), dropped=total - len(offers), started=started)
        return offers

    async def get_offer(self, offer_id: str) -> FareOffer | None:
        """Re-read one offer; None when it is gone (404/410/422) or the live gate is closed."""
        if not self._s.duffel_live_ready or not _OFFER_ID.fullmatch(offer_id):
            return None
        started = time.monotonic()
        status, body = await self._call("GET", f"/air/offers/{offer_id}", None)
        if status in _GONE:
            return None
        data = body.get("data")
        offers = parse_offers({"data": {"offers": [data]}}) if isinstance(data, dict) else []
        offers = [o for o in offers if o.offer_ref == offer_id]
        self._log("ok" if offers else "empty", kept=len(offers), started=started)
        return offers[0] if offers else None

    async def create_links_session(self, data: dict[str, Any]) -> str | None:
        """POST /links/sessions; the raw data.url when it is a string, else None. The caller validates the URL."""
        if not self._s.duffel_live_ready:
            return None
        started = time.monotonic()
        _, body = await self._call("POST", "/links/sessions", {"data": data})
        inner = body.get("data")
        url = inner.get("url") if isinstance(inner, dict) else None
        self._log("ok" if isinstance(url, str) else "empty", started=started)
        return url if isinstance(url, str) else None
