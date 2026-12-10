# Flexible dates: flight date scan and "Which dates?" question (Phase 1), design

Date: 2026-12-10. Decided with Michel. Plan: `docs/superpowers/plans/2026-12-10-flexible-dates-flight-scan.md`.

## Intent and why

With FLEXIBLE dates (`window_start`, `window_end`, `length_days`, optional `flex_days`) the plan today starts at the
start of the window (or the start, middle or end chosen through the `DATES_START` question) and never compares flight
prices across the window. A traveller with a 30-day window and a 7-day trip wants to see which start dates are cheap,
which are a good price without many stops, and choose. Dates drive hotels, the itinerary, visa timing, seasonal events and
the budget, so the start date must be fixed before the plan is built, not after.

## Goals

- Before any specialist runs, price about 5 candidate start dates spread across the possible start range (both ends
  included, deterministic spread, fixed `length_days`).
- Count a date only when a source states a price for it and states its travel date. Month-only or undated prices
  ("teaser", `ROUTE_MINIMUM`) never count. Show how many dates were checked and how many had a price.
- Park the job (`AWAITING_INPUT`) and ask one question, "Which dates?", with 2 to 4 options chosen by rule: the
  cheapest; the best "good price, not too many stops"; up to two more only when their dates are clearly different.
- Each option carries start date, end date, a price figure with its basis label (never presented as a quote; the
  unverified wording of the Flights tab), stops only when a source states them, and carrier codes.
- The answer turns the request into EXACT dates for that run; the normal pipeline then runs once with them.

## Non-goals

- Exact-date mode (Phase 2: a "your flight" card on the Flights tab and a post-plan "choose another" pick for the same
  dates, planned later).
- Recomputing a finished plan in place.
- A paid fare API, Wikipedia or Wikivoyage, any new host, network target or published port.

## Constraints

- Behind `HITL_ENABLED` (off by default) and its own `FLIGHT_SCAN_ENABLED` (off by default). Not available with
  `PIPELINE_MODE=agentic` (the existing HITL rule).
- Caps: `FLIGHT_SCAN_MAX_DATES` (default 5, 2 to 7), `FLIGHT_SCAN_SEARCHES_PER_DATE` (default 3, at most
  `FLIGHT_RESEARCH_MAX_SEARCHES`), `FLIGHT_SCAN_DEADLINE_S` (default 90, must be below `JOB_TIMEOUT_SECONDS`),
  `FLIGHT_SCAN_GOOD_PRICE_PCT` (default 15). Same SearXNG, same flight allowlist, `PoliteFetcher`, robots rules,
  host spacing, breaker and SSRF guard as the Flights section, because the scan calls `research_flights` itself.
- Logs carry counts and codes only (dates checked, dates priced, options, seconds, outcome). No names, nationalities,
  dates of birth, prices or page text.
- The agent sends structured data and codes only (ISO dates, decimal amount, ISO-4217 currency, basis enum, stops
  integer or null, IATA airline codes, tag enums). The web builds every sentence from its message bundle and escapes
  every value (`th:text`). No link is built from the scan.
- The answer endpoint stays HMAC-signed (agent) and CSRF-protected (web). A choice id outside the offered set is
  rejected; the agent re-validates that the chosen start lies in the possible start range and that end = start +
  `length_days` before it changes the request.
- Contract 1.15, additive: `contracts/openapi.yaml`, examples, Pydantic models, Java records together, then both suites.
  Deploy the agent before the web (an old web shows the unknown code as RUNNING and the job uses the default after the
  timeout).

## Approaches considered

1. **Scan after the plan, offer "re-plan with these dates"** (rejected): the plan's hotels, visa timing and budget would
   be built for a date the traveller then drops; recompute in place is a non-goal.
2. **Price one month and split by day** (rejected): `research_flights` works per month; month-level prices are the same
   number for every day of the month and say nothing about which day is cheaper.
3. **Chosen: a gated pre-specialist scan that calls `research_flights` once per candidate date.** One additive seam in
   `ResearchRequest` (`depart_date`, `return_date`, both optional) puts the date in the query text and in the cache key;
   everything else (extraction, date evidence, currency conversion, outlier marking, caps) is reused unchanged. A new
   module filters each result to observations whose stated departure day equals the candidate, picks options by rule
   and hands a `Gap` to the existing question mechanism.

## Decisions

- New gap code `DATES_FLIGHT`. When the scan is eligible it replaces `DATES_START` and is asked first; the one-question
  rule stays, so no other gap is asked in that job (their defaults are today's behaviour). *User to check.*
- Eligible when: both flags on, mode FLEXIBLE, at least two possible start dates, FLIGHTS in the sections, and a usable
  origin and destination airport (the same rule the Flights section uses).
- Possible starts: offsets `0..slack` from `window_start`, `slack = gaps._slack(req)` (the existing formula); end date =
  start + `length_days`, the same convention as `fallbacks.deterministic_brief`.
- Candidates: `n = min(FLIGHT_SCAN_MAX_DATES, slack + 1)` offsets `round(i * slack / (n - 1))`, de-duplicated.
- A date counts when an observation is `DATED`, not an outlier, per person, ROUND_TRIP or UNKNOWN trip kind, its
  `travel_dates_text` gives a departure day equal to the candidate's day, and its price is in (or converted to) the
  budget currency. The date's figure is the lowest such price; its stops and carriers come from that observation.
  Basis is `OBSERVED`. Other currencies without a conversion are left out.
- Option rule: cheapest (tie: earlier date); "good" = price at most cheapest x (1 + pct/100), stops stated and at most
  the traveller's `max_stops` (or 1 when unset), lowest stops then lowest price then earliest; extras only when their
  start is at least 3 days from every chosen start, cheapest first, total at most 4.
- One priced date: no question; the plan uses that date with an INFO notice `FLIGHT_SCAN_ONE_DATE`. A question with one
  choice gives the traveller nothing to decide and costs up to 10 minutes.
- No priced date: today's behaviour (window start as now) plus INFO `FLIGHT_SCAN_NO_PRICE`. The scan's deadline or a
  research error counts as "no price" for the dates not reached.
- No answer in time: the cheapest scanned date (the default choice) plus INFO `FLIGHT_SCAN_DEFAULT_USED`.
- Choice ids `d_YYYYMMDD`. Two new nullable counters on the question: `dates_checked`, `dates_priced`.

## Left to the builder

The exact query wording for a dated search (one existing pattern with the date label in place of the month label), the
fixture texts, the message bundle wording within the keys the plan names, and the layout of the option rows on the
question page.
