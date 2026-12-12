# Flight month hint (short design)

Date: 2026-12-12. Status: draft, awaiting approval.

## Intent and why
The 2026-12-12 live test showed web search gives no per-date fares (0 of 15 searches kept a day-priced item), only month-level figures ("$460 in March 2027"). The user chose to keep a month-level hint instead of per-date choice or a paid fare API.

## Goals
- When a flexible window touches two or more months, show one INFO line on the Flights tab: the cheapest month seen, the price, and the compared month ("March looked cheaper than April: from about $460 vs $520, web-seen, unverified").
- No new searches: reuse the DATED observations the scan already collects per candidate month.
- Say nothing when only one month has a price, or the window is inside one month.

## Non-goals / anti-goals
- No per-day claim, no change of the chosen dates, no new question page, no new fare source.
- Must never read as a quote: wording keeps "web-seen, unverified" and the month-level basis.

## Constraints
- Contract change is additive (1.16): one optional notice code `FLIGHT_MONTH_HINT` with the two months and prices in the existing notice fields. Deploy the agent before web.
- No PII in logs; reuse the existing outlier, PER_PERSON and not-ONE_WAY filters.
- Behind the existing `FLIGHT_SCAN_ENABLED` flag, so rollback is unchanged.
- Windows inside one month: the scan alone can't compare months, so no hint. That is accepted.

## Approaches
1. **Reuse scan observations (chosen, my call):** group the scan's DATED items by month, compare cheapest per month. Free, small, only works when the window crosses a month boundary and both months returned a figure.
2. Extra month-only searches for the neighbouring months: covers one-month windows too, but costs more searches and the data is just as thin. Not chosen.
3. Real fare API: out of scope, needs a key and licence decision.

## Left to the builder
Exact notice wording and rounding, a minimum gap (my proposal: show only when the difference is at least `FLIGHT_SCAN_GOOD_PRICE_PCT`, 15%), and Flights tab placement beside the existing scan notices.
