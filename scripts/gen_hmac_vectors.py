#!/usr/bin/env python3
"""Generates contracts/test-vectors/hmac.json (shared by the Java and Python HMAC tests).

Stdlib only:  python3 scripts/gen_hmac_vectors.py
The secret below is a public TEST value, never used outside tests.
"""

import base64
import hashlib
import hmac
import json
from pathlib import Path

SECRET = "test-secret-test-secret-test-secret-000"
CASES = [
    ("POST with body", "POST", "/v1/plans", "1700000000", "2b1f6d0e-3c1a-4c55-9a52-0f6d8f1c7a01", '{"contract_version":"1.0","locale":"en"}'),
    ("GET with query", "GET", "/v1/plans/3f2a8e0c-6a43-4f6e-9a1d-0b7c2d9a1e55?x=1", "1700000100", "9c0a5b44-7d0e-4b0b-8a2c-5d4e3f2a1b00", ""),
    ("DELETE empty body", "DELETE", "/v1/plans/3f2a8e0c-6a43-4f6e-9a1d-0b7c2d9a1e55", "1700000200", "5e6f7a8b-1c2d-4e3f-9a4b-6c7d8e9f0a11", ""),
    ("POST answer", "POST", "/v1/plans/3f2a8e0c-6a43-4f6e-9a1d-0b7c2d9a1e55/answer", "1700000300", "7a8b9c0d-2e3f-4a5b-8c6d-1e2f3a4b5c66", '{"question_id":"7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f","choice_id":"middle"}'),
]


def build() -> list[dict]:
    out = []
    for name, method, path, ts, nonce, body in CASES:
        body_sha = hashlib.sha256(body.encode()).hexdigest()
        canonical = "\n".join([method, path, ts, nonce, body_sha])
        sig = base64.b64encode(hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).digest()).decode()
        out.append(
            {
                "name": name, "secret": SECRET, "method": method, "path": path, "timestamp": ts, "nonce": nonce,
                "body": body, "expected_body_sha256": body_sha, "expected_canonical": canonical, "expected_signature": sig,
            }
        )
    return out


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "contracts" / "test-vectors" / "hmac.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target}")
