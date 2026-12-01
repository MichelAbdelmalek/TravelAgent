"""Google Places API (New) text search. Enabled only with GOOGLE_PLACES_API_KEY.

The API key travels in a header, never in the URL. Results are cached only for the lifetime of one
job (dict passed in by the orchestrator), in line with Google's terms.
"""

from __future__ import annotations

import httpx
from pydantic import BaseModel, Field

from app.config import Settings
from app.tools.registry import ToolSpec, truncate, wrap_data

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.rating",
        "places.userRatingCount",
        "places.priceLevel",
        "places.googleMapsUri",
        "places.websiteUri",
        "places.regularOpeningHours.weekdayDescriptions",
        "places.servesVegetarianFood",
        "places.primaryType",
    ]
)


class PlacesUnavailable(Exception):
    pass


class PlacesClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        assert settings.google_places_api_key is not None
        self._http = http
        self._key = settings.google_places_api_key.get_secret_value()

    async def search_text(
        self,
        query: str,
        *,
        included_type: str | None = None,
        min_rating: float | None = None,
        max_results: int = 10,
        lat: float | None = None,
        lng: float | None = None,
        language: str = "en",
    ) -> list[dict]:
        body: dict = {"textQuery": query, "pageSize": min(max_results, 10), "languageCode": language}
        if included_type:
            body["includedType"] = included_type
        if min_rating:
            body["minRating"] = min_rating
        if lat is not None and lng is not None:
            body["locationBias"] = {"circle": {"center": {"latitude": lat, "longitude": lng}, "radius": 5000.0}}
        try:
            resp = await self._http.post(
                PLACES_URL,
                json=body,
                headers={"X-Goog-Api-Key": self._key, "X-Goog-FieldMask": FIELD_MASK},
                timeout=20.0,
            )
        except httpx.HTTPError as exc:
            raise PlacesUnavailable("transport") from exc
        if resp.status_code != 200:
            raise PlacesUnavailable(f"http {resp.status_code}")
        out = []
        for p in resp.json().get("places", []):
            loc = p.get("location") or {}
            out.append(
                {
                    "place_id": p.get("id"),
                    "name": truncate((p.get("displayName") or {}).get("text"), 120),
                    "address": truncate(p.get("formattedAddress"), 200),
                    "lat": loc.get("latitude"),
                    "lng": loc.get("longitude"),
                    "rating": p.get("rating"),
                    "rating_count": p.get("userRatingCount"),
                    "price_level": p.get("priceLevel"),
                    "google_maps_uri": p.get("googleMapsUri"),
                    "website_uri": p.get("websiteUri"),
                    "weekday_hours": [truncate(x, 80) for x in (p.get("regularOpeningHours") or {}).get("weekdayDescriptions", [])],
                    "serves_vegetarian": p.get("servesVegetarianFood"),
                    "primary_type": p.get("primaryType"),
                }
            )
        return out


class PlacesSearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=200, description="e.g. 'halal restaurant Le Marais Paris'")
    city: str = Field(max_length=80)
    included_type: str | None = Field(default=None, description="e.g. restaurant, museum")
    min_rating: float | None = Field(default=None, ge=1, le=5)
    max_results: int = Field(default=8, ge=1, le=10)


def places_tool(client: PlacesClient, job_cache: dict) -> ToolSpec:
    async def handler(a: PlacesSearchIn) -> dict:
        key = (a.query.lower(), a.city.lower(), a.included_type, a.min_rating, a.max_results)
        if key in job_cache:
            return wrap_data(job_cache[key])
        try:
            results = await client.search_text(
                f"{a.query} {a.city}".strip(), included_type=a.included_type, min_rating=a.min_rating, max_results=a.max_results
            )
        except PlacesUnavailable:
            return {"error": "provider_unavailable"}
        job_cache[key] = results
        return wrap_data(results)

    return ToolSpec(
        "places_text_search",
        "Search Google Places for restaurants and attractions. Returns ids, addresses, ratings, hours, map links.",
        PlacesSearchIn,
        handler,
        "Searching places",
    )
