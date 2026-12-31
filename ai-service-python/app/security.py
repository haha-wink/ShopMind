import hashlib
import hmac
import time
from collections.abc import Mapping

from app.config import Settings

MAX_SKEW_MILLIS = 5 * 60 * 1000


def sign(secret: str, timestamp: str, request_id: str, raw_body: bytes) -> str:
    """与 Java InternalAuthSigner 一致：hex(HMAC_SHA256(secret, timestamp + "\\n" + requestId + "\\n" + rawBody))。"""
    message = f"{timestamp}\n{request_id}\n".encode() + raw_body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signature(secret: str, timestamp: str, request_id: str, raw_body: bytes, signature: str) -> bool:
    if not secret or not timestamp or not request_id or not signature:
        return False
    expected = sign(secret, timestamp, request_id, raw_body)
    return hmac.compare_digest(expected, signature.strip().lower())


def check_internal_auth(settings: Settings, headers: Mapping[str, str], raw_body: bytes) -> tuple[bool, str]:
    """校验内部接口鉴权头，返回 (是否通过, 失败原因)。"""
    token = headers.get("x-internal-token") or ""
    if not token or not hmac.compare_digest(token.encode("utf-8"), settings.internal_api_token.encode("utf-8")):
        return False, "bad token"

    request_id = headers.get("x-request-id") or ""
    if not request_id:
        return False, "missing requestId"

    timestamp = headers.get("x-timestamp") or ""
    if not timestamp:
        return False, "missing timestamp"
    try:
        ts = int(timestamp)
    except ValueError:
        return False, "bad timestamp"
    if abs(int(time.time() * 1000) - ts) > MAX_SKEW_MILLIS:
        return False, "timestamp skew"

    signature = headers.get("x-signature") or ""
    if not verify_signature(settings.internal_hmac_secret, timestamp, request_id, raw_body, signature):
        return False, "bad signature"
    return True, ""
