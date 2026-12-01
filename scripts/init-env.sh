#!/usr/bin/env bash
# Creates .env from .env.example and fills the two required secrets with random values
# generated INSIDE a throwaway Docker container (no openssl/python needed on the host).
# Secret values are written only to .env (git-ignored, chmod 600) and never printed.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  echo ".env already exists; leaving it unchanged (delete it to regenerate)." >&2
  exit 0
fi

PY_IMAGE="${PY_IMAGE:-python:3.12.8-slim-bookworm}"
gen() { docker run --rm --network none "$PY_IMAGE" python -c "import secrets,sys; print(secrets.token_hex(int(sys.argv[1])))" "$1"; }

umask 077
hmac="$(gen 48)"
searx="$(gen 32)"
awk -v h="$hmac" -v s="$searx" '
  /^AGENT_HMAC_SECRET=/ { print "AGENT_HMAC_SECRET=" h; next }
  /^SEARXNG_SECRET=/    { print "SEARXNG_SECRET=" s; next }
  { print }
' .env.example > .env
chmod 600 .env
echo "Created .env with fresh secrets. Add optional AMADEUS_* / GOOGLE_PLACES_API_KEY values if you have them."
