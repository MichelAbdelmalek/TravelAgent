# Flight fare sources: Duffel and Aviasales, three picks with Book links (version 1), design

Date: 2026-12-14. Decided with Michel. Plan: not written yet.

## Intent and why

Today the Flights tab only shows what free web search happens to find: month-level prices, a few carriers, almost never a full
itinerary. The traveller wants the tab to behave like a travel agency: real flights with price, airline, stops, times and bags, the
best ones picked for them, and a **Book** link where they pay, with no copying or pasting by the traveller. The earlier live test
showed 0 of 15 searches kept a price for a specific day, so even the flexible-dates scan cannot pick dates.

Two new fare sources are used together and compared on every plan:

- **Duffel** (Duffel Flights API): live, bookable offers with full details. The traveller pays on Duffel's hosted checkout
  (Duffel Links). Needs a Duffel live account (Michel has none yet; see Constraints).
- **Aviasales Data API** (Travelpayouts, free token): cached cheapest prices per route and date, with airline and number of
  transfers, and an affiliate deep link to the booking site. Cached means the price may have changed.

## Goals

- For a plan with exact dates (and for the dates chosen by the flight scan), ask both sources for the route and show up to three
  picks on the Flights tab, each with a Book link:
  1. **Best balance**: the lowest total price among offers with at most 1 stop (if none has at most 1 stop, the lowest price among
     the offers with the fewest stops).
  2. **Cheapest**: the lowest total price, any stops.
  3. **Non-stop**: the lowest price among non-stop offers (row absent when there is none).
  The same flight in two rows is shown once; two picks that are the same offer collapse into one row carrying both labels.
- Each pick shows what is stated: price per person and its currency, airline(s), stops and the stop cities, departure and arrival
  times for both directions, bags included, the source name, and how fresh the price is ("checked live" or "seen N hours ago, may
  have changed").
- Ranking uses only the traveller's total price (converted to the plan currency with the existing FX service), stops and times.
  Never our commission or markup. No wording claims "best price" or "cheapest on the market".
- With a token set for only one source, or one source failing, the other still answers. With neither, or no result, the Flights
  tab is exactly what it is today (web search path unchanged).
- The flexible-dates flight scan prefers the Aviasales per-day prices over web snippets when the source is enabled (my call,
  separate last task, so the scan can finally price days).

## Non-goals (version 1)

- **Stopover** (a day in a chosen city). Version 2: it is two flights per plan and also changes hotels, budget, itinerary and may
  need a transit-visa check.
- Taking payment, passenger names, passport data, ticketing, changes or cancellation: all happen on Duffel's or the partner's page.
  We collect nothing.
- Skyscanner, Kiwi, Google Flights wrappers, any other fare source. A paid subscription of any kind.
- A scheduled price watcher, price history, or booking from the exported print/Markdown.
- Recomputing a finished plan when the traveller later picks another flight (budget keeps the figure of the picked "best
  balance" row; a re-pick changing the budget is version 2).

## Anti-goals (failure even if it technically works)

- A cached Aviasales price shown as a quote or as "live".
- Ranking or ordering by what we earn.
- Any card, passport or name data passing through our services or logs.
- A Book link that sends the traveller to a host that is not on the allowlist (open redirect).
- The fare sources silently weakening the existing rules: SSRF guard, official-domain allowlist, HMAC, CSRF, URL provenance,
  no PII in logs, secrets from env only.

## Constraints

- Contract 1.17, additive: `contracts/openapi.yaml`, examples, Pydantic models, Java records together, then both suites. Deploy
  the agent before the web. Both fare sources behind `FARE_SOURCES_ENABLED` (off by default); the new picks need no old-web
  support (an old web simply ignores unknown fields; the Flights tab shows the existing options).
- Secrets from env only (`SecretStr`): `DUFFEL_TOKEN`, `TRAVELPAYOUTS_TOKEN`; the affiliate `TRAVELPAYOUTS_MARKER` is not a secret
  but is not logged. Never in logs, errors, prompts or cache keys. The local `.env` is not edited by the build.
- New outbound hosts must be added to the agent's allowlist and the SSRF-guarded client: the Duffel API host, the Travelpayouts
  data API host. The Book-link hosts (Duffel checkout, the Aviasales/partner redirect host) are added to the web's link
  provenance allowlist. The builder confirms the exact hosts from the providers' documentation. Org browser policy applies to
  humans, not to server calls, but the builder must not bypass a provider's robots, rate limits or terms.
- Only IATA codes, dates, passenger counts by type, cabin class and currency are sent to a provider. No names, nationalities,
  dates of birth, emails.
- The agent builds structured data and codes only; the web builds every sentence from its message bundle and escapes values
  (`th:text`). No sentence from a provider is shown as text except carrier names normalised through our own table.
- Duffel offers expire. The Duffel Book link is created when the traveller clicks: web POST (CSRF) to a new web endpoint, which
  calls a new HMAC-signed agent endpoint with an opaque offer id; the agent re-checks the offer, creates the Duffel Links session,
  returns the URL; the web verifies the URL host against the allowlist and redirects. If the offer is gone the page says the price
  changed and offers a fresh search. Per-job and per-IP rate limit on that endpoint (builder picks values, documented).
- Aviasales caps: default about 100 requests per hour per IP (one help page lists 200; the builder reads the current docs and
  keeps a circuit breaker and a cache). Searches per plan stay small (one per direction, plus nearby airports already compared).
- Party with children or infants: the Aviasales data is per adult, so it is not used for such a party (my call; labelled
  accordingly); Duffel supports all passenger types.
- Duffel live needs a live account that Michel does not have yet. Until then Duffel runs only against the test environment (fake
  airlines), and the picks never show test offers to a real traveller (the agent returns no Duffel offers unless the token is a
  live token and `DUFFEL_ENV=live`).
- Tests use recorded fixtures only, no live call, `--network none`. Live checks are a separate manual step.
- We may earn a commission (Aviasales) or a markup (Duffel; version 1 sets markup to 0). The Flights tab says so in one plain line.

## Approaches considered

1. **Web calls the providers directly** (rejected): breaks the rule that the agent owns outbound traffic, keys and the SSRF guard.
2. **One source only, Aviasales first, Duffel later** (rejected by Michel: wants both compared each time).
3. **Chosen: a flight-source interface in the agent, two providers, one merge and ranking step.** The existing
   `FlightProvider` protocol in `app/tools/providers.py` (left over from the closed Amadeus client) is the precedent; the builder
   decides whether to reuse or replace it. The existing web-search research stays as the fallback. Ranking and picks are
   deterministic, no LLM.

## Decisions as Michel made them

- Both Duffel and Aviasales, compared each time, best offer first.
- "Best" means lowest price among options with few stops; the traveller also sees the non-stop and the plain cheapest.
- Traveller pays on the provider's own page through a link; nothing is paid inside the app.
- Stopover is version 2.

## Calls made after the builder check (mine, for Michel to check)

- **Two milestones, Aviasales first.** Milestone 1 = Aviasales provider, merge/ranking, three picks, plain Book links, contract
  1.17, web, print and Markdown; "version 1 done" is checked with an Aviasales token only. Milestone 2 = Duffel provider and the
  click-time Duffel Links endpoint, built against recorded fixtures and the test environment, switched on only when Michel has a
  live account that Duffel confirms can use Duffel Links (account, verification and merchant of record are Michel's to settle with
  Duffel; the build assumes nothing about them).
- **Aviasales picks carry fewer facts.** Any field the data does not state (times, stop cities, bags, flight numbers) is shown as
  "not stated", never guessed. An Aviasales row is only deduplicated against a Duffel offer when both state the same carrier and
  both outbound times; otherwise both stay, each with its source label.
- **Non-stop and Best balance from Aviasales:** one query for the cheapest with any transfers and one restricted to non-stop,
  per direction, so at most two requests per direction, cached; the builder confirms the endpoint supports it and otherwise
  derives the picks from what the one response returns.
- **Aviasales Book link is a plain affiliate link** (marker from env) passed through the existing web link helper and provenance
  allowlist (no new web endpoint, no click-time call). Only the Duffel link needs the click-time endpoint.
- **Legs:** picks are built for the main origin and destination pair of the plan (the pair the existing Flights section uses).
  Open-jaw and multi-destination plans keep today's web-search options and show no picks; nearby-airport comparison keeps working
  as it does and may feed the picks only for the pair's own airports.
- **Beside, not instead:** the picks are a new block above the existing options, which stay as they are. The budget flight figure
  uses the Best balance pick only when it comes from a live Duffel offer; an Aviasales (cached) price is labelled like any other
  web-seen price (observed, unverified, "may have changed") and feeds the budget and the lean-plan check the way the existing
  observed figures do. No new budget basis.
- **Passengers:** the request already carries `age_at_departure` and `age_group` per traveller, so Duffel passenger types need no
  contract addition. Cabin class already exists in `FlightSearchParams`. Only counts and ages go to a provider.
- **Limits:** the agent has one outbound IP, so the Aviasales limit is shared by every plan and scan. The fare sources get their own
  per-hour budget with a circuit breaker; the flexible-dates scan may use at most `FLIGHT_SCAN_MAX_DATES` extra Aviasales requests
  (one per date), served from the cache where possible, and falls back to today's behaviour when the budget is spent.

## What is left to the builder

Exact API endpoints, response mapping, host names, file and class names, message-bundle texts, FX handling per source, the
dedupe key (carrier, flight numbers, times), cache TTLs, rate-limit values, breaker values, the new enums (`FareSource`:
DUFFEL_LIVE, AVIASALES_CACHED; pick labels), the web Flights tab layout (reuse the existing option card), print view and
Markdown export lines, and the test fixtures. Version-1 success: with an Aviasales token set, a Beirut to Berlin plan with exact
dates shows up to three picks with Book links in the existing job time; with the tokens removed the tab is unchanged; both
suites, ruff and mypy are clean.
