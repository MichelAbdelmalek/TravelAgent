# Fares for flexible dates: design (short)

Date: 2026-12-22. Size: small change. Status: approved by Michel in chat on 2026-12-22 (design read in the previous message).

## Intent and why
A plan with flexible dates (and a country-only destination such as "France") got no flight prices and no multi-airport table. Reason found in a real plan (travel-plan-20261222.md): `fare_query` in `agent/app/services/fare_service.py` returns `(None, FareSkipReason.NOT_EXACT_DATES)` whenever `req.dates.mode != DatesMode.EXACT`, and the Flights tab then says "choose exact dates". A flexible plan already has concrete dates in the brief (start of the window, or the dates the traveller chose on the "Which dates?" page), so the fares can be priced for exactly the dates the plan uses.

## Goals
- Every fare feature behind `FARE_SOURCES_ENABLED` works for flexible-dates plans, using the brief's dates: the multi-airport table (`FLIGHT_HUBS_ENABLED`), the main-pair Aviasales picks, Duffel, and the nearby-date fares.
- The traveller is told the fares are for those dates only and that other dates in the window may cost less.

## Non-goals and anti-goals
- No search across the window for the cheapest dates (the existing flight scan stays web-seen only).
- No change to the request budget (60 per hour, up to 14 per plan), flags, hosts, HMAC, CSRF, SSRF guard or link provenance.
- Anti-goal: a traveller reads the table as the cheapest date of the window. Anti-goal: the fare dates differ from the plan dates.
- Exact-dates plans behave exactly as before (no new notice).

## Approaches
A (chosen, approved): remove the exact-dates gate in `fare_query`, so all fare features use the brief's dates, and add one INFO notice. One code path.
B (rejected): lift the gate only for the airport table. Needs a second code path and leaves a city destination with flexible dates unpriced.
C (rejected): keep the gate and ask for exact dates. Does not fix the report.

## Design
- `fare_query`: drop the `DatesMode.EXACT` check. Dates come from `flight_search_params` as today. Keep OPEN_JAW and NO_AIRPORT skips.
- Notice: when the request's dates mode is flexible and fares or choices were requested, add one INFO warning with a new code (suggested `FLIGHT_FARES_FLEX_BASIS`, builder may rename, additive, contract 1.22). Text (rule-based, no LLM): "Fares are for {start} to {end}, the start of your flexible window ({window start} to {window end}). Other dates in the window may cost less." Use "the dates you chose" instead of "the start of your window" when the traveller answered the "Which dates?" question.
- Contract 1.22 (additive): `contracts/openapi.yaml`, Pydantic models, Java records/enums, example JSON `contracts/examples/plan_result_1_22.json`, and the existing contract-version tests.
- Web, print and Markdown show the notice like other INFO warnings (no new UI).
- `FareSkipReason.NOT_EXACT_DATES` stays in the enum and message map (compatibility with stored plans and the contract); it is no longer produced.

## Constraints
- Python 3.12 and Java 21 as today; both suites, ruff and mypy must pass; the agent deploys before the web.
- Rollback: `FARE_SOURCES_ENABLED=false`, or revert; the notice has no flag of its own.
- If `FLIGHT_REPLAN_ENABLED` is on, a re-plan from a flexible plan already uses exact dates; no change needed, but the builder must confirm with a test.

## Left to the builder (marked as my calls, check them)
- Exact notice code name and wording; severity INFO.
- Whether the notice also appears when no fare was found (my call: yes, only if a fare search was actually attempted).
- Test updates: `tests/test_fare_service.py:112` currently expects the skip; replace with flexible-dates cases (country-only destination with hubs on, city destination, flexible with a chosen-dates answer, exact dates unchanged, no notice for exact).
