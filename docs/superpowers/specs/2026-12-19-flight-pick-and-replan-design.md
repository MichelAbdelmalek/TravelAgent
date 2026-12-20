# Flight pick and re-plan: design

Date: 2026-12-19. Status: draft for approval. Size: a project (agent route, contract 1.21, web button, tests).

## Intent and why

The Flights tab now shows airport choices (`flight_choices`, contract 1.19) and, when the exact dates have no cached fare, nearby-date choices with a "Different dates" badge (1.20). The traveller can only look at them. Michel wants the traveller to pick a flight and have the plan follow it. Why: a plan whose budget, hotel nights and itinerary ignore the flight the traveller actually chose is not a plan for that trip.

## What a pick changes (found in the code and the live run)

- Same dates as asked: only the flight figure changes (budget flight line, summary, highlights). Hotels, itinerary, food and visa do not.
- Nearby dates (live example: asked 10 to 15 Mar, fare 10 to 18 Mar): start, end and length change, so hotel nights, itinerary days, visa timing, the checklist and the budget all change.
- There is no re-plan today. The web does not keep the form. It maps it to a `PlanRequest` (traveller names replaced by refs, the ref-to-name map held in the web session registry) and the agent stores the job. Plans are finished jobs; the form only creates new ones.
- The agent drops the trip request the moment a job finishes (`JobStore._scrub` sets `job.request = None`; found by the builder check). A different-dates re-plan needs that request, so the design must keep it (see Design, "Keeping the request").

## Goals

- A button on each flight choice row: "Use this flight" (same dates) or "Re-plan with these dates" (nearby dates).
- The result is a NEW plan, linked from the old one. The original stays unchanged and can be deleted on its own (Delete my data works per plan).
- Same-date pick: no LLM call, no new fare request, finishes in seconds. Recomputes only the figures that depend on the flight.
- Different-dates pick: a full new plan on the same request with the dates changed and the chosen flight as the flight figure. It reuses the stored fare, so it spends no new Aviasales request for the main pair.

## Non-goals and anti-goals

- No booking, no price guarantee. A cached fare stays "cached, may have changed" on the new plan.
- No change to the HMAC, CSRF, SSRF guard or link provenance. No new outbound host.
- Anti-goal: names, dates of birth or nationality reach the agent log or the LLM through this path. The agent receives only what it already receives today.
- Anti-goal: the original plan changes or disappears when a pick is used.
- Not in scope: choosing a flight on the main pair (`fare_picks`); a multi-airport open-jaw; editing other form fields during a re-plan.

## Approaches considered

1. Re-plan on every pick: simplest, but slow and wasteful for a same-date pick.
2. Two levels (chosen by Michel, 2026-12-19): re-price for same dates, full re-plan for different dates.
3. Prefill the form only: smallest, but a same-date pick does nothing and the choice is not remembered.

## Design (my calls, marked as such)

- Agent: one new route `POST /v1/plans/{job_id}/picks/{pick_id}/replan` (contract 1.21, additive). Body exactly `{}`. The pick id uses the existing `fp_[1-9][0-9]?` check. It reads the stored job request and the chosen `FlightChoice`, and answers 202 with a new `job_id`, like a normal submit. (My call: one route for both levels; the agent decides the level from `dates_differ`.)
- Same dates: the new job copies the old result, replaces the flight figure with the chosen pick, and re-runs only the deterministic budget step and the summary and highlight figure text. Marks the plan section `chosen_flight_id`. No LLM text is regenerated; the flight explanation falls back to the existing rule-based text.
- Different dates: the new job runs the normal pipeline on a copy of the stored request with `dates` replaced (exact mode, start = pick outbound date, end = pick return date). The chosen fare is passed as a pinned pick so the budget and summary use it. (My call: the dates become EXACT even if the original was flexible.)
- Web: a POST form with CSRF on each choice row, to `/plans/{id}/picks/{pickId}/replan`. It calls the agent route (signed), registers ownership of the new job with the old plan's ref-to-name map, and redirects to the new status page. The new plan shows "Based on plan <old link>". (My call: the ref map is copied in memory in the registry, never sent to the agent.)
- Keeping the request (recommended by Claude, option A; Michel to confirm): with `FLIGHT_REPLAN_ENABLED` on, the agent keeps the request in memory until the plan expires or Delete my data is used, instead of dropping it at finish. Nothing is written to disk, and the agent still never holds names (only refs). With the flag off, behaviour is exactly as today. Rejected: option B (web resends the form), because the web would then hold the whole form and the agent would receive a full request again.
- More calls: a re-plan needs the old plan alive; if it expired or was deleted the person sees "This plan is no longer available". A same-date re-price makes a deep copy with its own expiry, so deleting the original never affects the copy. The LLM sections stay as they were except the flight text, which becomes rule-based. Only the dates change for a different-dates pick: the hub airport is used for the fare, hotels and itinerary stay on the destination cities. A re-plan clears `skip_dates` and skips the flexible-dates question and scan. A re-plan of a re-plan is allowed, no depth limit. The web copies the name map per new plan; deleting one plan leaves the other working.
- Errors: unknown or expired job or pick: 404. The old job's stored request or result is gone (data deleted, restart): 410-style `NOT_FOUND`, shown as "This plan is no longer available". Rate limit: the web rate limit applies; the agent allows 10 re-plans per job per hour (my call).
- Contract 1.21: new route in `openapi.yaml`, new optional `chosen_flight_id` and `based_on_job_id` on the plan result (both server-set), Pydantic models, Java records, one new example JSON.
- Deploy the agent before the web. Rollback: remove the button (a config flag `FLIGHT_REPLAN_ENABLED`, default false, my call, so the feature ships dark).

## Constraints

- Security first: secrets from env, no PII in logs, no passport numbers, keep the web as the only service exposed to the browser.
- The agent never sees traveller names; the re-plan route must not take any name or ref map in its body.
- Change `contracts/`, the Pydantic models and the Java records together, then run both suites.

## What is left to the builder

- Where the stored request lives in the job (`agent/app/jobs/store.py`) and whether it survives a restart.
- How the pinned pick feeds the budget so the "Best balance" rule does not override it.
- Exact wording of the two buttons and the "Based on" line.
- The new-job id and progress display for a same-date re-price (it may skip most steps).
