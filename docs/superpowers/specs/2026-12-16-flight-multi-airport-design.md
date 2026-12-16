# Flights from any airport of the destination country: design (pieces 1 and 2)

Status: written from the conversation of 2026-12-15 and 2026-12-16. The user said "Yes, that order is fine" to the order below and asked for the plan; this document has not been reviewed on its own. Piece 3 (choose a flight, then re-plan) gets its own design afterwards.

## Why
A plan for "Cairo to France" showed an empty Flights tab: the origin had no airport (no resolver from the origin city), and a country-only destination became one fake city "France" that no airport matches. The user wants prices from the country's airports in any city, the destination kept as a country, and enough data per flight to pick one.

## Goals
1. The origin airport is resolved from the origin city when `origin.airport_iata` is empty.
2. A country-only destination stays a country. Flights are searched to the country's main airports (up to 6, ordered by traffic).
3. The Flights tab lists up to 6 good flights across those airports. Each row: from/to airport and city, price with source and age, stops and where, duration, both legs' times, airline, baggage, Book link only where the existing fare rules allow it. The Cheapest / Best balance / Non-stop picks stay on top.
4. When flights cannot be searched, the top of the Flights tab says why in plain words and what to do.

## Non-goals and anti-goals
- No pre-plan question page, no dependence on `HITL_ENABLED`.
- No change of dates, cities, hotels or itinerary in these pieces (piece 3 does the re-plan).
- No new fare source, no scraping, no paid API. The 60 requests per hour budget stays; more airports must not exhaust it for other plans.
- No guessed airports: unknown stays unknown and says so.

## Approaches
A. Resolve airports only (origin resolver and message). Smallest, fixes the screenshot, does not give a country search.
B. A. plus a curated per-country hub list, one fare search per hub through the existing `FareService`, merged and ranked into a new `flight_choices` list. Chosen order: the user asked for any airport of the country.
C. Free-text web research per airport only. Rejected: unverified prices and the model is a 4B CPU model.

Recommended and selected scope: B.

## Design
- Data: `agent/app/data/country_hubs.yaml`, ISO2 to an ordered list of at most 6 IATA codes that exist in `airports.csv` with the same country. AI-drafted, flagged `checked_by: draft` until a person confirms (new human task H-F5).
- `flight_data.resolve_origin_airport(city, country)`: the origin city through the existing `airport_for_stay`; used in `planner.py` when no origin IATA is given.
- `flight_data.country_hubs(country)`: the hub airports.
- Country-only destination: `brief.city_plan` keeps its single stop for hotels and itinerary, but the flights agent searches `country_hubs(country)` when the request has no destination cities. The first stop's airport is no longer required.
- Search: for each hub (cap `FLIGHT_HUB_MAX` = 6, request cap shared with the existing budget; stop asking when the cap is spent) call the existing fare path with `arrival_airport_iata` set to the hub. Merge offers, drop duplicates, rank by three keys (cheapest, fewest stops, best price per travel hour), keep the first 6.
- Contract 1.19, additive, server-only: `FlightSection.flight_choices` (list of at most 6 `FlightChoice`: `id` `fc_N`, `airport_iata`, `airport_city`, `pick` (the existing `FarePick` fields), `rank_reasons`), and `FlightSection.flight_notice` (one plain sentence for the top of the tab, with a code `NO_ORIGIN_AIRPORT`, `NO_DEST_AIRPORT`, `NO_FARES`).
- Web: Flights tab shows the notice, then the picks, then a table of choices; print and Markdown show the same without Book links.
- Deploy the agent before web. Rollback: `FLIGHT_HUBS_ENABLED=false` (default false) keeps today's behaviour.

## Left to the builder
Column layout of the table, exact wording of the three notices (plain, no jargon), tie-breaks in the ranking.

## Open items for the user
Data task H-F5: confirm the hub list per country. Piece 3: how a chosen flight starts a re-plan.
