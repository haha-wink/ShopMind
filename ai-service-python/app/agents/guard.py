"""子 Agent 工具权限守卫：按白名单强校验并限制最大步数。"""

from __future__ import annotations

from typing import Any

from app.agents.contracts import SUB_AGENT_MAX_STEPS, TOOL_WHITELISTS
from app.tools import ToolClient, ToolError

# 工具客户端方法 → 逻辑工具名
TOOL_METHODS: dict[str, str] = {
    "search_products": "products.search",
    "list_product_categories": "products.categories",
    "list_orders": "orders.list",
    "get_order_detail": "orders.detail",
    "get_logistics": "orders.logistics",
    "list_active_activities": "activities.active",
    "quote_activity": "activities.quote",
}


class ToolPermissionDenied(ToolError):
    """子 Agent 越权调用不在白名单内的工具。"""

    def __init__(self, agent: str, tool: str) -> None:
        super().__init__("TOOL_FORBIDDEN", f"子 Agent {agent} 无权调用工具 {tool}")
        self.agent = agent
        self.tool = tool


class ScopedToolClient:
    """按子 Agent 白名单包装 ToolClient：越权调用直接拒绝，超过最大步数抛 AGENT_STEP_LIMIT。"""

    def __init__(self, inner: ToolClient, agent: str, *, max_steps: int | None = None) -> None:
        self._inner = inner
        self.agent = str(agent or "")
        self.allowed: frozenset[str] = TOOL_WHITELISTS.get(self.agent, frozenset())
        self.max_steps = (
            int(max_steps) if max_steps is not None else int(SUB_AGENT_MAX_STEPS.get(self.agent, 3))
        )
        self.steps = 0
        self.denied_tools: list[str] = []

    async def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        tool = TOOL_METHODS.get(method, method)
        if tool not in self.allowed:
            self.denied_tools.append(tool)
            raise ToolPermissionDenied(self.agent, tool)
        if self.steps >= self.max_steps:
            raise ToolError("AGENT_STEP_LIMIT", f"子 Agent {self.agent} 超过最大工具调用步数 {self.max_steps}")
        self.steps += 1
        return await getattr(self._inner, method)(*args, **kwargs)

    async def search_products(self, keyword: str, request_id: str, **kwargs: Any) -> list[dict[str, Any]]:
        return await self._call("search_products", keyword, request_id, **kwargs)

    async def list_product_categories(self, request_id: str, **kwargs: Any) -> list[str]:
        return await self._call("list_product_categories", request_id, **kwargs)

    async def list_orders(self, user_id: str, request_id: str, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        return await self._call("list_orders", user_id, request_id, **kwargs)

    async def get_order_detail(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        return await self._call("get_order_detail", order_no, user_id, request_id)

    async def get_logistics(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        return await self._call("get_logistics", order_no, user_id, request_id)

    async def list_active_activities(self, request_id: str, **kwargs: Any) -> dict[str, Any]:
        return await self._call("list_active_activities", request_id, **kwargs)

    async def quote_activity(self, amount: str, request_id: str, **kwargs: Any) -> dict[str, Any]:
        return await self._call("quote_activity", amount, request_id, **kwargs)
