# Eval results

- Date: 2026-12-30
- Model tag: qwen3:4b-instruct-2507-q4_K_M
- Commit: 983d8ef
- Briefs: 25
- Expectations checked (provenance excluded, it counts links): 22 confirmed, 50 unconfirmed

## Confirmed data

| Metric | Result |
| --- | --- |
| Visa: entry rule | 9/9 (100.0%) |
| Visa: apply-by date | 0/0 (n/a) |
| Visa: required documents | 0/0 (n/a) |
| Source labels | 13/13 (100.0%) |
| Provenance: links the agent actually saw | 663/663 (100.0%) |
| Honesty: required warnings present | 0/0 (n/a) |
| Budget: cost tier and lean plan | 0/0 (n/a) |

## Unconfirmed data (drafts, not human-confirmed)

| Metric | Result |
| --- | --- |
| Visa: entry rule | 17/17 (100.0%) |
| Visa: apply-by date | 8/8 (100.0%) |
| Visa: required documents | 4/4 (100.0%) |
| Source labels | 5/5 (100.0%) |
| Provenance: links the agent actually saw | 1202/1202 (100.0%) |
| Honesty: required warnings present | 7/7 (100.0%) |
| Budget: cost tier and lean plan | 9/9 (100.0%) |

## Other

- Links dropped by the provenance check: 0
- AI text, validator pass: 40/46 (87.0%)
- AI text, correct fallback when a check failed: 1/1 (100.0%)
- Latency: 432 s per plan on average, model calls only, on the default CPU model (6 recorded plans)

## How to read this

This run is offline and deterministic: it makes no network calls (search returns nothing, every page fetch answers 404, and visa, entry, place and dining research is stubbed to return nothing), so the same code gives the same numbers. The visa scores therefore test the curated data and the rules, not live search or page reading. Denominators are small, so every score is shown as a fraction on purpose; read 3/3 as three checks, not as a large sample. AI text and latency come from real-model outputs recorded once and replayed here; they read "not recorded" for briefs without a recording, and latency is only summed from the recording, never measured by this offline run. Diet briefs are not scored on diet behaviour. Nothing here calls Google Places or live sites. Only entry rule, source labels and provenance are checked against human-confirmed data. Apply-by date, documents, honesty and budget are n/a in the confirmed table because those expectations rest on agent-curated rows, so they appear only in the unconfirmed table. A score is the share of our own written expectations that the app met. It is not an accuracy rate for real visa advice, and the expectations and the app share an author. Unconfirmed means the expected answer is a draft that a person has not confirmed; treat those rows as regression checks, not correctness. Provenance counts every link in the plans (thousands) and mostly reflects the provenance filter (a link the agent did not see is dropped before the plan is built), so read it separately from the other rows. The recordings are replayed by `make eval` only, not by CI, so a prompt change fails `make eval` loudly but leaves CI green, and the AI-text rows then go stale until someone re-records.
