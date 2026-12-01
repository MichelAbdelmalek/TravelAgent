#!/usr/bin/env bash
# Prints a random secret to stdout (nothing is written to disk).
#   scripts/gen-secret.sh          -> 48 random bytes, base64 (AGENT_HMAC_SECRET)
#   scripts/gen-secret.sh hex      -> 32 random bytes, hex    (SEARXNG_SECRET)
set -euo pipefail
if [[ "${1:-}" == "hex" ]]; then
  openssl rand -hex 32
else
  openssl rand -base64 48
fi
