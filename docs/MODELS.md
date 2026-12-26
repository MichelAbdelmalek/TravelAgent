# Models, hardware and probe

Moved from the README. Text is unchanged.

### Hardware guidance
- `qwen3:4b-instruct-2507-q4_K_M` (default, hybrid mode): about 3 GB, runs on CPU. `qwen3:14b` (agentic mode or richer text): about 10-12 GB VRAM or a host Ollama with Apple Metal; too slow on Docker CPU.
- Laptop: `LLM_MODEL_*=qwen3:8b`. Big GPU: `qwen3:32b` or `llama3.3:70b`.
- Models MUST support tool calling. Any OpenAI-compatible server (vLLM, LM Studio, llama.cpp server) works via `LLM_BASE_URL`.
- Models: Qwen3 is Apache-2.0. Llama 3.x uses the Llama Community License, which you must accept yourself.


## Model ladder and probe (hybrid, Docker CPU)

Hybrid mode needs a non-thinking model. Ladder, official Ollama library only: `qwen3:4b-instruct-2507-q4_K_M` (default), `phi4-mini`, `llama3.2:3b` (Llama licence, you must accept it), `granite3.3:2b`, then rule-based only (`LLM_ENRICH_STEPS=`). Test a candidate with `make probe-llm MODEL=<tag>` (add `PROBE_ARGS=--quick` for P1 only). It prints only pass/fail and numbers.

Measured on Docker CPU (Apple M2, Ollama 0.9.6):

| Tag | Result |
|---|---|
| `qwen3:4b-instruct-2507-q4_K_M` | P1 passes (3/3 clean JSON, `finish=stop`, 6 tokens, about 1 s). Generation about 9 tok/s. A summary takes about 5 s. `json_schema` response format works. |
| `qwen3:4b` (thinking) | Ignores `/no_think` and `think=false` on Ollama 0.9.6, so it spends its whole token budget on reasoning. Do not use it in hybrid mode. |

The other rungs are not measured yet.

`qwen3:14b` needs `LLM_REASONING_EFFORT=none` on Ollama 0.40.x: that version ignores `think=false` and `/no_think`, so the model spends all of `max_tokens` on reasoning and returns empty content (`finish_reason=length`). With the field set it returns clean JSON (`finish_reason=stop`). Measured 2026-12-03: 8.5 tok/s generation on an M2 with nothing else running.
