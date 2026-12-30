# How the project was improved: the review and amendment loop

TravelAgent was not built in one pass. After the first working version, it was improved in cycles. This folder keeps the paper trail: one review per cycle (the review files) and one change plan per cycle (the amendment files), plus six amendments that are not tied to a cycle.

## The loop

1. **A reference plan.** One trip brief (travellers, route, dates, budget, diet) is given to a model with web access, which researches the trip and writes a plan. This is plan A. It is a yardstick, not the truth: the reviews say so and check disputed claims against sources. The first reference plans were written by a model with web access, not by a human travel agent.
2. **The project's own plan.** The same brief is run through TravelAgent. This is plan B.
3. **A review.** A separate reviewer reads A and B side by side, ranks the gaps, and traces each one to the code that causes it. The review ends with a ranked list of fixes (R1, R2, ...).
4. **An amendment.** An architect turns the ranked list into a change plan (`PLAN_AMENDMENT_*`): decisions taken, tasks, acceptance criteria and, where a field changes, a contract version bump.
5. **Implementation and checks.** An engineer implements the tasks. The Python and Java test suites, ruff and mypy must pass. Contract changes are made in `contracts/`, the Pydantic models and the Java records together.

Then the same brief is run again and the next review starts from that output. Reviews 1 to 7 follow this pattern. Cycles 8, 9 and 10 have an amendment but no review file of their own (see the table).

## Cycles

Contract versions are read from each amendment. "1.8 (unchanged)" means the cycle states that it makes no contract change.

| Cycle | Review | Amendment | Contract | Topic |
|---|---|---|---|---|
| 1 | [CYCLE_REVIEW_1](CYCLE_REVIEW_1.md) | [PLAN_AMENDMENT_CYCLE1](PLAN_AMENDMENT_CYCLE1.md) | 1.5 | Cairo to Amsterdam on USD 500: budget honesty and a lean plan |
| 2 | [CYCLE_REVIEW_2](CYCLE_REVIEW_2.md) | [PLAN_AMENDMENT_CYCLE2](PLAN_AMENDMENT_CYCLE2.md) | 1.6 | Beirut to Berlin and Munich: budget tier, flight basis, link check states |
| 3 | [CYCLE_REVIEW_3](CYCLE_REVIEW_3.md) | [PLAN_AMENDMENT_CYCLE3](PLAN_AMENDMENT_CYCLE3.md) | 1.7 | Place matching, wrong-city guard, vegetarian restaurants, Overpass retries |
| 4 | [CYCLE_REVIEW_4](CYCLE_REVIEW_4.md) | [PLAN_AMENDMENT_CYCLE4](PLAN_AMENDMENT_CYCLE4.md) | 1.8 | Two briefs (EG to NL, LB to DE): entry research and flight figures |
| 5 | [CYCLE_REVIEW_5](CYCLE_REVIEW_5.md) | [PLAN_AMENDMENT_CYCLE5](PLAN_AMENDMENT_CYCLE5.md) | 1.8 (unchanged) | Label and itinerary hygiene |
| 6 | [CYCLE_REVIEW_6](CYCLE_REVIEW_6.md) | [PLAN_AMENDMENT_CYCLE6](PLAN_AMENDMENT_CYCLE6.md) | 1.8 (unchanged) | Validators of model text, vegetarian web query, low-end price provenance |
| 7 | [CYCLE_REVIEW_7](CYCLE_REVIEW_7.md) | [PLAN_AMENDMENT_CYCLE7](PLAN_AMENDMENT_CYCLE7.md) | 1.8 (unchanged) for part 1; part 2 became 1.10 | Review 7 covers a Cairo to Crete mixed-nationality party. The amendment (A13) ports LangGraph onto main (part 1), then adds "ask only what is missing" (part 2) |
| 8 | none; its input is review 7 | [PLAN_AMENDMENT_CYCLE8](PLAN_AMENDMENT_CYCLE8.md) | 1.9 | Fixes from the Crete review: mixed-nationality visa, budget tier, airport for a city without one, two new request fields |
| 9 | none; started from a user request | [PLAN_AMENDMENT_CYCLE9](PLAN_AMENDMENT_CYCLE9.md) | 1.11 | Visa required or not per traveller, and which office to use |
| 10 | none; started from a user request | [PLAN_AMENDMENT_CYCLE10](PLAN_AMENDMENT_CYCLE10.md) | 1.12 | More specific flight data: prices, stops, airlines, airports |

Cycle 7's review predates its amendment's second part; the 1.9 number first planned for part 2 was taken by cycle 8, which is why part 2 is 1.10. Cycle 10's file is headed "plan only" because it was written before the code.

## Other amendments

These are not tied to a review cycle. The older ones were written before the review loop began.

| Amendment | Contract | Topic |
|---|---|---|
| [PLAN_AMENDMENT_OSS](PLAN_AMENDMENT_OSS.md) (A1) | n/a | Open-source LLM through Ollama, fully Dockerized |
| [PLAN_AMENDMENT_FLIGHTS](PLAN_AMENDMENT_FLIGHTS.md) (A2) | 1.1 and 1.2 | Usable on a Docker CPU, flight research, comfort and value picks |
| [PLAN_AMENDMENT_VISA](PLAN_AMENDMENT_VISA.md) (A3) | 1.3 | Visa document checklists, application centres, "complete file" guidance |
| [PLAN_AMENDMENT_LANGGRAPH](PLAN_AMENDMENT_LANGGRAPH.md) (A3, same number as the visa one) | n/a | LangGraph orchestration and per-task model routing |
| [PLAN_AMENDMENT_UI](PLAN_AMENDMENT_UI.md) (A4) | n/a | Travel UI redesign ("Route paper" visual language) |
| [PLAN_AMENDMENT_RESEARCH](PLAN_AMENDMENT_RESEARCH.md) (A6) | 1.4 | Research instead of "Unknown", honest labels, verified places |

The amendment numbers (A1 to A16) are the ones used inside the files. Where two files carry the same number (A3), the filename is the safe reference.

## Re-recording the eval

`make eval` replays real-model outputs stored in `agent/eval/fixtures/llm/<brief>.json` (the prompt is stored only as a hash). If a prompt or the model changes, replay fails with a mismatch and the recordings must be redone. Recording needs the running stack's Ollama and takes about 7 minutes per brief on the default CPU model:

```bash
docker run --rm --network travelagent_llm \
  -v "$PWD":/repo:ro -v "$PWD/agent/eval/fixtures/llm":/repo/agent/eval/fixtures/llm \
  -w /repo/agent -e EVAL_RECORD=1 travelagent-agent:test \
  python -m eval.record --briefs b01 b09 b10 b15 b21 b24 \
  --model qwen3:4b-instruct-2507-q4_K_M --base-url http://ollama:11434/v1
```

The container sits on the internal model network only, so it has no internet. Places is forced off by the harness. CI never replays recordings (it runs `make eval-ci`).

