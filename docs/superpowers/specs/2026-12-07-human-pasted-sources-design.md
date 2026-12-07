# Human-pasted official sources (visa first, then flights)

Status: draft for approval, 2026-12-07. Not implemented. Author: Claude, with Michel.

## Intent and why

Official pages (embassies, ministries, VFS/TLScontact/BLS, airlines) often cannot be read by the app:
`robots.txt` is fail-closed, 403 and bot challenges are final, provider sites are link-only by policy,
and every fetch is limited to the official-domain allowlist. The result is that visa facts stay drafts and
the plan says "open it yourself". A person can open those pages. This design lets a person hand the text
of a page to the app, with the safeguards the project already uses: a fact needs an official source, a date
and a verbatim quote; a shared fact is never confirmed by an agent.

On 2026-12-06/07 this was done by hand in chat: Michel pasted official pages and the agent wrote six data
rows (three Schengen requirement rows, four centre rows). It worked and it was safe. This design makes it
repeatable for the maintainer and available to a traveller for their own plan.

Flights come second because the plane-ticket information is the least accurate part of the plan: prices
come from search snippets and airline pages that are often blocked, stops are frequently not stated (so
there are no picks), and the hand comparison against Google Flights (H-F4) has never been done.

## Who is the human

- **Maintainer (Michel):** curates the shared data. Every shared fact goes through this person.
- **Traveller:** supplies a page for their own plan only. Their input never changes shared data.

## Goals

1. Maintainer lane, visa: turn pasted page text plus URL into a draft data row in seconds, with the quote
   and the allowlist check done by the tool.
2. Traveller lane, visa: on the visa tab, a traveller who opened the official start link can paste what it
   says and see the extracted channel, centre and who may apply there, labelled as unverified.
3. Flights: first measure how wrong the displayed fares are (maintainer lane), then let a traveller paste a
   fare they saw so their plan shows it as their own observation (traveller lane).

## Non-goals and anti-goals

- No scraping around blocks. No bypass of robots, challenges, the organization's browser policy or the SSRF guard.
- No accounts, database, review queue or admin screen (the app has none).
- A traveller paste never reaches shared data: not the KB, not `VISA_CHANNEL_CACHE`, not any cross-plan cache.
- No tool writes `checked_by: person`. The maintainer sets it after reading the page.
- The pasted text is never logged and never stored beyond the single response.
- No LLM in the extraction in this version (determinism, cost, and no prompt-injection surface).
- Failure to avoid: a pasted page that is wrong, fake or hostile being shown as "confirmed" or reaching another traveller.

## Constraints (from CLAUDE.md and the project rules)

Security first; secrets from env; HMAC between web and agent; CSRF on the form; official-domain allowlist
and URL provenance check stay; no passport numbers; no PII in logs; contract change means
`contracts/`, Pydantic and Java records together, then both test suites; only `web` is exposed, on
127.0.0.1; deploy the agent before the web.

## Approaches considered

- **A. Two lanes sharing one extractor (chosen).** Maintainer command plus a per-plan traveller paste box.
- B. Traveller pastes feed a review queue for the maintainer. Rejected: needs storage, an admin screen and
  abuse handling; the app has none, and untrusted pastes could hold hostile text or personal details.
- C. Maintainer lane only. Rejected as the end state: travellers would still see "open it yourself". It is
  the first step of A.

## Design

### Shared extractor (agent, pure, no network, no LLM)

New module `agent/app/services/paste_extract.py`, built on `channel_extract.py`, `visa_centres.py` and
`link_policy.py`. Input: `text`, `source_url`, `residence`, `destination`, `kind`. Output: a
`PastedFacts` object: channel (provider or embassy, language-independent token match), city or centre
name as written, who may apply (a list of residence countries when the page names them), lead time in
days when stated, each fact with the verbatim quote it came from.

Rules:
- Every returned fact carries a quote that must occur word for word in the pasted text; otherwise it is dropped.
- A provider counts only when the residence country is named within 300 characters (existing rule). Pages
  in other languages: the provider token still matches, the residence match uses English and local-language
  country names; when it does not match, the result says "provider named, residence not matched" and the
  row stays a draft.
- The source URL host must be on the official allowlist (`official_domains.yaml`). Otherwise: rejected, with a reason.
- Input is stripped of HTML and capped (20,000 characters).

### Phase 1: maintainer lane, visa

A command `make curate-visa` (script under `scripts/`) reads the page text from a file or stdin plus
`--url`, `--residence`, `--destination`. It prints a draft `centres` row (or a note when only a
requirement row applies) with `last_checked` set to today and `checked_by` left empty, then runs the same
rules as `make check-visa-kb` on the draft. It never writes a data file. The maintainer reviews, sets
`checked_by: person` and `confidence: HIGH`, regenerates `CHECKSUMS`, and commits.

### Phase 2: traveller lane, visa

On the visa tab, where a pair shows the "start at the official page" link, a "Paste what the page says" form
(textarea, source URL, CSRF token). The web service posts to a new stateless agent route
(`POST /v1/paste/visa`, HMAC) and renders the result inline for that request only. It states "From your
paste, not verified", shows the quote, and says when the paste differs from our reviewed data (reviewed
data is never overwritten). Nothing is stored; reloading the page loses the result.

Contract 1.13, additive: the route request (`residence`, `destination`, `source_url`, `text`) and response
(`PastedFacts`). The plan result schema does not change.

### Phase 3: flights

1. **Measure (maintainer).** `make flight-check` runs the app's research for a route and date and prints
   the displayed range, stops and basis next to a field where the maintainer enters the Google Flights
   price read by hand. Output is a table of error per route, saved under `docs/`. Target: at least five
   routes including Cairo to Rethymno (the open H-F4).
2. **Paste a fare (traveller).** On the Flights tab, a box for the fare text the traveller saw. The existing
   `flight_extract` functions read it into one price observation labelled "your paste" with stops when
   stated. Shown as their own observation card, not mixed into the app's picks. Recalculating the budget from
   it is a later decision.

## Success

- Replaying the four pages pasted on 2026-12-06/07 (EG to NL, LB to DE, LB to NL, LB to FR) yields draft
  rows whose channel and city equal the rows committed by hand, and none is marked confirmed.
- A traveller paste leaves the KB, the channel cache and the logs unchanged (tests assert this).
- A hostile paste (script tags, "ignore previous instructions", 1 MB of text) is rejected or inert.
- The flight check reports an error figure for five routes.

## Left to the builder

Names of the command and route files; the exact textarea cap if 20,000 is wrong; the layout of the paste
form; how to cover Arabic and French country names (use `pycountry` translations or a small table); the
fixtures for the golden tests (the pasted pages must not be committed verbatim: keep short anchored excerpts).

## Calls made after the builder check (mine; Michel can overrule)

1. **Quote check.** It runs on the normalized paste: HTML stripped, NFKC, non-breaking spaces and smart quotes mapped to plain ones, whitespace collapsed, case folded. The quote returned is cut from that normalized text. Tests: the golden replay and a hostile paste.
2. **Traveller result card.** It shows the URL host next to the quote and says "we cannot check that this text comes from that page". It states only the channel family and the city as written; the list of residences is shown as the quoted text. No link is ever built from pasted content: links come only from our own start link and the allowlisted provider table.
3. **"Differs from our reviewed data".** It compares channel family and city with the shipped centre row, and only when that row is person-confirmed. States: matches, differs, no reviewed row, reviewed row is a draft (no comparison, the paste is just shown).
4. **Requirement rows.** Out of scope for this version. The maintainer command prints a note that requirement rows are still read from the regulation by a person. The success criteria cover centre rows only.
5. **Form and plan state.** One form per visa pair; the pair travels in hidden fields and is checked against the pairs of the loaded plan. The web service already re-loads a plan by job id (`PlanLoader`, with a short cache), so the POST validates the pair from that and re-renders the visa tab with the result. Nothing is stored.
6. **Flights phase 3.** Planned later as its own plan. `make flight-check` reads a CSV that the maintainer fills with the hand-read Google Flights price and runs the research through the agent service. The fare-paste formats are defined then, because `flight_extract` was written for snippets and airline pages and may not parse Google Flights text.
7. **Java side.** Reuse `AgentServiceClient` and its HMAC signing; the builder decides the record names; the 20,000-character cap is enforced in the web service and again in the agent.
8. **Abuse control.** Reuse the existing `RateLimitFilter`. The extractor uses linear scans (no nested quantifiers), the 20,000 cap and a time budget; a test feeds it pathological input.

## Size

A project in three phases. Each phase is planned and built on its own; visa phases first.
