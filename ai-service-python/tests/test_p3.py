from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.config import Settings
from app.graph.builder import build_graph
from app.graph.nodes import AgentNodes
from app.prompts import (
    ORDER_NOT_FOUND_REPLY,
    ORDER_TOOL_UNAVAILABLE_REPLY,
    PRODUCT_NOT_FOUND_REPLY,
    PRODUCT_TOOL_UNAVAILABLE_REPLY,
)
from app.tools import ToolNotFound, ToolUnavailable
from tests.test_graph import FakeLlm

SHANGHAI = timezone(timedelta(hours=8))
WEB_BASE = "http://web.test"


def _iso_days_ago(days: int, hour: int = 9) -> str:
    day = datetime.now(SHANGHAI).date() - timedelta(days=days)
    return f"{day.isoformat()}T{hour:02d}:10:00+08:00"


def _order(
    order_no: str,
    *,
    created_at: str,
    status: str = "SHIPPED",
    carrier: str = "中通快递",
    tracking_no: str = "ZT9876543210",
) -> dict[str, Any]:
    return {
        "orderId": "5002",
        "orderNo": order_no,
        "status": status,
        "totalAmount": "328.00",
        "payAmount": "328.00",
        "carrier": carrier,
        "trackingNo": tracking_no,
        "createdAt": created_at,
        "items": [
            {"productName": "无线蓝牙降噪耳机 X1", "skuName": "曜石黑", "quantity": 1, "unitPrice": "299.00"}
        ],
    }


EARPHONE_PRODUCT = {
    "productId": "1001",
    "productNo": "P1001",
    "name": "无线蓝牙降噪耳机 X1",
    "category": "数码配件",
    "brand": "ShopMind",
    "minPrice": "299.00",
    "maxPrice": "349.00",
    "mainImageUrl": "/images/products/x1.png",
    "inStock": True,
    "skus": [
        {"skuId": "2001", "name": "曜石黑", "price": "299.00", "availableStock": 120, "stockStatus": "IN_STOCK"},
        {"skuId": "2002", "name": "云朵白", "price": "299.00", "availableStock": 80, "stockStatus": "IN_STOCK"},
        {
            "skuId": "2003",
            "name": "旗舰版·曜石黑",
            "price": "349.00",
            "availableStock": 0,
            "stockStatus": "OUT_OF_STOCK",
        },
    ],
}


BAG_PRODUCT = {
    "productId": "1004",
    "productNo": "P1004",
    "name": "轻薄双肩包 15.6 英寸",
    "category": "箱包",
    "brand": "ShopMind",
    "minPrice": "129.00",
    "maxPrice": "129.00",
    "mainImageUrl": "/images/products/bag15.png",
    "inStock": True,
    "skus": [
        {"skuId": "2004", "name": "深空灰", "price": "129.00", "availableStock": 60, "stockStatus": "IN_STOCK"}
    ],
}


class FakeToolClient:
    def __init__(
        self,
        *,
        orders: list[dict[str, Any]] | None = None,
        products: list[dict[str, Any]] | None = None,
        traces: dict[str, list[dict[str, Any]]] | None = None,
        fail_with: Exception | None = None,
    ) -> None:
        self.orders = orders if orders is not None else []
        self.products = products if products is not None else []
        self.traces = traces or {}
        self.fail_with = fail_with
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def search_products(self, keyword: str, request_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
        self.calls.append(("search_products", {"keyword": keyword, "requestId": request_id}))
        if self.fail_with is not None:
            raise self.fail_with
        return [item for item in self.products if keyword in item.get("name", "")][:limit]

    async def list_product_categories(self, request_id: str) -> list[str]:
        self.calls.append(("list_product_categories", {"requestId": request_id}))
        return list(
            dict.fromkeys(str(item.get("category") or "") for item in self.products if item.get("category"))
        )

    async def list_orders(
        self,
        user_id: str,
        request_id: str,
        *,
        order_no: str | None = None,
        tracking_no: str | None = None,
        limit: int = 5,
    ) -> tuple[list[dict[str, Any]], int]:
        self.calls.append(
            (
                "list_orders",
                {
                    "userId": user_id,
                    "orderNo": order_no,
                    "trackingNo": tracking_no,
                    "limit": limit,
                    "requestId": request_id,
                },
            )
        )
        if self.fail_with is not None:
            raise self.fail_with
        items = list(self.orders)
        if order_no:
            items = [item for item in items if item.get("orderNo") == order_no]
        if tracking_no:
            items = [item for item in items if item.get("trackingNo") == tracking_no]
        if (order_no or tracking_no) and not items:
            raise ToolNotFound()
        return items[:limit], len(items)

    async def get_order_detail(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        self.calls.append(("get_order_detail", {"orderNo": order_no, "userId": user_id, "requestId": request_id}))
        if self.fail_with is not None:
            raise self.fail_with
        found = [item for item in self.orders if item.get("orderNo") == order_no]
        if not found:
            raise ToolNotFound()
        order = found[0]
        traces = self.traces.get(order_no) or []
        latest = traces[0] if traces else None
        return {
            "order": order,
            "logisticsSummary": {
                "carrier": order.get("carrier"),
                "trackingNo": order.get("trackingNo"),
                "latestTrace": latest,
                "latestStatus": latest.get("status") if latest else None,
            },
        }

    async def get_logistics(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        self.calls.append(("get_logistics", {"orderNo": order_no, "userId": user_id, "requestId": request_id}))
        if self.fail_with is not None:
            raise self.fail_with
        if not [item for item in self.orders if item.get("orderNo") == order_no]:
            raise ToolNotFound()
        order = [item for item in self.orders if item.get("orderNo") == order_no][0]
        return {
            "orderNo": order_no,
            "orderStatus": order.get("status"),
            "carrier": order.get("carrier"),
            "trackingNo": order.get("trackingNo"),
            "traces": self.traces.get(order_no) or [],
        }


def _default_orders() -> list[dict[str, Any]]:
    return [
        _order("SM202612300003", created_at=_iso_days_ago(0, 8), status="PAID", carrier=None, tracking_no=None),
        _order("SM202612290002", created_at=_iso_days_ago(1, 9), status="SHIPPED"),
        _order(
            "SM202612200001",
            created_at=_iso_days_ago(10, 10),
            status="DELIVERED",
            carrier="顺丰速运",
            tracking_no="SF1234567890",
        ),
    ]


def _default_traces() -> dict[str, list[dict[str, Any]]]:
    return {
        "SM202612290002": [
            {
                "traceTime": _iso_days_ago(0, 6).replace(":10:00", ":50:00"),
                "status": "IN_TRANSIT",
                "description": "快件已到达【杭州转运中心】",
                "location": "杭州",
            },
            {
                "traceTime": _iso_days_ago(1, 19),
                "status": "PICKED_UP",
                "description": "中通快递已揽收",
                "location": "杭州",
            },
        ],
        "SM202612200001": [
            {
                "traceTime": _iso_days_ago(8, 11).replace(":10:00", ":05:00"),
                "status": "SIGNED",
                "description": "您的快件已签收，签收人：本人",
                "location": "杭州",
            }
        ],
    }


async def _run_graph(
    llm: FakeLlm,
    tool_client: FakeToolClient | None,
    message: str,
    *,
    history: list[dict[str, str]] | None = None,
    reply_max_chars: int = 300,
    memory: Any | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = Settings(llm_api_key="test", reply_max_chars=300, web_base_url=WEB_BASE)
    graph = build_graph(llm, settings, tool_client=tool_client, memory=memory)
    initial: dict[str, Any] = {
        "request_id": "req-p3",
        "conversation_id": "1001",
        "user_id": "1",
        "user_message": message,
        "history": history or [],
        "options": {"reply_max_chars": reply_max_chars, "max_steps": 8, "degrade_on_tool_error": True},
        "tool_calls": [],
        "degrade_reasons": [],
    }
    events: list[dict[str, Any]] = []
    final: dict[str, Any] = {}
    async for mode, chunk in graph.astream(initial, stream_mode=["custom", "values"]):
        if mode == "custom":
            events.append(chunk)
        else:
            final = chunk
    return events, final


def _answer(events: list[dict[str, Any]]) -> str:
    return "".join(event["delta"] for event in events if event["type"] == "token")


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("我昨天下的订单到哪了", {"timeRef": "昨天"}),
        ("订单 SM202612200001 到哪了", {"orderNo": "SM202612200001"}),
        ("快递单号 ZT9876543210", {"trackingNo": "ZT9876543210"}),
        ("耳机有哪些颜色", {"productKeyword": "耳机"}),
        ("推荐衣服穿搭", {"productKeyword": "服饰"}),
        ("想看机械键盘", {"productKeyword": "机械键盘"}),
    ],
)
def test_rule_slot_extraction(message: str, expected: dict[str, str]):
    slots = AgentNodes._extract_slots(message, {})
    for key, value in expected.items():
        assert slots.get(key) == value


async def test_yesterday_order_queries_latest_order_and_emits_link():
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["你昨天下的订单 SM202612290002 已由中通快递揽收，最新轨迹：快件已到达【杭州转运中心】。"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"昨天订单物流","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "我昨天下的订单到哪了")

    answer = _answer(events)
    assert "SM202612290002" in answer
    assert "杭州转运中心" in answer
    assert f"{WEB_BASE}/orders/SM202612290002" in answer
    assert final["finish_reason"] == "completed"
    assert final["order_result"]["status"] == "found"
    assert final["order_result"]["orderNo"] == "SM202612290002"
    assert any(event.get("type") == "tool_status" and event.get("status") == "running" for event in events)
    assert any(event.get("type") == "tool_status" and event.get("status") == "success" for event in events)
    assert final["tool_calls"] and all(item["status"] == "SUCCESS" for item in final["tool_calls"])
    system_prompt = llm.messages[0]["content"]
    assert "【业务工具结果】" in system_prompt
    assert "杭州转运中心" in system_prompt
    assert f"{WEB_BASE}/orders/SM202612290002" in system_prompt


async def test_total_order_count_query_returns_all_orders_not_only_latest():
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["您目前总共有 3 个订单：SM202612300003（已支付待发货）、SM202612290002（已发货运输中）、"
         "SM202612200001（已签收）。"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"订单总数","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "我总共有几个订单？")

    list_calls = [args for name, args in tools.calls if name == "list_orders"]
    assert list_calls and list_calls[0]["limit"] == 10
    assert final["order_result"]["status"] == "list"
    assert final["order_result"]["total"] == 3
    assert [order["orderNo"] for order in final["order_result"]["orders"]] == [
        "SM202612300003",
        "SM202612290002",
        "SM202612200001",
    ]
    answer = _answer(events)
    assert "3 个订单" in answer
    assert len(answer) <= 300
    for order_no in ("SM202612300003", "SM202612290002", "SM202612200001"):
        assert order_no in answer
        assert f"{WEB_BASE}/orders/{order_no}" in answer
    assert final["finish_reason"] == "completed"
    assert llm.compose_calls == 0
    assert any(item["toolName"] == "orders.list" for item in final["tool_calls"])


async def test_order_list_query_ignores_stale_llm_slots_from_history():
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["不应该出现"],
        route_response=(
            '{"route":"order","confidence":0.9,"rewritten_query":"订单列表",'
            '"slots":{"orderNo":"SM202612290002","trackingNo":"ZT9876543210","timeRef":"昨天"}}'
        ),
    )
    events, final = await _run_graph(llm, tools, "我的订单有哪些？")

    assert not any(name in ("get_order_detail", "get_logistics") for name, _ in tools.calls)
    list_calls = [args for name, args in tools.calls if name == "list_orders"]
    assert list_calls and list_calls[0]["orderNo"] is None and list_calls[0]["trackingNo"] is None
    assert final["order_result"]["status"] == "list"
    assert final["order_result"]["total"] == 3
    answer = _answer(events)
    assert "3 个订单" in answer
    for order_no in ("SM202612300003", "SM202612290002", "SM202612200001"):
        assert order_no in answer


async def test_order_by_order_no_returns_delivered_and_link():
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["订单 SM202612200001 已签收～"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"订单状态","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "订单 SM202612200001 到哪了")

    answer = _answer(events)
    assert "已签收" in answer
    assert f"{WEB_BASE}/orders/SM202612200001" in answer
    assert final["order_result"]["status"] == "found"
    assert final["order_result"]["order"]["status"] == "DELIVERED"
    assert final["finish_reason"] == "completed"
    system_prompt = llm.messages[0]["content"]
    assert "已签收" in system_prompt


async def test_tracking_no_finds_same_order_and_traces():
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["快递单号 ZT9876543210 对应订单 SM202612290002，快件已到达【杭州转运中心】。"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"快递单号轨迹","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "帮我查下快递单号 ZT9876543210")

    list_calls = [args for name, args in tools.calls if name == "list_orders"]
    assert list_calls and list_calls[0]["trackingNo"] == "ZT9876543210"
    assert final["order_result"]["status"] == "found"
    assert final["order_result"]["orderNo"] == "SM202612290002"
    traces = final["order_result"]["logistics"]["traces"]
    assert traces and "杭州转运中心" in traces[0]["description"]
    assert f"{WEB_BASE}/orders/SM202612290002" in _answer(events)


@pytest.mark.parametrize(
    "message",
    ["订单 SM999999999999 到哪了", "帮我查下快递单号 ZT0000000000"],
)
async def test_unknown_or_other_users_order_returns_unified_not_found(message: str):
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["不应该出现"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"订单查询","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, message)

    assert _answer(events) == ORDER_NOT_FOUND_REPLY
    assert "未查到该订单" in _answer(events)
    assert final["finish_reason"] == "completed"
    assert final["order_result"]["status"] == "not_found"
    assert llm.compose_calls == 0
    assert f"{WEB_BASE}/orders/" not in _answer(events)


async def test_earphone_colors_returns_three_sku_cards_with_stock_and_link():
    tools = FakeToolClient(products=[EARPHONE_PRODUCT])
    llm = FakeLlm(
        ["耳机 X1 有曜石黑、云朵白和旗舰版·曜石黑 3 种颜色，其中旗舰版目前缺货哦～"],
        route_response='{"route":"knowledge","confidence":0.85,"rewritten_query":"耳机颜色","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "耳机有哪些颜色")

    card_events = [event for event in events if event.get("type") == "product_card"]
    assert len(card_events) == 1
    cards = card_events[0]["products"]
    assert len(cards) == 1  # 同一商品只生成一张卡片，SKU 聚合在 skus 中
    card = cards[0]
    assert card["productId"] == "1001"
    assert card["productUrl"] == f"{WEB_BASE}/products/1001"
    assert card["minPrice"] == "299.00" and card["maxPrice"] == "349.00"
    assert [sku["skuName"] for sku in card["skus"]] == ["曜石黑", "云朵白", "旗舰版·曜石黑"]
    assert [sku["stockStatus"] for sku in card["skus"]] == ["IN_STOCK", "IN_STOCK", "OUT_OF_STOCK"]

    answer = _answer(events)
    assert "缺货" in answer
    assert f"{WEB_BASE}/products/1001" in answer
    assert final["finish_reason"] == "completed"
    assert final["product_result"]["status"] == "found"
    assert final["product_cards"] == cards
    assert final["tool_calls"][0]["toolName"] == "products.search"
    system_prompt = llm.messages[0]["content"]
    assert "旗舰版" in system_prompt and "缺货" in system_prompt
    assert f"{WEB_BASE}/products/1001" in system_prompt


async def test_product_no_match_returns_honest_reply_without_cards():
    tools = FakeToolClient(products=[])
    llm = FakeLlm(
        ["不应该出现"],
        route_response='{"route":"product","confidence":0.9,"rewritten_query":"耳机","slots":{"productKeyword":"耳机"}}',
    )
    events, final = await _run_graph(llm, tools, "耳机有哪些颜色")

    assert _answer(events) == PRODUCT_NOT_FOUND_REPLY
    assert not [event for event in events if event.get("type") == "product_card"]
    assert final["finish_reason"] == "completed"
    assert final["product_result"]["status"] == "empty"
    assert llm.compose_calls == 0


async def test_order_tool_timeout_degrades_without_llm_fabrication():
    tools = FakeToolClient(
        orders=_default_orders(),
        traces=_default_traces(),
        fail_with=ToolUnavailable("TOOL_TIMEOUT", "工具调用超时"),
    )
    llm = FakeLlm(
        ["不应该出现"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"订单","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "订单 SM202612200001 到哪了")

    answer = _answer(events)
    assert answer.startswith(ORDER_TOOL_UNAVAILABLE_REPLY)
    assert f"{WEB_BASE}/orders/SM202612200001" in answer
    assert final["finish_reason"] == "degraded"
    assert final["degraded"] is True
    assert "tool_unavailable" in final["degrade_reasons"]
    assert llm.compose_calls == 0
    assert any(event.get("type") == "tool_status" and event.get("status") == "failed" for event in events)
    assert any(item["status"] == "FAILED" and item["errorCode"] == "TOOL_TIMEOUT" for item in final["tool_calls"])


async def test_product_tool_unavailable_degrades_without_cards():
    tools = FakeToolClient(products=[EARPHONE_PRODUCT], fail_with=ToolUnavailable("TOOL_UNAVAILABLE", "boom"))
    llm = FakeLlm(
        ["不应该出现"],
        route_response='{"route":"product","confidence":0.9,"rewritten_query":"耳机","slots":{"productKeyword":"耳机"}}',
    )
    events, final = await _run_graph(llm, tools, "耳机有哪些颜色")

    assert _answer(events) == PRODUCT_TOOL_UNAVAILABLE_REPLY
    assert not [event for event in events if event.get("type") == "product_card"]
    assert final["finish_reason"] == "degraded"
    assert any(event.get("type") == "tool_status" and event.get("status") == "failed" for event in events)
    assert llm.compose_calls == 0


class _MemoryPreferenceStub:
    enabled = True

    async def load_short(self, conversation_id: str, user_id: str):
        return None

    def parse_command(self, message: str):
        return None

    def judge(self, message: str):
        return SimpleNamespace(need_long_term=True, query=message, to_state=lambda: {"needLongTerm": True})

    async def recall(self, user_id: str, query: str):
        return [
            SimpleNamespace(
                to_state=lambda: {
                    "content": "我喜欢蓝牙耳机",
                    "createdAt": "2026-12-30T10:00:00+08:00",
                }
            )
        ]


async def test_recommend_no_match_lists_available_categories_and_catalog_link():
    tools = FakeToolClient(products=[EARPHONE_PRODUCT, BAG_PRODUCT])
    llm = FakeLlm(
        ["不应该出现"],
        route_response='{"route":"recommend","confidence":0.9,"rewritten_query":"","slots":{"productKeyword":"宠物用品"}}',
    )
    events, final = await _run_graph(llm, tools, "帮我推荐宠物用品")

    answer = _answer(events)
    assert "宠物用品" in answer
    assert "暂时没有" in answer
    assert "数码配件" in answer and "箱包" in answer
    assert f"查看全部商品：{WEB_BASE}/products" in answer
    assert "正在接入" not in answer
    assert not [event for event in events if event.get("type") == "product_card"]
    assert final["product_result"]["status"] == "no_match"
    assert final["product_result"]["catalogUrl"] == f"{WEB_BASE}/products"
    assert final["finish_reason"] == "completed"
    assert llm.compose_calls == 0
    keywords_called = [args["keyword"] for name, args in tools.calls if name == "search_products"]
    assert keywords_called == ["宠物用品", ""]


async def test_recommend_with_keyword_returns_grouped_cards_and_catalog_link():
    tools = FakeToolClient(products=[BAG_PRODUCT])
    llm = FakeLlm(
        ["这款轻薄双肩包很适合通勤，独立电脑仓很实用～"],
        route_response='{"route":"recommend","confidence":0.92,"rewritten_query":"推荐双肩包","slots":{"productKeyword":"双肩包"}}',
    )
    events, final = await _run_graph(llm, tools, "推荐一款通勤双肩包")

    cards = final["product_cards"]
    assert len(cards) == 1 and cards[0]["productId"] == "1004"
    assert cards[0]["productUrl"] == f"{WEB_BASE}/products/1004"
    assert cards[0]["skus"][0]["skuName"] == "深空灰"
    assert cards[0]["skus"][0]["price"] == "129.00"
    assert any(event.get("type") == "product_card" for event in events)
    answer = _answer(events)
    assert f"查看全部商品：{WEB_BASE}/products" in answer
    assert final["product_result"]["status"] == "found"
    assert final["product_result"]["mode"] == "recommend"
    assert final["product_result"]["catalogUrl"] == f"{WEB_BASE}/products"
    assert final["finish_reason"] == "completed"
    assert llm.compose_calls == 1


async def test_recommend_without_keyword_lists_available_products_as_cards():
    tools = FakeToolClient(products=[EARPHONE_PRODUCT])
    llm = FakeLlm(
        ["可以先看看这款无线蓝牙降噪耳机 X1，日常听歌很合适～"],
        route_response='{"route":"recommend","confidence":0.9,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "有什么推荐的吗？")

    cards = final["product_cards"]
    assert len(cards) == 1 and cards[0]["productId"] == "1001"
    assert len(cards[0]["skus"]) == 3
    assert any(event.get("type") == "product_card" for event in events)
    assert final["product_result"]["status"] == "found"
    assert final["product_result"]["keyword"] == "在售商品"
    called = [args["keyword"] for name, args in tools.calls if name == "search_products"]
    assert called == [""]
    assert f"查看全部商品：{WEB_BASE}/products" in _answer(events)
    assert llm.compose_calls == 1


async def test_recommend_strips_model_generated_links_and_keeps_only_catalog_link():
    tools = FakeToolClient(products=[BAG_PRODUCT])
    llm = FakeLlm(
        ["推荐这款轻薄双肩包，更多款式见 [全部服饰](https://shopmind.example/fake) 或 https://evil.example/x"],
        route_response='{"route":"recommend","confidence":0.92,"rewritten_query":"推荐双肩包","slots":{"productKeyword":"双肩包"}}',
    )
    events, final = await _run_graph(llm, tools, "推荐一款通勤双肩包")

    answer = _answer(events)
    assert "shopmind.example" not in answer
    assert "evil.example" not in answer
    assert "全部服饰" in answer
    assert f"查看全部商品：{WEB_BASE}/products" in answer
    assert final["finish_reason"] == "completed"


async def test_recommend_uses_long_term_preference_to_search_products():
    tools = FakeToolClient(products=[EARPHONE_PRODUCT])
    llm = FakeLlm(
        ["记得你喜欢蓝牙耳机，推荐这款无线蓝牙降噪耳机 X1～"],
        route_response='{"route":"recommend","confidence":0.9,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "根据我的喜好帮我推荐", memory=_MemoryPreferenceStub())

    called = [args["keyword"] for name, args in tools.calls if name == "search_products"]
    assert called == ["耳机"]
    assert final["product_result"]["status"] == "found"
    assert final["product_result"]["keyword"] == "耳机"
    assert final["product_cards"] and final["product_cards"][0]["productId"] == "1001"
    assert len(final["product_cards"]) == 1
    assert f"查看全部商品：{WEB_BASE}/products" in _answer(events)


async def test_order_answer_with_policy_keywords_is_not_refused_by_output_guard():
    tools = FakeToolClient(orders=_default_orders(), traces=_default_traces())
    llm = FakeLlm(
        ["订单 SM202612200001 已签收，已发货并完成配送。"],
        route_response='{"route":"order","confidence":0.95,"rewritten_query":"订单","slots":{}}',
    )
    events, final = await _run_graph(llm, tools, "订单 SM202612200001 到哪了")

    assert "已签收" in _answer(events)
    assert final["finish_reason"] == "completed"
    assert final["output_guard"]["reason"] is None
