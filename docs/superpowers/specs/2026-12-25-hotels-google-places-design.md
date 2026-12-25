# Real places from Google Places (hotels, restaurants, attractions, hidden gems), free tier only: design

Date: 2026-12-25. Status: DRAFT v2 awaiting the user's approval (v1 covered hotels only). The 800 calls per month cap and the "hidden gem" rule are the assistant's calls.

## Intent
The user wants real, named places with user ratings and a summary of what reviewers say, "like flights do", for hotels, restaurants and tourist places including hidden gems in each city of the plan, and wants to stay inside Google's free monthly allowance ALL THE TIME so nothing is ever billed. Today the hotels tab shows areas and Booking.com/Google search links, the food tab shows AI-suggested restaurants flagged "may not exist, verify", and the itinerary is AI-written with an OpenStreetMap check. No free price source exists (Amadeus shut down, Hotellook closed 20 Oct 2025, Booking.com Demand API and trivago need partner contracts, Google has no public flights API).

## Goals
- Per stay city, from Google Places (New): up to 5 hotels, up to 5 restaurants (diet-aware), up to 6 top attractions and up to 4 hidden gems. Each shows name, rating out of 5, review count, price level when returned, Google Maps link, and Google's own review summary when Google provides one.
- Up to 2 review excerpts per place (the API returns at most 5 reviews per place, so excerpts are labelled "sample of reviews"; the rating and Google's summary reflect all reviews).
- A guard that keeps usage inside the free allowance at all times.
- Everything else (areas, search links, AI sections, budget estimate) stays as today when the feature is off, over its cap, or failing.

## Non-goals
- Real nightly prices or availability (no source; Duffel Stays or a partner contract later).
- Booking inside the app. Photos. Place Details calls. Caching Google content (terms forbid storing it beyond the place ID).
- Feeding Google text to our local LLM, or writing our own review summaries (terms risk and a weak model). Only Google's `reviewSummary` is used.
- Rewriting the itinerary engine: phase 1 shows the real attractions and gems as their own lists; using them as inputs to the day-by-day AI itinerary is a possible phase 2, not part of this work.
- Filtering by words found in reviews (that would be our own analysis of Google text); ranking uses Google's rating and review count only.

## Anti-goals
Any Google bill. Any traveller data (names, birth dates, nationality, party details, passport) sent to Google. An invented, edited or paraphrased review or summary.

## Constraints
- Security first: key only in env (`GOOGLE_PLACES_API_KEY`, secret, never logged), host `places.googleapis.com` on the outbound allowlist and SSRF guard, response shape validated, output sanitised in the web app, URLs through the existing provenance check, review text HTML-escaped.
- Only the city and country text plus a generic category phrase ("hotels in Paris, France", "vegetarian restaurants in ...", "top tourist attractions in ...") goes to Google. A diet tag is not personal data but is sent only as a generic word.
- Free allowance (Google pricing page, first tier): Text Search Pro 5,000, Enterprise 1,000, Enterprise + Atmosphere 1,000 free per month; USD 32/35/40 per 1,000 beyond. Which tier holds `rating`, `userRatingCount`, `reviews`, `priceLevel` and `reviewSummary` is NOT stated on that page: the builder must confirm it from the SKU details page. Every call counts against the SMALLEST free cap of any tier the field mask touches (1,000 at worst).
- Google's required display rules: attribution for place details and reviews with author and links; `reviewSummary` must show "Summarized with Gemini", link to the reviews on Google Maps (`reviewSummary.reviewsUri`) and offer the flag-content link; the summary is not guaranteed for every place, so it is optional in the UI. Policies: https://developers.google.com/maps/documentation/places/web-service/policies and https://developers.google.com/maps/documentation/places/web-service/review-summaries
- No cache of Google content; fetch live per plan.
- Contract change additive (1.23): `contracts/openapi.yaml`, Pydantic models in `agent/app/models` and Java records in `web/.../contract` change together, then both suites run.
- Only `web` publishes a port. The agent container is read-only with a tmpfs `/tmp`, so the persisted counter needs one new small named volume.

## Approaches considered
1. **Google Places Text Search, shared free-tier counter, Google's own review summary (chosen).** Self-serve, real named places, summary reflects all reviews, zero cost under the cap.
2. Local LLM summarises the (at most 5) excerpts: weaker, not "all reviews", and a terms risk. Rejected.
3. Booking.com Demand API, trivago: closed to us. Duffel Stays: later, for prices. Scraping Google Maps/Flights/Hotels, Booking, trivago: breaks their rules. Rejected.
4. TripAdvisor content API for reviews: unverified terms and also a handful of reviews. Not pursued.

## Design (the how)
- **Flags and settings:** `PLACES_ENABLED` (default false), `GOOGLE_PLACES_API_KEY`, `PLACES_MONTHLY_CAP` (default 800, validated 1..900, one counter shared by all categories), `PLACES_MAX_CITIES_PER_PLAN` (default 3), per-call timeout.
- **Calls:** per stay city with a real city name, three Text Search calls: hotels, restaurants (diet word from the plan, otherwise "restaurants"), attractions. Hidden gems come from the attractions result (up to 20 places) with no fourth call: top attractions are the highest review counts; hidden gems are rated 4.5 or higher with about 50 to 500 reviews and not among the top ones (rule, builder may tune the numbers). About 266 one-city plans fit in 800 calls.
- **Free-tier guard, fail closed:** a monthly counter (UTC calendar month) in a small JSON file on a new named volume, checked and incremented before every Google call. If the file is unreadable or unwritable, the cap is reached, the key is missing or the flag is off, no call is made and the plan shows today's content with an INFO notice saying why. A failed or timed-out call still counts. A short circuit breaker stops repeated failures. The file holds only a month key and a number.
- **Hard stop outside the code (user action, listed in the final handoff):** in Google Cloud set a Places API (New) daily request quota of 30 (at most about 930 a month) and a budget alert at USD 1, and restrict the key to Places API (New). This holds even if the counter has a bug. A card on the billing account is required by Google even for the free tier.
- **Ranking (rules only):** drop places under 20 reviews or rating under 3.5 (gems use their own rule), sort by rating weighted by review count.
- **Display:** hotels tab, food tab and a new "Places to visit" block (top attractions and "Hidden gems") in web, print and Markdown: rating, review count, price level hint, excerpts labelled as a sample with author, Google summary with its three required elements, Google Maps link, existing Booking.com link for hotels. Real places replace the AI-suggested restaurants for a city when Google returns results; AI items keep their "verify" label when it does not.
- **Budget:** unchanged. A price level never enters the budget.
- **Notices (additive warning codes, free strings):** over the monthly cap, key missing, Google error or timeout, no named city. Never blocks the plan. Country-only destinations make no calls.
- **Logs:** counts, status and seconds only. No query text, place names, review text or key.

## What the builder decides
Pydantic field names and types for the new fields, template layout, the exact tier of each field (must be verified), fixture shapes (hand-written from Google's documented Text Search response and marked UNVERIFIED until a real response is recorded), counter file locking for concurrent plans, how the restaurant diet word maps from the plan's diet tags.

## Open items for the user
- Create the Google Cloud project and billing account, create a key restricted to Places API (New), set the daily quota of 30 and the USD 1 budget alert, put the key in `.env` (the assistant never sees or prints it).
- Confirm: 800 calls per month cap; phase 2 (real places feeding the AI itinerary) later.
- Deploy: agent before web. Rollback: `PLACES_ENABLED=false`.
