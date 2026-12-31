from typing import Any

import pytest

from app.config import Settings
from app.graph.builder import build_graph
from app.graph.nodes import AgentNodes
from app.prompts import ACTIVITY_EMPTY_REPLY, ACTIVITY_TOOL_UNAVAILABLE_REPLY
from app.tools import ToolUnavailable
from tests.test_graph import FakeLlm

WEB_BASE = "http://web.test"
ROUTE_KNOWLEDGE = '{"route":"knowledge","confidence":0.9,"rewritten_query":"活动","slots":{}}'
ROUTE_PRODUCT = '{"route":"product","confidence":0.9,"rewritten_query":"耳机优惠","slots":{}}'
ROUTE_ACTIVITY = '{"route":"activity","confidence":0.9,"rewritten_query":"活动","slots":{}}'
ROUTE_CHITCHAT = '{"route":"chitchat","confidence":0.99,"rewritten_query":"你好","slots":{}}'


def _activity(
    no: str,
    title: str,
    type_: str,
    *,
    scope: str = "ALL",
    product_ids: list[str] | None = None,
    rule: dict[str, Any] | None = None,
    end_at: str = "2026-12-31T23:59:59+08:00",
) -> dict[str, Any]:
    return {
        "activityId": no,
        "activityNo": no,
        "title": title,
        "type": type_,
        "scope": scope,
        "status": "ACTIVE",
        "startAt": "2026-12-01T00:00:00+08:00",
        "endAt": end_at,
        "version": 1,
        "source": "MARKDOWN",
        "sourceUrl": f"content/activities/{no}.md",
        "description": f"{title}规则说明",
        "productIds": product_ids or [],
        "rule": rule or {},
    }


ACTIVE_ACTIVITIES = [
    _activity(
        "ACT-0001",
        "冬季满减活动",
        "FULL_REDUCTION",
        rule={"ruleType": "FULL_REDUCTION", "thresholdAmount": "199.00", "discountAmount": "30.00"},
    ),
    _activity(
        "ACT-0002",
        "全场满额包邮",
        "FREE_SHIPPING",
        rule={"ruleType": "FREE_SHIPPING", "thresholdAmount": "99.00", "shippingFee": "8.00"},
    ),
    _activity(
        "ACT-0003",
        "耳机限时折扣",
        "LIMITED_DISCOUNT",
        scope="PRODUCT",
        product_ids=["1001"],
        rule={"ruleType": "LIMITED_DISCOUNT", "discountRate": "0.85", "maxDiscount": "50.00"},
    ),
]

ENDED_ACTIVITIES = [
    _activity(
        "ACT-0004",
        "双十二满减活动",
        "FULL_REDUCTION",
        end_at="2026-12-15T23:59:59+08:00",
        rule={"ruleType": "FULL_REDUCTION", "thresholdAmount": "99.00", "discountAmount": "10.00"},
    )
]

EARPHONE_PRODUCT = {
    "productId": "1001",
    "name": "无线蓝牙降噪耳机 X1",
}


class FakeActivityToolClient:
    def __init__(
        self,
        *,
        activities: list[dict[str, Any]] | None = None,
        recent_ended: list[dict[str, Any]] | None = None,
        products: list[dict[str, Any]] | None = None,
        quote: dict[str, Any] | None = None,
        fail_with: Exception | None = None,
    ) -> None:
        self.activities = activities if activities is not None else list(ACTIVE_ACTIVITIES)
        self.recent_ended = recent_ended or []
        self.products = products or []
        self.quote = quote
        self.fail_with = fail_with
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def search_products(self, keyword: str, request_id: str, *, limit: int = 5) -> list[dict[str, Any]]:
        self.calls.append(("search_products", {"keyword": keyword, "limit": limit, "requestId": request_id}))
        if self.fail_with is not None:
            raise self.fail_with
        return [item for item in self.products if keyword in item.get("name", "")][:limit]

    async def list_active_activities(
        self,
        request_id: str,
        *,
        product_id: str | None = None,
        include_ended: bool = False,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "list_active_activities",
                {"productId": product_id, "includeEnded": include_ended, "requestId": request_id},
            )
        )
        if self.fail_with is not None:
            raise self.fail_with
        items = [
            item
            for item in self.activities
            if product_id is None
            or item.get("scope") == "ALL"
            or product_id in (item.get("productIds") or [])
        ]
        data: dict[str, Any] = {"serverTime": "2026-12-30T20:00:00+08:00", "items": items}
        if include_ended:
            data["recentEnded"] = list(self.recent_ended)
        return data

    async def quote_activity(self, amount: str, request_id: str, *, product_id: str | None = None) -> dict[str, Any]:
        self.calls.append(
            ("quote_activity", {"amount": amount, "productId": product_id, "requestId": request_id})
        )
        if self.fail_with is not None:
            raise self.fail_with
        if self.quote is not None:
            return self.quote
        return {
            "serverTime": "2026-12-30T20:00:00+08:00",
            "amount": amount,
            "productId": product_id,
            "best": None,
            "nearest": None,
            "items": [],
        }


async def _run_graph(
    llm: FakeLlm,
    tool_client: FakeActivityToolClient | None,
    message: str,
    *,
    reply_max_chars: int = 300,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = Settings(llm_api_key="test", reply_max_chars=300, web_base_url=WEB_BASE)
    graph = build_graph(llm, settings, tool_client=tool_client)
    initial: dict[str, Any] = {
        "request_id": "req-p4",
        "conversation_id": "1001",
        "user_id": "1",
        "user_message": message,
        "history": [],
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
        ("我买了 150 元，有什么优惠", "150"),
        ("买耳机299元能优惠多少", "299"),
        ("这个商品 299.50 元有折扣吗", "299.50"),
    ],
)
def test_amount_slot_extraction(message: str, expected: str):
    slots = AgentNodes._extract_slots(message, {})
    assert slots.get("amount") == expected


async def test_activity_query_lists_active_activities_without_llm_compose():
    tools = FakeActivityToolClient()
    llm = FakeLlm(["不应该出现"], route_response=ROUTE_KNOWLEDGE)

    events, final = await _run_graph(llm, tools, "现在有什么活动")

    answer = _answer(events)
    assert "3 个进行中的活动" in answer
    assert "冬季满减活动" in answer and "满 199 元减 30 元" in answer
    assert "全场满额包邮" in answer and "满 99 元包邮" in answer
    assert "耳机限时折扣" in answer and "8.5 折" in answer
    assert len(answer) <= 300
    assert final["finish_reason"] == "completed"
    assert final["activity_result"]["status"] == "ok"
    assert final["activity_result"]["quote"] is None
    assert llm.compose_calls == 0
    assert any(name == "list_active_activities" for name, _ in tools.calls)
    assert any(item["toolName"] == "activities.active" for item in final["tool_calls"])
    assert any(event.get("type") == "tool_status" and event.get("tool") == "activity_query" for event in events)


async def test_quote_150_reports_best_discount_and_gap_to_threshold():
    quote = {
        "serverTime": "2026-12-30T20:00:00+08:00",
        "amount": "150.00",
        "productId": None,
        "best": {
            "activityNo": "ACT-0002",
            "title": "全场满额包邮",
            "type": "FREE_SHIPPING",
            "scope": "ALL",
            "eligible": True,
            "estimatedDiscount": "8.00",
            "gapToThreshold": "0.00",
            "thresholdAmount": "99.00",
            "endAt": "2026-12-31T23:59:59+08:00",
            "summary": "满 99 元包邮（基础运费 8 元）",
        },
        "nearest": {
            "activityNo": "ACT-0001",
            "title": "冬季满减活动",
            "type": "FULL_REDUCTION",
            "scope": "ALL",
            "eligible": False,
            "estimatedDiscount": "0.00",
            "gapToThreshold": "49.00",
            "thresholdAmount": "199.00",
            "endAt": "2026-12-31T23:59:59+08:00",
            "summary": "满 199 元减 30 元",
        },
        "items": [],
    }
    tools = FakeActivityToolClient(quote=quote)
    llm = FakeLlm(["不应该出现"], route_response=ROUTE_KNOWLEDGE)

    events, final = await _run_graph(llm, tools, "我买了 150 元，有什么优惠")

    answer = _answer(events)
    assert "按 ¥150.00 计算" in answer
    assert "全场满额包邮" in answer and "预计优惠 ¥8.00" in answer
    assert "冬季满减活动" in answer and "还差 ¥49.00" in answer
    assert final["finish_reason"] == "completed"
    assert final["output_guard"]["reason"] is None
    assert llm.compose_calls == 0
    quote_calls = [args for name, args in tools.calls if name == "quote_activity"]
    assert quote_calls and quote_calls[0]["amount"] == "150"
    assert final["activity_result"]["quote"]["best"]["activityNo"] == "ACT-0002"


async def test_quote_with_product_keyword_resolves_product_id_and_uses_scoped_discount():
    quote = {
        "serverTime": "2026-12-30T20:00:00+08:00",
        "amount": "299.00",
        "productId": "1001",
        "best": {
            "activityNo": "ACT-0003",
            "title": "耳机限时折扣",
            "type": "LIMITED_DISCOUNT",
            "scope": "PRODUCT",
            "eligible": True,
            "estimatedDiscount": "44.85",
            "gapToThreshold": "0.00",
            "thresholdAmount": None,
            "endAt": "2026-12-31T23:59:59+08:00",
            "summary": "8.5 折（最高优惠 50 元）",
        },
        "nearest": None,
        "items": [],
    }
    tools = FakeActivityToolClient(products=[EARPHONE_PRODUCT], quote=quote)
    llm = FakeLlm(["不应该出现"], route_response=ROUTE_PRODUCT)

    events, final = await _run_graph(llm, tools, "买耳机299元能优惠多少")

    call_names = [name for name, _ in tools.calls]
    assert call_names == ["search_products", "list_active_activities", "quote_activity"]
    assert tools.calls[1][1]["productId"] == "1001"
    assert tools.calls[2][1] == {"amount": "299", "productId": "1001", "requestId": "req-p4"}
    answer = _answer(events)
    assert "耳机限时折扣" in answer
    assert "预计优惠 ¥44.85" in answer
    assert final["finish_reason"] == "completed"
    assert final["activity_result"]["productId"] == "1001"


async def test_expired_activity_is_answered_as_ended():
    tools = FakeActivityToolClient(recent_ended=ENDED_ACTIVITIES)
    llm = FakeLlm(["不应该出现"], route_response=ROUTE_KNOWLEDGE)

    events, final = await _run_graph(llm, tools, "双十二活动还有吗")

    answer = _answer(events)
    assert "「双十二满减活动」活动已于" in answer
    assert "结束" in answer
    assert final["finish_reason"] == "completed"
    assert final["activity_result"]["activities"]
    assert [item["activityNo"] for item in final["activity_result"]["recentEnded"]] == ["ACT-0004"]


async def test_no_active_activities_returns_empty_reply():
    tools = FakeActivityToolClient(activities=[], recent_ended=[])
    llm = FakeLlm(["不应该出现"], route_response=ROUTE_KNOWLEDGE)

    events, final = await _run_graph(llm, tools, "有什么优惠活动")

    assert _answer(events) == ACTIVITY_EMPTY_REPLY
    assert final["finish_reason"] == "completed"
    assert llm.compose_calls == 0


async def test_activity_tool_unavailable_degrades_without_fabrication():
    tools = FakeActivityToolClient(fail_with=ToolUnavailable("TOOL_TIMEOUT", "工具调用超时"))
    llm = FakeLlm(["不应该出现"], route_response=ROUTE_ACTIVITY)

    events, final = await _run_graph(llm, tools, "现在有什么活动")

    assert _answer(events) == ACTIVITY_TOOL_UNAVAILABLE_REPLY
    assert final["finish_reason"] == "degraded"
    assert "tool_unavailable" in final["degrade_reasons"]
    assert llm.compose_calls == 0
    assert any(event.get("type") == "tool_status" and event.get("status") == "failed" for event in events)
    assert any(item["status"] == "FAILED" and item["errorCode"] == "TOOL_TIMEOUT" for item in final["tool_calls"])


async def test_composer_prompt_injects_server_time_and_latest_rule_priority():
    llm = FakeLlm(["你好呀～"], route_response=ROUTE_CHITCHAT)

    events, final = await _run_graph(llm, None, "你好")

    assert "你好呀" in _answer(events)
    assert final["finish_reason"] == "completed"
    system_prompt = llm.messages[0]["content"]
    assert "当前服务器时间（Asia/Shanghai）：" in system_prompt
    assert "历史回答与最新规则冲突时以最新规则为准" in system_prompt
