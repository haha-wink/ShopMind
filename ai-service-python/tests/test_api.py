import json
import time
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.graph.builder import build_graph
from app.llm import LlmError
from app.main import create_app
from app.security import sign
from tests.test_graph import FakeLlm

TOKEN = "test-token"
SECRET = "test-secret"


def _build_client(llm: FakeLlm) -> tuple[TestClient, Settings]:
    settings = Settings(internal_api_token=TOKEN, internal_hmac_secret=SECRET, llm_api_key="test")
    graph = build_graph(llm, settings)
    app = create_app(settings=settings, graph=graph, telemetry=None, enable_telemetry=False)
    return TestClient(app), settings


def _payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "requestId": "req-1",
        "conversationId": "1001",
        "userId": "1",
        "message": "你好",
        "history": [],
        "options": {"replyMaxChars": 300, "maxSteps": 8, "degradeOnToolError": True},
    }
    payload.update(overrides)
    return payload


def _post_stream(
    client: TestClient,
    settings: Settings,
    payload: dict[str, Any],
    *,
    signature: str | None = None,
    token: str | None = None,
):
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    timestamp = str(int(time.time() * 1000))
    request_id = str(payload.get("requestId", ""))
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "X-Internal-Token": TOKEN if token is None else token,
        "X-Request-Id": request_id,
        "X-Timestamp": timestamp,
        "X-Signature": sign(SECRET, timestamp, request_id, raw) if signature is None else signature,
    }
    return client.post("/internal/v1/agent/stream", content=raw, headers=headers)


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in text.strip().split("\n\n"):
        event = "message"
        data: dict[str, Any] = {}
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:].strip())
        if data:
            frames.append((event, data))
    return frames


def test_healthz():
    client, _ = _build_client(FakeLlm(["ok"]))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "UP"
    assert client.get("/readyz").status_code == 200


def test_stream_returns_token_and_done_frames():
    client, settings = _build_client(FakeLlm(["你", "好", "！"]))
    response = _post_stream(client, settings, _payload())
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    frames = _parse_sse(response.text)
    events = [event for event, _ in frames]
    assert events == ["token", "token", "token", "done"]

    seqs = [data["seq"] for _, data in frames]
    assert seqs == [1, 2, 3, 4]
    assert "".join(data["delta"] for event, data in frames if event == "token") == "你好！"

    done = frames[-1][1]
    assert done["finishReason"] == "completed"
    assert done["usage"] == {"promptTokens": 10, "completionTokens": 3, "totalTokens": 13}
    assert "latencyMs" in done
    assert "conversationId" not in done
    assert "messageId" not in done


def test_stream_rejects_bad_signature_with_401():
    client, settings = _build_client(FakeLlm(["x"]))
    response = _post_stream(client, settings, _payload(), signature="0" * 64)
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_UNAUTHORIZED"


def test_stream_rejects_bad_token_with_401():
    client, settings = _build_client(FakeLlm(["x"]))
    response = _post_stream(client, settings, _payload(), token="wrong")
    assert response.status_code == 401


def test_stream_validates_payload_with_400():
    client, settings = _build_client(FakeLlm(["x"]))
    response = _post_stream(client, settings, _payload(message=""))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_FAILED"


def test_stream_degrades_on_upstream_error():
    client, settings = _build_client(FakeLlm([], error=LlmError("LLM_UPSTREAM_ERROR", "boom")))
    response = _post_stream(client, settings, _payload())
    assert response.status_code == 200
    frames = _parse_sse(response.text)
    assert frames[0][0] == "token"
    assert frames[-1][0] == "done"
    assert frames[-1][1]["finishReason"] == "degraded"


def test_stream_emits_error_on_quota_exhausted():
    client, settings = _build_client(FakeLlm([], error=LlmError("LLM_QUOTA_EXCEEDED", "quota")))
    response = _post_stream(client, settings, _payload())
    assert response.status_code == 200
    frames = _parse_sse(response.text)
    assert frames[-1][0] == "error"
    assert frames[-1][1]["code"] == "LLM_QUOTA_EXCEEDED"
    assert frames[-1][1]["retryable"] is False
    assert frames[-1][1]["requestId"] == "req-1"
    assert all(event != "done" for event, _ in frames)
