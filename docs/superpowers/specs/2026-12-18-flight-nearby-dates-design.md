# Flight choices: nearby dates when the exact dates have no cached fare (short design)

Date: 2026-12-18. Status: draft, waiting for Michel's approval. Builds on `2026-12-16-flight-multi-airport-design.md`
(contract 1.19) and `2026-12-14-flight-fare-sources-design.md`.

## Why
The first live run with real Travelpayouts credentials (2026-12-18, Cairo to France, 10 to 15 Mar 2027) returned
no fare for any airport. The Aviasales cache is sparse: the exact date pair is almost always empty, while the same
month has a real fare (CAI to CDG: 247 USD, leaves 10 Mar, returns 18 Mar, direct; CAI to ORY: 370 USD). The choices
table was empty even though prices exist. Michel chose "nearby dates" over testing other date pairs.

## Goals
- A hub airport with no exact-date fare shows the cheapest cached fare close to the requested dates, clearly labelled
  as different dates, with the real dates on the row.
- Exact-date fares always rank before nearby-date fares.

## Non-goals and anti-goals
- The main-pair picks (`fare_picks`, the single flight figure in the summary and the budget) stay exact-dates only.
  A nearby fare must never become the budget's flight price or be shown as if it matched the traveler's dates.
- No change to the traveler's dates, and no automatic re-plan (that is piece 3).
- No new source. Duffel stays exact-dates (it searches live offers).

## Approaches considered
1. **Month fallback in the Aviasales client (chosen).** When the exact search (any stops and direct) returns nothing,
   one extra request asks for the same month, round trip, sorted by price; rows are kept only if close enough.
   Cost: at most 1 extra request per hub, only when the exact search was empty.
2. Use the existing `grouped_prices` calendar call (cheapest per departure day). Needs a fixed trip length and returns
   many rows we do not need; the scan already uses it, but it cannot express "about this long".
3. Test other date pairs until one hits the cache. Proves the parser only; travelers would still see "no fares".

## Design (my calls, marked where a number is mine)
- **Closeness (my call, settings with defaults):** departure within 7 days of the requested start
  (`FARE_NEARBY_DEPART_DAYS`, 1..14, default 7) and trip length within 3 days of the requested length
  (`FARE_NEARBY_LENGTH_DAYS`, 0..7, default 3). Outside that, the row is dropped, not shown.
- **Month crossing:** the request covers the requested start month; a window that crosses a month boundary is not
  searched further (one request only, my call to keep the cost flat).
- **Scope:** only the hub choices use the fallback; `picks_for` for the main pair is unchanged.
- **Contract 1.20 (additive, server-only):** `FlightChoice.dates_differ: bool` (default false). The pick already
  carries its own outbound and inbound dates.
- **Ranking:** exact-date choices first, then nearby ones, each group ranked as today; the cap of 6 is unchanged.
- **Web, print and Markdown:** a "Different dates" badge on the row and the actual dates shown; no new Book rules.
- **Notice:** when every choice is a nearby-dates fare, one INFO line says the traveler's exact dates had no cached
  fare. Wording to be written in the plan.
- **Budget:** each hub search costs up to 3 Aviasales requests instead of 2 when the exact dates are empty; 4 hubs
  can reach 12 of the 60 per hour. Documented next to the existing cost line.
- **Rollback:** `FLIGHT_HUBS_ENABLED=false` removes the whole table, including nearby fares.

## Left to the builder
Exact request parameters for the month call (the probe on 2026-12-18 showed `departure_at=2027-03`, `one_way=false`
returns round-trip rows with `return_at`), the row-filter function, the badge markup and the notice sentence.

## Review focus
- A nearby fare must never reach `fare_picks`, the budget or the summary figure.
- Empty month response, month response without `return_at`, and a row outside the closeness window show nothing.
- The Book link of a nearby fare is the cached Aviasales link and keeps the usual host and marker checks.
