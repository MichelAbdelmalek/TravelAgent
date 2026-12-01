#!/usr/bin/env bash
# Verifies that required variables are set in .env (never prints values).
set -euo pipefail
ENV_FILE="${1:-.env}"
[[ -f "$ENV_FILE" ]] || { echo "$ENV_FILE not found. Run: cp .env.example .env" >&2; exit 1; }

get() { { grep -E "^$1=" "$ENV_FILE" || true; } | tail -n1 | cut -d= -f2- | sed -E 's/[[:space:]]+#.*$//; s/[[:space:]]+$//'; }

missing=0
for var in AGENT_HMAC_SECRET SEARXNG_SECRET; do
  val="$(get "$var")"
  if [[ -z "$val" || "$val" == change-me* ]]; then
    echo "MISSING or placeholder: $var" >&2
    missing=1
  fi
done
secret="$(get AGENT_HMAC_SECRET)"
if [[ -n "$secret" && ${#secret} -lt 32 ]]; then
  echo "AGENT_HMAC_SECRET must be at least 32 characters" >&2
  missing=1
fi
[[ "$missing" == 0 ]] && echo "Environment looks OK." || exit 1
