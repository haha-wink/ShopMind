import json
import logging
import time
import uuid

import httpx

from app.config import Settings
from app.security import sign

logger = logging.getLogger(__name__)


class TelemetryClient:
    """向 Java 内部接口上报 llm_call_log / tool_call_log（失败只打日志，不影响主流程）。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.java_internal_base_url.rstrip("/"),
            timeout=3.0,
        )

    async def report_llm_call(self, item: dict) -> None:
        await self._post("/internal/v1/telemetry/llm-calls", {"items": [item]})

    async def report_tool_call(self, item: dict) -> None:
        await self._post("/internal/v1/telemetry/tool-calls", {"items": [item]})

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, body: dict) -> None:
        try:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_id = str(body.get("items", [{}])[0].get("requestId") or uuid.uuid4())
            timestamp = str(int(time.time() * 1000))
            signature = sign(self._settings.internal_hmac_secret, timestamp, request_id, raw)
            headers = {
                "Content-Type": "application/json",
                "X-Internal-Token": self._settings.internal_api_token,
                "X-Request-Id": request_id,
                "X-Timestamp": timestamp,
                "X-Signature": signature,
            }
            response = await self._client.post(path, content=raw, headers=headers)
            if response.status_code >= 400:
                logger.warning("telemetry post %s failed: status=%s body=%s", path, response.status_code,
                               response.text[:200])
        except Exception as exc:  # noqa: BLE001 - 上报失败不影响用户响应
            logger.warning("telemetry post %s error: %s", path, exc)
