import logging
import time
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.config import Settings
from app.security import sign

logger = logging.getLogger(__name__)


class ToolError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


class ToolNotFound(ToolError):
    """查询目标不存在或不属于当前用户（统一 404，不暴露存在性）。"""

    def __init__(self, message: str = "未查到该订单") -> None:
        super().__init__("NOT_FOUND", message)


class ToolUnavailable(ToolError):
    """工具超时、5xx 或网络异常，按降级策略处理。"""

    def __init__(self, code: str = "TOOL_UNAVAILABLE", message: str = "工具服务暂不可用") -> None:
        super().__init__(code, message)


class ToolClient(Protocol):
    async def search_products(
        self,
        keyword: str,
        request_id: str,
        *,
        category: str | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]: ...
    async def list_product_categories(self, request_id: str) -> list[str]: ...

    async def list_orders(
        self,
        user_id: str,
        request_id: str,
        *,
        order_no: str | None = None,
        tracking_no: str | None = None,
        limit: int = 5,
    ) -> tuple[list[dict[str, Any]], int]: ...

    async def get_order_detail(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]: ...

    async def get_logistics(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]: ...

    async def list_active_activities(
        self,
        request_id: str,
        *,
        product_id: str | None = None,
        include_ended: bool = False,
    ) -> dict[str, Any]: ...

    async def quote_activity(
        self,
        amount: str,
        request_id: str,
        *,
        product_id: str | None = None,
    ) -> dict[str, Any]: ...


def catalog_url(settings: Settings) -> str:
    return f"{settings.effective_web_base_url}/products"


def product_url(settings: Settings, product_id: str) -> str:
    return f"{settings.effective_web_base_url}/products/{product_id}"


def order_url(settings: Settings, order_no: str) -> str:
    return f"{settings.effective_web_base_url}/orders/{order_no}"


class InternalToolClient:
    """调用 Java `/internal/v1/tools/**`，HMAC 签名，单次超时默认 3s。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.effective_tool_base_url,
            timeout=settings.tool_timeout_seconds,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search_products(
        self,
        keyword: str,
        request_id: str,
        *,
        category: str | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        data = await self._get(
            "/internal/v1/tools/products/search",
            {"keyword": keyword, "category": category, "limit": limit},
            request_id,
        )
        return _items(data)

    async def list_product_categories(self, request_id: str) -> list[str]:
        data = await self._get("/internal/v1/tools/products/categories", {}, request_id)
        items = data.get("items") if isinstance(data, dict) else []
        if not isinstance(items, list):
            return []
        return [str(item) for item in items if str(item).strip()]

    async def list_orders(
        self,
        user_id: str,
        request_id: str,
        *,
        order_no: str | None = None,
        tracking_no: str | None = None,
        limit: int = 5,
    ) -> tuple[list[dict[str, Any]], int]:
        data = await self._get(
            "/internal/v1/tools/orders",
            {
                "userId": user_id,
                "orderNo": order_no,
                "trackingNo": tracking_no,
                "limit": limit,
            },
            request_id,
        )
        items = _items(data)
        raw_total = data.get("total")
        if isinstance(raw_total, (int, float)):
            total = int(raw_total)
        else:
            total = len(items)
        return items, max(total, len(items))

    async def get_order_detail(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        return await self._get(
            f"/internal/v1/tools/orders/{quote(order_no, safe='')}",
            {"userId": user_id},
            request_id,
        )

    async def get_logistics(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        return await self._get(
            f"/internal/v1/tools/orders/{quote(order_no, safe='')}/logistics",
            {"userId": user_id},
            request_id,
        )

    async def list_active_activities(
        self,
        request_id: str,
        *,
        product_id: str | None = None,
        include_ended: bool = False,
    ) -> dict[str, Any]:
        return await self._get(
            "/internal/v1/tools/activities/active",
            {"productId": product_id, "includeEnded": "true" if include_ended else None},
            request_id,
        )

    async def quote_activity(
        self,
        amount: str,
        request_id: str,
        *,
        product_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._get(
            "/internal/v1/tools/activities/quote",
            {"amount": amount, "productId": product_id},
            request_id,
        )

    async def _get(self, path: str, params: dict[str, Any], request_id: str) -> dict[str, Any]:
        clean = {key: value for key, value in params.items() if value is not None and value != ""}
        headers = self._headers(request_id)
        try:
            response = await self._client.get(path, params=clean, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning("tool call timeout path=%s requestId=%s", path, request_id)
            raise ToolUnavailable("TOOL_TIMEOUT", "工具调用超时") from exc
        except httpx.HTTPError as exc:
            logger.warning("tool call network error path=%s requestId=%s: %s", path, request_id, exc)
            raise ToolUnavailable("TOOL_UNAVAILABLE", "工具服务不可用") from exc

        if response.status_code == 404:
            raise ToolNotFound()
        if response.status_code >= 500:
            raise ToolUnavailable("TOOL_UNAVAILABLE", f"工具服务异常（{response.status_code}）")

        try:
            payload = response.json()
        except ValueError as exc:
            raise ToolUnavailable("TOOL_UNAVAILABLE", "工具返回格式异常") from exc

        if response.status_code >= 400:
            code = str(payload.get("code") or "TOOL_BAD_REQUEST") if isinstance(payload, dict) else "TOOL_BAD_REQUEST"
            message = str(payload.get("message") or "工具请求失败") if isinstance(payload, dict) else "工具请求失败"
            raise ToolUnavailable(code, message)

        if not isinstance(payload, dict) or payload.get("code") != "OK":
            code = str(payload.get("code")) if isinstance(payload, dict) else "TOOL_UNAVAILABLE"
            message = str(payload.get("message") or "") if isinstance(payload, dict) else ""
            if code == "NOT_FOUND":
                raise ToolNotFound(message or "未查到该订单")
            raise ToolUnavailable(code, message or "工具服务返回异常")

        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def _headers(self, request_id: str) -> dict[str, str]:
        timestamp = str(int(time.time() * 1000))
        signature = sign(self._settings.internal_hmac_secret, timestamp, request_id, b"")
        return {
            "X-Internal-Token": self._settings.internal_api_token,
            "X-Request-Id": request_id,
            "X-Timestamp": timestamp,
            "X-Signature": signature,
        }


def _items(data: dict[str, Any]) -> list[dict[str, Any]]:
    items = data.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]
