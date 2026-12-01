#!/usr/bin/env bash
# Pulls the configured LLM models into Ollama. Runs inside the `ollama-init` one-shot container
# (same image as `ollama`, OLLAMA_HOST points at the ollama service) and can also be run by hand:
#   OLLAMA_HOST=http://localhost:11434 LLM_MODEL_PLANNER=qwen3:4b-instruct-2507-q4_K_M ... scripts/pull-models.sh
set -euo pipefail

: "${LLM_MODEL_PLANNER:?LLM_MODEL_PLANNER is required}"
: "${LLM_MODEL_SPECIALIST:?LLM_MODEL_SPECIALIST is required}"
: "${LLM_MODEL_SYNTH:?LLM_MODEL_SYNTH is required}"

# Basic sanity check: model names are [A-Za-z0-9._:/-] only (they are passed to a CLI).
validate() {
  if [[ ! "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$ ]]; then
    echo "Refusing to pull model with unexpected characters: '$1'" >&2
    exit 2
  fi
}

# Unique list (planner, specialist and synthesizer are often the same model).
declare -A seen=()
models=()
for m in "$LLM_MODEL_PLANNER" "$LLM_MODEL_SPECIALIST" "$LLM_MODEL_SYNTH"; do
  validate "$m"
  if [[ -z "${seen[$m]:-}" ]]; then
    seen[$m]=1
    models+=("$m")
  fi
done

echo "Models to pull (${#models[@]}): ${models[*]}"
for m in "${models[@]}"; do
  echo "Pulling $m ..."
  for attempt in 1 2 3; do
    if ollama pull "$m"; then
      break
    fi
    if [[ "$attempt" == "3" ]]; then
      echo "Failed to pull $m after 3 attempts" >&2
      exit 1
    fi
    echo "Retrying in 10s (attempt $attempt failed)..." >&2
    sleep 10
  done
done

echo "Installed models:"
ollama list
