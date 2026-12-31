"""P7 多 Agent 工作流与人工接入降级测试。"""

import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.agents import (
    SUB_AGENT_MAX_STEPS,
    TOOL_WHITELISTS,
    AfterSaleAgentInput,
    AfterSaleAgentOutput,
    AgentName,
    HandoffContact,
    HandoffPayload,
    HandoffReasonCode,
    ScopedToolClient,
    ToolPermissionDenied,
    is_tool_allowed,
)
from app.config import Settings
from app.graph.builder import build_graph
from app.knowledge import RetrievedChunk
from app.main import create_app
from app.memory.models import MemoryDecision, ShortMemory
from app.prompts import CLARIFY_REPLY, HANDOFF_OFFER_REPLY
from app.security import sign
from app.tools import ToolError, ToolNotFound
from tests.test_graph import FakeLlm

WEB_BASE = "http://web.test"
ORDER_NO = "SM202612300001"


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk] | None = None) -> None:
        self._chunks = chunks or []
        self.queries: list[str] = []

    async def retrieve(self, query: str, *, top_k: int | None = None) -> list[RetrievedChunk]:
        self.queries.append(query)
        return self._chunks


def _chunk(
    doc_no: str = "KB-0001",
    title: str = "退换货政策",
    content: str = "自签收之日起 7 天内，商品完好可申请无理由退货。",
    score: float = 0.8,
) -> RetrievedChunk:
    return RetrievedChunk(doc_id="1", doc_no=doc_no, chunk_index=0, title=title, content=content, score=score)


class FakeTools:
    """可记录调用与失败注入的工具客户端（覆盖全部内部工具方法）。"""

    def __init__(
        self,
        *,
        fail_with: Exception | None = None,
        order: dict[str, Any] | None = None,
        activities: list[dict[str, Any]] | None = None,
    ) -> None:
        self.fail_with = fail_with
        self.order = order
        self.activities = activities or []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def search_products(self, keyword: str, request_id: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(("search_products", {"keyword": keyword, "requestId": request_id, **kwargs}))
        if self.fail_with is not None:
            raise self.fail_with
        return []

    async def list_product_categories(self, request_id: str) -> list[str]:
        self.calls.append(("list_product_categories", {"requestId": request_id}))
        return []

    async def list_orders(self, user_id: str, request_id: str, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        self.calls.append(("list_orders", {"userId": user_id, "requestId": request_id, **kwargs}))
        if self.fail_with is not None:
            raise self.fail_with
        return [], 0

    async def get_order_detail(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        self.calls.append(("get_order_detail", {"orderNo": order_no, "userId": user_id, "requestId": request_id}))
        if self.fail_with is not None:
            raise self.fail_with
        if self.order is None:
            raise ToolNotFound()
        return {
            "order": self.order,
            "logisticsSummary": {
                "carrier": self.order.get("carrier"),
                "trackingNo": self.order.get("trackingNo"),
                "latestTrace": None,
                "latestStatus": None,
            },
        }

    async def get_logistics(self, order_no: str, user_id: str, request_id: str) -> dict[str, Any]:
        self.calls.append(("get_logistics", {"orderNo": order_no, "userId": user_id, "requestId": request_id}))
        if self.fail_with is not None:
            raise self.fail_with
        raise ToolNotFound()

    async def list_active_activities(self, request_id: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("list_active_activities", {"requestId": request_id, **kwargs}))
        if self.fail_with is not None:
            raise self.fail_with
        return {"serverTime": "2026-12-31T10:00:00+08:00", "items": self.activities, "recentEnded": []}

    async def quote_activity(self, amount: str, request_id: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("quote_activity", {"amount": amount, "requestId": request_id, **kwargs}))
        if self.fail_with is not None:
            raise self.fail_with
        return {"amount": amount, "items": []}


class FakeMemory:
    """最小记忆接口：仅用于向 graph 注入短期任务状态（clarify/failure 计数）。"""

    enabled = True

    def __init__(self, task_state: dict[str, Any] | None = None) -> None:
        self._task_state = task_state or {}
        self.after_turns: list[dict[str, Any]] = []

    async def load_short(self, conversation_id: str, user_id: str) -> ShortMemory:
        return ShortMemory(
            conversation_id=conversation_id,
            user_id=user_id,
            summary="",
            slots={},
            task_state=dict(self._task_state),
            tool_summary="",
            turn_count=1,
        )

    def parse_command(self, message: str) -> Any:
        return None

    async def execute_command(self, *args: Any, **kwargs: Any) -> Any:
        return None

    def judge(self, message: str) -> MemoryDecision:
        return MemoryDecision(need_long_term=False, query=message, reason="test")

    async def recall(self, user_id: str, query: str) -> list[Any]:
        return []

    async def after_turn(self, **kwargs: Any) -> None:
        self.after_turns.append(kwargs)


async def _run_graph(
    llm: FakeLlm,
    *,
    message: str,
    retriever: FakeRetriever | None = None,
    tools: Any = None,
    memory: FakeMemory | None = None,
    user_id: str = "1",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = Settings(llm_api_key="test", web_base_url=WEB_BASE, reply_max_chars=300)
    graph = build_graph(llm, settings, retriever=retriever, tool_client=tools, memory=memory)
    initial: dict[str, Any] = {
        "request_id": "req-p7",
        "conversation_id": "1001",
        "user_id": user_id,
        "user_message": message,
        "history": [],
        "options": {"reply_max_chars": 300, "max_steps": 8, "degrade_on_tool_error": True},
        "tool_calls": [],
        "degrade_reasons": [],
        "short_memory": {},
        "long_memories": [],
        "memory_command": None,
    }
    events: list[dict[str, Any]] = []
    final: dict[str, Any] = {}
    async for mode, chunk in graph.astream(initial, stream_mode=["custom", "values"]):
        if mode == "custom":
            events.append(chunk)
        else:
            final = chunk
    return events, final


def _tokens(events: list[dict[str, Any]]) -> str:
    return "".join(str(event.get("delta") or "") for event in events if event.get("type") == "token")


# ---------- 1. 工具权限白名单与终止条件 ----------


def test_tool_whitelist_matrix_enforced():
    assert is_tool_allowed("order", "orders.detail") is True
    assert is_tool_allowed("order", "products.search") is False
    assert is_tool_allowed("order", "activities.quote") is False
    assert is_tool_allowed("activity", "activities.active") is True
    assert is_tool_allowed("activity", "activities.quote") is True
    assert is_tool_allowed("activity", "orders.list") is False
    assert is_tool_allowed("after_sale", "orders.detail") is True
    assert is_tool_allowed("after_sale", "products.search") is False
    assert is_tool_allowed("shopping", "products.search") is True
    assert is_tool_allowed("shopping", "orders.list") is False
    assert is_tool_allowed("knowledge", "kb.search") is True
    assert TOOL_WHITELISTS[AgentName.CLARIFY.value] == frozenset()
    assert TOOL_WHITELISTS[AgentName.HANDOFF.value] == frozenset()
    assert all(step >= 1 for step in SUB_AGENT_MAX_STEPS.values())


@pytest.mark.asyncio
async def test_scoped_tool_client_denies_cross_agent_calls_without_hitting_backend():
    tools = FakeTools(order={"orderNo": ORDER_NO})
    order_scope = ScopedToolClient(tools, "order")
    with pytest.raises(ToolPermissionDenied) as exc_info:
        await order_scope.search_products("耳机", "req-1")
    assert exc_info.value.code == "TOOL_FORBIDDEN"
    assert order_scope.denied_tools == ["products.search"]
    assert tools.calls == []  # 越权请求未真正发出

    after_scope = ScopedToolClient(tools, "after_sale")
    detail = await after_scope.get_order_detail(ORDER_NO, "1", "req-1")
    assert detail["order"]["orderNo"] == ORDER_NO
    assert after_scope.steps == 1
    with pytest.raises(ToolPermissionDenied):
        await after_scope.search_products("耳机", "req-1")


@pytest.mark.asyncio
async def test_scoped_tool_client_enforces_max_steps():
    tools = FakeTools(order={"orderNo": ORDER_NO})
    scope = ScopedToolClient(tools, "order", max_steps=1)
    await scope.list_orders("1", "req-1")
    with pytest.raises(ToolError) as exc_info:
        await scope.get_order_detail(ORDER_NO, "1", "req-1")
    assert exc_info.value.code == "AGENT_STEP_LIMIT"
    assert scope.steps == 1
    assert len(tools.calls) == 1


@pytest.mark.asyncio
async def test_scoped_tool_client_delegates_unknown_activity_product_lookup_permission():
    tools = FakeTools()
    activity_scope = ScopedToolClient(tools, "activity")
    await activity_scope.search_products("耳机", "req-1", limit=1)
    assert activity_scope.steps == 1


def test_sub_agent_contract_schemas_validate_termination_statuses():
    after_input = AfterSaleAgentInput(user_id="1", message="我要退货", order_no=ORDER_NO, issue_type="RETURN")
    assert after_input.issue_type == "RETURN"
    output = AfterSaleAgentOutput(
        status="handoff",
        issue_type="RETURN",
        handoff=HandoffPayload(
            reasonCode=HandoffReasonCode.LOW_CONFIDENCE.value,
            reason="无政策依据",
            message="转人工",
            contact=HandoffContact(label="人工客服", channel="在线", hours="9:00-21:00"),
        ),
    )
    assert output.status == "handoff"
    assert output.handoff is not None and output.handoff.reasonCode == "low_confidence"
    dumped = output.model_dump()
    assert dumped["agent"] == "after_sale"
    assert dumped["handoff"]["contact"]["label"] == "人工客服"


# ---------- 2. Supervisor 置信度/规则兜底/澄清降级链 ----------


@pytest.mark.asyncio
async def test_low_confidence_llm_falls_back_to_rule_route():
    llm = FakeLlm(
        ["不应该走模型生成"],
        route_response='{"route":"chitchat","confidence":0.2,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, message=f"查一下订单 {ORDER_NO}", tools=FakeTools())
    # 低置信度 → 规则兜底识别订单号 → 订单子 Agent（不进入澄清/闲聊）
    assert final["intent"]["route"] == "order"
    assert final["intent"]["source"] == "rule_fallback"


@pytest.mark.asyncio
async def test_invalid_route_json_falls_back_to_rule_classifier():
    llm = FakeLlm(["耳机有曜石黑和云朵白哦"], route_response="not-a-json")
    tools = FakeTools()
    events, final = await _run_graph(llm, message="耳机有哪些颜色", tools=tools)
    # 规则兜底把带商品词+规格询问的问题路由到导购（商品）子 Agent
    assert final["intent"]["route"] == "product"
    assert final["intent"]["source"] == "rule_fallback"
    assert "search_products" in [call[0] for call in tools.calls]
    _ = events


@pytest.mark.asyncio
async def test_unclear_input_clarifies_once_without_tools():
    tools = FakeTools()
    retriever = FakeRetriever([_chunk()])
    llm = FakeLlm(
        ["不应生成"],
        route_response='{"route":"chitchat","confidence":0.2,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, message="嗯嗯啊啊", tools=tools, retriever=retriever)
    assert final["intent"]["route"] == "clarify"
    assert final["finish_reason"] == "completed"
    assert final["clarify"]["need"] is True
    assert final["clarify"]["count"] == 1
    assert _tokens(events) == CLARIFY_REPLY
    assert llm.compose_calls == 0
    assert retriever.queries == []
    assert tools.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["嗯嗯啊啊", "啊啊啊啊", "？！"])
async def test_gibberish_with_high_confidence_chitchat_route_still_clarifies(message):
    # 模型对乱码也常给出高置信度 chitchat；规则强制走澄清（不采信模型路由）
    llm = FakeLlm(
        ["不应生成"],
        route_response='{"route":"chitchat","confidence":0.99,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, message=message, tools=FakeTools())
    assert final["intent"]["route"] == "clarify"
    assert final["finish_reason"] == "completed"
    assert _tokens(events) == CLARIFY_REPLY
    assert llm.compose_calls == 0


@pytest.mark.asyncio
async def test_clarify_then_ambiguous_offers_handoff_option_then_escalates():
    # 第二次仍模糊：不直接转人工，而是抛出具体说明 + 转人工选项（一次降级）
    memory = FakeMemory(task_state={"clarifyPending": True, "clarifyCount": 1})
    tools = FakeTools()
    llm = FakeLlm(
        ["不应生成"],
        route_response='{"route":"chitchat","confidence":0.2,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, message="嗯嗯啊啊", tools=tools, memory=memory)
    assert final["intent"]["route"] == "clarify"
    assert final["clarify"]["reason"] == "handoff_offer"
    assert final["finish_reason"] == "completed"
    assert _tokens(events) == HANDOFF_OFFER_REPLY
    assert "转人工" in final["final_answer"]
    assert not [event for event in events if event.get("type") == "handoff"]
    assert llm.compose_calls == 0
    assert tools.calls == []

    # 第三次仍未解决：保底接入人工客服
    memory_third = FakeMemory(task_state={"clarifyPending": True, "clarifyCount": 2})
    llm2 = FakeLlm(["不应生成"])
    events2, final2 = await _run_graph(llm2, message="嗯嗯啊啊", tools=FakeTools(), memory=memory_third)
    handoff_events = [event for event in events2 if event.get("type") == "handoff"]
    assert len(handoff_events) == 1
    assert handoff_events[0]["reasonCode"] == "low_confidence"
    assert final2["finish_reason"] == "handoff"
    assert final2["intent"]["route"] == "handoff"
    assert final2["handoff"]["contact"]["label"]
    assert "人工客服" in final2["final_answer"]
    assert llm2.compose_calls == 0


@pytest.mark.asyncio
async def test_high_confidence_llm_route_keeps_llm_source():
    llm = FakeLlm(
        ["现在有满 199 减 30 的优惠哦～"],
        route_response='{"route":"activity","confidence":0.92,"rewritten_query":"当前活动","slots":{}}',
    )
    events, final = await _run_graph(
        llm, message="现在有什么活动", tools=FakeTools(activities=[{"activityNo": "ACT-0001", "title": "冬季满减活动"}])
    )
    assert final["intent"]["route"] == "activity"
    assert final["intent"]["source"] == "llm"
    assert final["finish_reason"] == "completed"


# ---------- 3. 转人工触发条件 ----------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "memory_state", "reason_code"),
    [
        ("请帮我转人工客服", {}, "user_request"),
        ("我要投诉你们，商品漏电害我受伤了", {}, "high_risk_after_sale"),
        ("耳机有哪些颜色", {"consecutiveFailures": 2}, "repeated_failure"),
    ],
)
async def test_handoff_triggers(message, memory_state, reason_code):
    memory = FakeMemory(task_state=memory_state)
    tools = FakeTools()
    retriever = FakeRetriever([_chunk()])
    llm = FakeLlm(
        ["不应生成"],
        route_response='{"route":"product","confidence":0.99,"rewritten_query":"耳机","slots":{}}',
    )
    events, final = await _run_graph(llm, message=message, tools=tools, retriever=retriever, memory=memory)
    handoff_events = [event for event in events if event.get("type") == "handoff"]
    assert len(handoff_events) == 1
    payload = handoff_events[0]
    assert payload["reasonCode"] == reason_code
    assert payload["contact"]["label"] == "在线人工客服"
    assert payload["contact"]["hours"]
    assert payload["message"] and payload["message"] in _tokens(events)
    assert final["finish_reason"] == "handoff"
    assert final["handoff"]["reasonCode"] == reason_code
    assert llm.compose_calls == 0
    assert tools.calls == []
    assert retriever.queries == []


# ---------- 4. 售后处理子 Agent（政策引用 + 订单指引 + 链接 / 无依据转人工） ----------


def _sample_order() -> dict[str, Any]:
    return {
        "orderId": "5001",
        "orderNo": ORDER_NO,
        "status": "SHIPPED",
        "totalAmount": "328.00",
        "payAmount": "299.00",
        "carrier": "顺丰速运",
        "trackingNo": "SF1234567890",
        "createdAt": "2026-12-30T10:00:00+08:00",
        "items": [
            {"productName": "无线蓝牙降噪耳机 X1", "skuName": "曜石黑", "quantity": 1, "unitPrice": "299.00"}
        ],
    }


AFTER_SALE_ROUTE = '{"route":"after_sale","confidence":0.92,"rewritten_query":"退换货政策","slots":{}}'


@pytest.mark.asyncio
async def test_after_sale_agent_answers_policy_with_order_link():
    tools = FakeTools(order=_sample_order())
    retriever = FakeRetriever([_chunk()])
    llm = FakeLlm(
        [f"签收后 7 天内可申请无理由退货[1]，你的订单 {ORDER_NO} 已发货，可在订单页查看进度。"],
        route_response=AFTER_SALE_ROUTE,
    )
    events, final = await _run_graph(
        llm, message=f"我要退货 {ORDER_NO}", tools=tools, retriever=retriever
    )
    assert final["intent"]["route"] == "after_sale"
    assert final["finish_reason"] == "completed"
    assert final["after_sale_result"]["status"] == "completed"
    assert final["after_sale_result"]["order_facts"]
    assert final["after_sale_result"]["after_sale_url"] == f"{WEB_BASE}/orders/{ORDER_NO}"
    assert any(event.get("type") == "citation" for event in events)
    assert any(call[0] == "get_order_detail" for call in tools.calls)
    assert retriever.queries == ["退换货政策"]
    system_prompt = llm.messages[0]["content"]
    assert "【参考资料】" in system_prompt
    assert "【业务工具结果】" in system_prompt
    assert f"{WEB_BASE}/orders/{ORDER_NO}" in _tokens(events)


@pytest.mark.asyncio
async def test_after_sale_without_order_number_guides_flow_and_asks_order_no():
    tools = FakeTools()
    retriever = FakeRetriever([_chunk()])
    llm = FakeLlm(["支持 7 天无理由退换货[1]，提供订单号后我可以帮你核对。"], route_response=AFTER_SALE_ROUTE)
    events, final = await _run_graph(llm, message="我要退货", tools=tools, retriever=retriever)
    assert final["after_sale_result"]["status"] == "completed"
    assert final["after_sale_result"]["missing_order_no"] is True
    assert final["finish_reason"] == "completed"
    assert tools.calls == []
    assert "提供订单号" in llm.messages[0]["content"]


@pytest.mark.asyncio
async def test_after_sale_without_policy_evidence_hands_off_to_human():
    tools = FakeTools(order=_sample_order())
    retriever = FakeRetriever([])
    llm = FakeLlm(["不应生成"], route_response=AFTER_SALE_ROUTE)
    events, final = await _run_graph(
        llm, message=f"我要退货 {ORDER_NO}", tools=tools, retriever=retriever
    )
    assert final["finish_reason"] == "handoff"
    handoff_events = [event for event in events if event.get("type") == "handoff"]
    assert len(handoff_events) == 1
    assert handoff_events[0]["reasonCode"] == "low_confidence"
    assert llm.compose_calls == 0
    assert any(call[0] == "get_order_detail" for call in tools.calls)


@pytest.mark.asyncio
async def test_after_sale_order_tool_failure_degrades_but_still_answers_policy():
    tools = FakeTools(fail_with=ToolError("TOOL_TIMEOUT", "timeout"))
    retriever = FakeRetriever([_chunk()])
    llm = FakeLlm(["支持 7 天无理由退换货[1]。"], route_response=AFTER_SALE_ROUTE)
    events, final = await _run_graph(
        llm, message=f"我要退货 {ORDER_NO}", tools=tools, retriever=retriever
    )
    assert final["after_sale_result"]["status"] == "completed"
    assert final["degraded"] is True
    assert final["finish_reason"] == "degraded"


# ---------- 4.5 人物画像/称呼频繁更替降级（审计 + 节流 + 不可靠抑制） ----------


class _AuditMemoryStore:
    """带审计能力的 InMemory 记忆存储（仅 P7 测试用）。"""

    def __init__(self, inner_store: Any, clock: Any) -> None:
        self._inner = inner_store
        self._clock = clock
        self.audits: list[dict[str, Any]] = []

    def list_profile_audit(self, user_id: str, since: Any) -> list[dict[str, Any]]:
        return [dict(item) for item in self.audits if item["user_id"] == user_id and item["created_at"] >= since]

    def insert_profile_audit(
        self,
        user_id: str,
        memory_key: str,
        action: str,
        before_value: str = "",
        after_value: str = "",
        request_id: str = "",
    ) -> None:
        self.audits.append(
            {
                "user_id": user_id,
                "memory_key": memory_key,
                "action": action,
                "before_value": before_value,
                "after_value": after_value,
                "request_id": request_id,
                "created_at": self._clock(),
            }
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.mark.asyncio
async def test_profile_frequent_rename_throttled_audited_and_recall_suppressed():
    from app.memory.service import MemoryService
    from tests.test_p5 import FakeClock, FakeEmbedder, InMemoryMemoryStore

    clock = FakeClock()
    raw_store = InMemoryMemoryStore()
    store = _AuditMemoryStore(raw_store, clock)
    settings = Settings(
        llm_api_key="test",
        memory_llm_extract_enabled=False,
        memory_encryption_key="unit-test-memory-key",
    )
    service = MemoryService(settings, store, embedder=FakeEmbedder(), llm=None, now_fn=clock)

    async def turn(message: str, request_id: str) -> None:
        await service.after_turn(
            user_id="1",
            conversation_id="c1",
            request_id=request_id,
            user_message=message,
            assistant_answer="好的",
            finish_reason="completed",
        )

    async def nickname_contents() -> list[str]:
        rows = await service.active_memories("1")
        return [row.content for row in rows if row.memory_type == "nickname"]

    await turn("我叫小明", "r1")
    assert await nickname_contents() == ["我叫小明"]
    await turn("我现在叫小美", "r2")  # 24h 内首次变更：自动生效并记 AUTO_UPDATE
    assert await nickname_contents() == ["我叫小美"]
    assert any(a["action"] == "AUTO_UPDATE" and a["request_id"] == "r2" for a in store.audits)

    await turn("以后叫我小刚", "r3")  # 24h 内再次冲突：暂不覆盖，记 CONFLICT_PENDING
    assert await nickname_contents() == ["我叫小美"]
    assert any(a["action"] == "CONFLICT_PENDING" and a["request_id"] == "r3" for a in store.audits)

    await turn("还是叫我小强吧", "r4")  # 待确认期间再次冲突：标记不可靠，保留最近确认值
    assert await nickname_contents() == ["我叫小美"]
    assert any(a["action"] == "UNSTABLE" and a["request_id"] == "r4" for a in store.audits)

    recalled = await service.recall("1", "我叫什么")
    assert all(row.memory_type != "nickname" for row in recalled)

    await turn("叫我小刚", "r5")  # 不可靠期间再次冲突：拒绝并记录审计
    assert await nickname_contents() == ["我叫小美"]
    assert any(a["action"] == "REJECTED" and a["request_id"] == "r5" for a in store.audits)


# ---------- 5. SSE handoff 事件与 AgentService 终态 ----------


def _build_client(llm: FakeLlm) -> TestClient:
    settings = Settings(
        internal_api_token="test-token",
        internal_hmac_secret="test-secret",
        llm_api_key="test",
        web_base_url=WEB_BASE,
    )
    graph = build_graph(llm, settings)
    app = create_app(settings=settings, graph=graph, telemetry=None, enable_telemetry=False)
    return TestClient(app)


def _post_stream(client: TestClient, payload: dict[str, Any]):
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    timestamp = str(int(time.time() * 1000))
    request_id = str(payload.get("requestId", ""))
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "X-Internal-Token": "test-token",
        "X-Request-Id": request_id,
        "X-Timestamp": timestamp,
        "X-Signature": sign("test-secret", timestamp, request_id, raw),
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


def test_sse_emits_handoff_event_before_done_with_finish_reason_handoff():
    client = _build_client(FakeLlm(["不应生成"]))
    payload = {
        "requestId": "req-handoff",
        "conversationId": "1001",
        "userId": "1",
        "message": "转人工",
        "history": [],
        "options": {"replyMaxChars": 300, "maxSteps": 8, "degradeOnToolError": True},
    }
    response = _post_stream(client, payload)
    assert response.status_code == 200
    frames = _parse_sse(response.text)
    events = [event for event, _ in frames]
    assert "handoff" in events
    assert events[-1] == "done"
    handoff_index = events.index("handoff")
    assert handoff_index < events.index("done")
    handoff = frames[handoff_index][1]
    assert handoff["reasonCode"] == "user_request"
    assert handoff["contact"]["label"] == "在线人工客服"
    assert "seq" in handoff
    done = frames[-1][1]
    assert done["finishReason"] == "handoff"
    seqs = [data["seq"] for _, data in frames]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
