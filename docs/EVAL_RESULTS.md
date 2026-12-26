# Eval results

- Date: 2026-12-26
- Model tag: qwen3:4b-instruct-2507-q4_K_M
- Commit: 829840c
- Briefs: 25
- Expectations checked (links not counted): 22 confirmed, 50 unconfirmed

## Confirmed data

| Metric | Result |
| --- | --- |
| Visa: entry rule | 9/9 (100.0%) |
| Visa: apply-by date | 0/0 (n/a) |
| Visa: required documents | 0/0 (n/a) |
| Source labels | 13/13 (100.0%) |
| Provenance: links the agent actually saw | 629/629 (100.0%) |
| Honesty: required warnings present | 0/0 (n/a) |
| Budget: cost tier and lean plan | 0/0 (n/a) |

## Unconfirmed data (drafts, not human-confirmed)

| Metric | Result |
| --- | --- |
| Visa: entry rule | 17/17 (100.0%) |
| Visa: apply-by date | 8/8 (100.0%) |
| Visa: required documents | 4/4 (100.0%) |
| Source labels | 5/5 (100.0%) |
| Provenance: links the agent actually saw | 1126/1126 (100.0%) |
| Honesty: required warnings present | 7/7 (100.0%) |
| Budget: cost tier and lean plan | 9/9 (100.0%) |

## Other

- Links dropped by the provenance check: 0
- AI text, validator pass: not recorded
- AI text, correct fallback when a check failed: not recorded
- Latency: n/a: not recorded

## How to read this

This run is offline and deterministic: it uses saved web pages and no network, so the same code gives the same numbers. Denominators are small, so every score is shown as a fraction on purpose; read 3/3 as three checks, not as a large sample. AI text and latency come from recorded real-model outputs and read "not recorded" until those outputs are recorded; latency is never measured by this offline run. Diet briefs are not scored on diet behaviour. Nothing here calls Google Places or live sites.
