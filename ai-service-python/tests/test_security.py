import time

from app.config import Settings
from app.security import check_internal_auth, sign, verify_signature

TOKEN = "test-internal-token"
SECRET = "test-hmac-secret"


def _settings() -> Settings:
    return Settings(internal_api_token=TOKEN, internal_hmac_secret=SECRET, llm_api_key="test")


def _headers(timestamp: str, request_id: str, raw: bytes, **overrides: str) -> dict[str, str]:
    headers = {
        "x-internal-token": TOKEN,
        "x-timestamp": timestamp,
        "x-request-id": request_id,
        "x-signature": sign(SECRET, timestamp, request_id, raw),
    }
    headers.update(overrides)
    return headers


def test_sign_is_deterministic_and_verifies():
    raw = b'{"a":1}'
    signature = sign(SECRET, "1700000000000", "req-1", raw)
    assert len(signature) == 64
    assert signature == sign(SECRET, "1700000000000", "req-1", raw)
    assert verify_signature(SECRET, "1700000000000", "req-1", raw, signature)
    assert not verify_signature(SECRET, "1700000000000", "req-1", b'{"a":2}', signature)
    assert not verify_signature(SECRET, "1700000000000", "req-2", raw, signature)


def test_check_internal_auth_passes_with_valid_headers():
    raw = b'{"requestId":"r1"}'
    timestamp = str(int(time.time() * 1000))
    ok, reason = check_internal_auth(_settings(), _headers(timestamp, "r1", raw), raw)
    assert ok, reason


def test_check_internal_auth_rejects_bad_token_or_signature():
    raw = b"{}"
    timestamp = str(int(time.time() * 1000))
    ok, reason = check_internal_auth(_settings(), _headers(timestamp, "r1", raw, **{"x-internal-token": "wrong"}), raw)
    assert not ok and reason == "bad token"

    ok, reason = check_internal_auth(_settings(), _headers(timestamp, "r1", raw, **{"x-signature": "0" * 64}), raw)
    assert not ok and reason == "bad signature"

    ok, reason = check_internal_auth(_settings(), _headers(timestamp, "r1", raw, **{"x-request-id": ""}), raw)
    assert not ok and reason == "missing requestId"


def test_check_internal_auth_rejects_stale_timestamp():
    raw = b"{}"
    stale = str(int(time.time() * 1000) - 10 * 60 * 1000)
    ok, reason = check_internal_auth(_settings(), _headers(stale, "r1", raw), raw)
    assert not ok and reason == "timestamp skew"

    ok, reason = check_internal_auth(_settings(), _headers("not-a-number", "r1", raw), raw)
    assert not ok and reason == "bad timestamp"
