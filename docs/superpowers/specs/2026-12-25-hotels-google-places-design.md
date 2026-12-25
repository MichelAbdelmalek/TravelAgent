# Hotels from Google Places, free tier only: design

Date: 2026-12-25. Status: approved by the user in conversation (the 800 calls per month cap is the assistant's call, open to change).

## Intent
The user wants real hotels with user ratings and reviews in the hotels tab, "like flights do", and wants to stay inside Google's free monthly allowance so nothing is ever billed. Today the tab shows areas plus Booking.com and Google search links (`HOTELS_NAMED=false`), because no free price source exists (Amadeus is shut down, Hotellook closed on 20 Oct 2025, Booking.com Demand API and trivago need partner contracts).

## Goals
- Per stay city, up to 5 real hotels from Google Places (New): name, rating out of 5, review count, price level when Google returns one, up to 2 review excerpts quoted exactly with author and attribution, Google Maps link.
- Hard guard so the free allowance cannot be exceeded.
- Everything else (areas, search links, indicative prices, budget estimate) stays as it is when the feature is off, over its cap, or fails.

## Non-goals
- Real nightly prices or availability (no source; needs Duffel Stays or a partner contract, a later project).
- Booking inside the app. Photos. Place Details calls. Caching Google content (their terms forbid storing it beyond the place ID).
- Any AI-written text about these hotels: names, ratings and reviews come from Google only and are never rewritten by the LLM.

## Anti-goals
Any Google bill. Any traveller data (names, dates of birth, nationality, party details) sent to Google. An invented or paraphrased review.

## Constraints
- Security first: key only in env as `GOOGLE_PLACES_API_KEY` (secret, never logged), host `places.googleapis.com` added to the existing outbound allowlist and SSRF guard, response shape validated, output sanitised in the web app, URLs pass the existing provenance check.
- Only the city and country text of the stay goes into the query ("hotels in Paris, France"). The request carries a field mask that asks for only the fields shown.
- Free allowance: Google's pricing page lists Text Search Enterprise 1,000 free per month and Text Search Enterprise + Atmosphere 1,000 free per month (USD 35 and 40 per 1,000 beyond). Which tier holds `rating`, `userRatingCount`, `reviews` and `priceLevel` is NOT stated on that page: the builder must confirm it from the SKU details page and count against the smallest free cap of any tier the field mask touches.
- No cache of Google content. Review text is shown with the attribution Google's policy requires (https://developers.google.com/maps/documentation/places/web-service/policies).
- Contract change is additive (1.23): `contracts/openapi.yaml`, the Pydantic models in `agent/app/models` and the Java records in `web/.../contract` change together, then both test suites run.
- Only the `web` service publishes a port. The agent container is read-only today with a tmpfs `/tmp`, so a persisted counter needs one new small named volume.

## Approaches considered
1. **Google Places Text Search, one call per city, free-tier counter (chosen).** Self-serve, gives real named hotels with ratings and reviews, cost is zero while under the cap.
2. Booking.com Demand API or trivago: closed to us (partner contract / invite only). Rejected.
3. Duffel Stays: has real rates and ratings, but the account is test only and Stays access is unconfirmed. Kept as the later route for real prices.
4. Scraping Google Hotels, Booking or trivago: breaks their rules. Rejected.

## Design (the how)
- **Flag and settings:** `PLACES_HOTELS_ENABLED` (default false), `GOOGLE_PLACES_API_KEY`, `PLACES_MONTHLY_CAP` (default 800; validated 1..900 so a typo cannot exceed the free 1,000), `PLACES_MAX_CITIES_PER_PLAN` (default 3), per-call timeout, one hotel list size of 5.
- **Free-tier guard:** a monthly counter (calendar month, UTC) saved to a small JSON file on a new named volume, checked and incremented before every Google call, fail closed: if the file cannot be read or written, or the cap is reached, no Google call is made and the tab falls back to today's content with an INFO notice that says why. A failed or timed-out call still counts. A short circuit breaker stops repeat failures. The counter file holds only a month key and a number.
- **Defence in depth outside the code:** the user sets a Google Cloud daily quota limit on the Places API and a budget alert at 1 USD. The final handoff lists the exact console steps. This is the only limit that holds if the counter has a bug.
- **Where it runs:** in the hotels specialist's deterministic path, per stay city that has a real city name. A country-only destination (no city) makes no call and the tab says to name a city. The `arranged` accommodation case stays "skip hotel search".
- **Ranking and filter (rules, no LLM):** drop hotels with fewer than 20 reviews or a rating under 3.5, sort by rating weighted by review count, keep 5. Respect `min_stars` only if Google returns a comparable field; otherwise ignore it and say so.
- **Display:** hotels tab (web, print, Markdown) shows each hotel with rating, review count, excerpts with author and "Google" attribution, Google Maps link and the existing Booking.com search link per hotel; prices stay "indicative" with the existing links. Badge "Rated by Google users".
- **Budget:** unchanged (tier estimate). A Google price level is shown as a hint only and never enters the budget.
- **Notices (additive warning codes, free strings):** over the monthly cap, key missing, Google error or timeout, no named city. Never blocks the plan.
- **Logs:** counts, status and seconds only. No query text, no hotel names, no review text, no key.

## What the builder decides
Exact Pydantic field names and types for the new hotel fields, the template layout, which tier each field belongs to (must be verified), test fixtures (hand-written from Google's documented response shape and marked UNVERIFIED until a real response is recorded), and how the counter file is locked for concurrent plans.

## Open items for the user
- Create the Google Cloud project, enable billing (a card is required even for the free tier), create a key restricted to the Places API (New), and set the quota and budget alert. The assistant never sees or prints the key; the user puts it in `.env`.
- Confirm the 800 per month cap (about 800 city searches).
- Deploy order: agent before web. Rollback: `PLACES_HOTELS_ENABLED=false`.
