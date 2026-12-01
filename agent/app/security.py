"""HMAC request verification (see contracts/openapi.yaml)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time

from fastapi import Request

from app.errors import ApiError

logger = logging.getLogger(__name__)


def canonical_string(method: str, path_qs: str, ts: str, nonce: str, body: bytes) -> str:
    return "\n".join([method.upper(), path_qs, ts, nonce, hashlib.sha256(body).hexdigest()])


def sign(secret: str, canonical: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def _reject(reason: str) -> ApiError:
    logger.warning("hmac_rejected", extra={"event": "hmac_rejected", "reason": reason})
    return ApiError(401, "UNAUTHORIZED", "Unauthorized")


def path_and_query(request: Request) -> str:
    raw_path = request.scope.get("raw_path")
    path = raw_path.decode("latin-1") if isinstance(raw_path, bytes | bytearray) else request.url.path
    path = path.split("?", 1)[0]  # some ASGI servers include the query in raw_path
    qs = request.scope.get("query_string", b"").decode("latin-1")
    return f"{path}?{qs}" if qs else path


async def verify_hmac(request: Request) -> None:
    settings = request.app.state.settings
    nonce_cache = request.app.state.nonce_cache
    h = request.headers
    key_id, ts, nonce, signature = (
        h.get("x-ta-key-id"),
        h.get("x-ta-timestamp"),
        h.get("x-ta-nonce"),
        h.get("x-ta-signature"),
    )
    if not (key_id and ts and nonce and signature):
        raise _reject("missing")
    try:
        ts_int = int(ts)
    except ValueError:
        raise _reject("missing") from None
    if abs(time.time() - ts_int) > settings.hmac_max_skew_seconds:
        raise _reject("skew")
    if len(nonce) > 64:
        raise _reject("bad_sig")
    if not hmac.compare_digest(key_id.encode(), settings.agent_hmac_key_id.encode()):
        raise _reject("bad_sig")

    body = await request.body()
    canonical = canonical_string(request.method, path_and_query(request), ts, nonce, body)
    secrets = [settings.agent_hmac_secret.get_secret_value()]
    if settings.agent_hmac_secret_previous is not None:
        secrets.append(settings.agent_hmac_secret_previous.get_secret_value())
    ok = False
    for secret in secrets:  # evaluate all to keep timing uniform
        ok = hmac.compare_digest(sign(secret, canonical).encode(), signature.encode()) or ok
    if not ok:
        raise _reject("bad_sig")
    if nonce in nonce_cache:
        raise _reject("replay")
    nonce_cache[nonce] = True
