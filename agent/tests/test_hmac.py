import base64
import hashlib
import hmac
import time

from app.security import canonical_string, sign

from .conftest import SECRET, signed_headers

BODY = b'{"a":1}'


def test_canonical_and_signature_independent_computation():
    canonical = canonical_string("post", "/v1/plans", "1700000000", "n-1", BODY)
    assert canonical == "\n".join(["POST", "/v1/plans", "1700000000", "n-1", hashlib.sha256(BODY).hexdigest()])
    expected = base64.b64encode(hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).digest()).decode()
    assert sign(SECRET, canonical) == expected


def test_empty_body_hashes_empty_string():
    c = canonical_string("GET", "/v1/capabilities", "1", "n", b"")
    assert c.endswith("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")


def test_missing_headers_rejected(api):
    assert api.c.get("/v1/capabilities").status_code == 401


def test_valid_signature_accepted(api):
    assert api.request("GET", "/v1/capabilities").status_code == 200


def test_skew_rejected(api):
    r = api.request("GET", "/v1/capabilities", ts=int(time.time()) - 10_000)
    assert r.status_code == 401


def test_replayed_nonce_rejected(api):
    h = signed_headers("GET", "/v1/capabilities", nonce="fixed-nonce-1")
    assert api.c.get("/v1/capabilities", headers=h).status_code == 200
    assert api.c.get("/v1/capabilities", headers=h).status_code == 401


def test_tampered_body_rejected(api, plan_request_json):
    body = b'{"x": 1}'
    h = signed_headers("POST", "/v1/plans", body)
    r = api.c.post("/v1/plans", content=b'{"x": 2}', headers={**h, "Content-Type": "application/json"})
    assert r.status_code == 401


def test_wrong_secret_rejected(api):
    assert api.request("GET", "/v1/capabilities", secret="x" * 40).status_code == 401


def test_previous_secret_accepted_for_rotation(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    from .conftest import ImmediateOrchestrator, SignedClient

    old = "old-secret-old-secret-old-secret-0000"
    from pydantic import SecretStr

    s = settings.model_copy(update={"agent_hmac_secret_previous": SecretStr(old)})
    app = create_app(s, orchestrator_factory=lambda svc: ImmediateOrchestrator(svc))
    with TestClient(app) as c:
        sc = SignedClient(c, app)
        assert sc.request("GET", "/v1/capabilities", secret=old).status_code == 200
