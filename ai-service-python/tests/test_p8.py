"""P7 修复回归：误拒答、记忆偏好失效、导购接地、三层降级（画像/重复提问）。"""

from typing import Any

import pytest

from app.config import Settings
from app.graph.nodes import AFTER_SALE_SAFE_REPLY
from app.memory.models import LongMemory, MemoryDecision, ShortMemory
from app.memory.service import MemoryService
from app.prompts import REPEAT_CLARIFY_QUESTIONS
from tests.test_graph import FakeLlm
from tests.test_p5 import FakeClock, FakeEmbedder, InMemoryMemoryStore
from tests.test_p7 import FakeRetriever, FakeTools, _chunk, _run_graph, _sample_order, _tokens


class ProductTools(FakeTools):
    def __init__(self, products: list[dict[str, Any]]) -> None:
        super().__init__()
        self.products = products

    async def search_products(self, keyword: str, request_id: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(("search_products", {"keyword": keyword, "requestId": request_id, **kwargs}))
        return list(self.products)


class ProfileMemory:
    """支持画像冲突状态与确认回复的最小子集记忆。"""

    enabled = True

    def __init__(
        self,
        *,
        task_state: dict[str, Any] | None = None,
        profile: dict[str, Any] | None = None,
    ) -> None:
        self._task_state = task_state or {}
        self._profile = profile or {"level": 0, "pending": None}
        self.resolved: list[bool] = []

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

    async def profile_conflict_status(self, user_id: str) -> dict[str, Any]:
        return self._profile

    async def resolve_pending_profile(
        self, user_id: str, *, confirm: bool, conversation_id: str = "", request_id: str = ""
    ) -> str:
        self.resolved.append(confirm)
        self._profile = {"level": 0, "pending": None}
        if confirm:
            return "好的，已按最新信息更新～ 以后我会记住：我叫小明 😊"
        return "好的，那先保持之前的记录不变～ 如果之后想修改，随时告诉我 😊"

    async def after_turn(self, **kwargs: Any) -> None:
        return None


def _product(
    product_id: str = "1001",
    name: str = "无线蓝牙降噪耳机 X1",
    min_price: str = "299.00",
    max_price: str = "349.00",
) -> dict[str, Any]:
    return {
        "productId": product_id,
        "productNo": f"P{product_id}",
        "name": name,
        "category": "数码配件",
        "brand": "ShopMind",
        "minPrice": min_price,
        "maxPrice": max_price,
        "mainImageUrl": "",
        "inStock": True,
        "skus": [
            {"skuId": "2001", "skuName": "曜石黑", "price": min_price, "stockStatus": "IN_STOCK"},
            {"skuId": "2003", "skuName": "旗舰版·曜石黑", "price": max_price, "stockStatus": "OUT_OF_STOCK"},
        ],
    }


# ---------- 1. 误拒答修复 ----------


@pytest.mark.asyncio
async def test_weather_in_shopping_context_is_not_refused():
    llm = FakeLlm(
        ["推荐看看几款居家好物哦～"],
        route_response='{"route":"recommend","confidence":0.92,"rewritten_query":"宅家推荐","slots":{}}',
    )
    tools = ProductTools([_product()])
    events, final = await _run_graph(
        llm, message="我现在喜欢宅在家里，天气太冷了，有什么推荐的吗？", tools=tools
    )
    assert final["input_guard"]["passed"] is True
    assert final["intent"]["route"] == "recommend"
    assert final["finish_reason"] == "completed"
    assert "天气" not in _tokens(events) or "居家" in _tokens(events)


@pytest.mark.asyncio
async def test_real_weather_question_still_blocked():
    llm = FakeLlm(["不应生成"], route_response='{"route":"chitchat","confidence":0.9,"slots":{}}')
    events, final = await _run_graph(llm, message="今天天气怎么样", tools=FakeTools())
    assert final["input_guard"]["passed"] is False
    assert llm.compose_calls == 0


def _memory_service(store: InMemoryMemoryStore, clock: FakeClock) -> MemoryService:
    settings = Settings(
        llm_api_key="test",
        memory_llm_extract_enabled=False,
        memory_encryption_key="unit-test-memory-key",
    )
    return MemoryService(settings, store, embedder=FakeEmbedder(), llm=None, now_fn=clock)


def test_memory_query_phrases_recognized():
    service = _memory_service(InMemoryMemoryStore(), FakeClock())
    cmd = service.parse_command("所以我到底叫什么？")
    assert cmd is not None and cmd.action == "recall" and cmd.recall_kind == "name"
    cmd2 = service.parse_command("我叫小明，我喜欢干什么")
    assert cmd2 is not None and cmd2.action == "recall" and cmd2.recall_kind == "preference"
    # “根据喜好推荐”不能被当成记忆查询拦截
    assert service.parse_command("根据我之前的喜好帮我推荐商品") is None


# ---------- 2. 偏好反转与历史脏数据自愈 ----------


@pytest.mark.asyncio
async def test_dislike_supersedes_stale_overlapping_likes_and_filters_recall():
    store = InMemoryMemoryStore()
    clock = FakeClock()
    service = _memory_service(store, clock)
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="我喜欢打游戏，喜欢游戏相关商品",
        assistant_answer="记住啦",
        finish_reason="completed",
    )
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r2",
        user_message="我不喜欢打游戏了",
        assistant_answer="好的",
        finish_reason="completed",
    )
    # 重复表达同一偏好不产生新的画像冲突待确认
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r3",
        user_message="我不喜欢打游戏",
        assistant_answer="记住啦",
        finish_reason="completed",
    )
    status = await service.profile_conflict_status("1")
    assert status["level"] == 0
    active = await service.active_memories("1")
    likes = [m for m in active if m.memory_key.startswith("preference:")]
    dislikes = [m for m in active if m.memory_key.startswith("dislike:")]
    assert any("打游戏" in m.content for m in dislikes)
    assert not any("游戏" in m.content for m in likes)
    recalled = await service.recall("1", "打游戏 推荐商品")
    assert not any(
        m.memory_key.startswith("preference:") and "游戏" in m.content for m in recalled
    )
    assert any("不喜欢打游戏" in m.content for m in recalled)


@pytest.mark.asyncio
async def test_recall_self_heals_conflicting_preference_rows_without_new_turn():
    store = InMemoryMemoryStore()
    clock = FakeClock()
    service = _memory_service(store, clock)
    now = clock()
    expires = now + __import__("datetime").timedelta(days=30)
    # 模拟历史遗留：同时存在 “喜欢打游戏…” 与 “不喜欢打游戏”
    from app.memory.models import LongMemory

    store.insert_long(
        LongMemory(
            memory_id="m1",
            user_id="1",
            memory_type="preference",
            memory_key="preference:legacy",
            content="我喜欢打游戏帮我推荐一些商品",
            created_at=now,
            updated_at=now,
            expires_at=expires,
        )
    )
    store.insert_long(
        LongMemory(
            memory_id="m2",
            user_id="1",
            memory_type="preference",
            memory_key="dislike:new",
            content="我不喜欢打游戏",
            created_at=now,
            updated_at=now,
            expires_at=expires,
        )
    )
    recalled = await service.recall("1", "打游戏 推荐商品")
    contents = [m.content for m in recalled]
    assert "我不喜欢打游戏" in contents
    assert not any("我喜欢打游戏" in item for item in contents)


# ---------- 3. 导购推荐接地与关键词映射 ----------


@pytest.mark.asyncio
async def test_recommend_hallucinated_product_and_price_falls_back_to_real_cards():
    product = _product()
    llm = FakeLlm(
        ["推荐游戏专用电竞耳机 G5，仅需 ¥329.00，有货哦～"],
        route_response='{"route":"recommend","confidence":0.93,"rewritten_query":"游戏推荐","slots":{}}',
    )
    tools = ProductTools([product])
    events, final = await _run_graph(llm, message="推荐一款适合打游戏的耳机", tools=tools)
    answer = final["final_answer"]
    assert _tokens(events) == answer
    assert "无线蓝牙降噪耳机 X1" in answer
    assert "G5" not in answer and "329" not in answer
    assert final["finish_reason"] == "completed"
    assert any(event.get("type") == "product_card" for event in events)
    # 显式商品词只检索该商品，不混入泛品类
    searched = [call[1]["keyword"] for call in tools.calls if call[0] == "search_products"]
    assert searched == ["耳机"]
    # 先输出推荐正文，再发送商品卡片
    token_indexes = [index for index, event in enumerate(events) if event.get("type") == "token"]
    card_index = next(index for index, event in enumerate(events) if event.get("type") == "product_card")
    assert token_indexes and card_index > max(token_indexes)


@pytest.mark.asyncio
async def test_recommend_ungrounded_feature_claim_falls_back_to_real_cards():
    product = _product()
    llm = FakeLlm(
        ["这款耳机支持超低延迟连接，专为游戏体验优化～"],
        route_response='{"route":"recommend","confidence":0.93,"rewritten_query":"游戏耳机","slots":{"productKeyword":"耳机"}}',
    )
    tools = ProductTools([product])
    events, final = await _run_graph(llm, message="推荐适合打游戏的耳机", tools=tools)
    answer = final["final_answer"]
    assert _tokens(events) == answer
    assert "低延迟" not in answer and "专为游戏" not in answer
    assert "无线蓝牙降噪耳机 X1" in answer
    assert final["finish_reason"] == "completed"


@pytest.mark.asyncio
async def test_recommend_fabricated_action_commitment_is_replaced():
    product = _product()
    llm = FakeLlm(
        ["可以直接为您安排换发全新耳机，已为您登记处理～"],
        route_response='{"route":"recommend","confidence":0.9,"rewritten_query":"换耳机推荐","slots":{}}',
    )
    tools = ProductTools([product])
    events, final = await _run_graph(llm, message="耳机坏了帮我推荐一个", tools=tools)
    assert _tokens(events) == final["final_answer"]
    assert "安排换发" not in final["final_answer"]
    assert "已为您登记" not in final["final_answer"]
    assert final["finish_reason"] == "completed"


@pytest.mark.asyncio
async def test_recommend_preference_maps_to_real_category_keyword():
    llm = FakeLlm(
        ["为你推荐机械键盘 K8 和无线蓝牙降噪耳机 X1 哦～"],
        route_response='{"route":"recommend","confidence":0.92,"rewritten_query":"游戏装备","slots":{}}',
    )
    tools = ProductTools([_product(), _product("1002", "机械键盘 K8 红轴", "189.00", "189.00")])
    events, final = await _run_graph(llm, message="我想买一些游戏装备，有什么推荐", tools=tools)
    searched = [call[1]["keyword"] for call in tools.calls if call[0] == "search_products"]
    assert "机械键盘" in searched and "耳机" in searched
    assert "数码配件" not in searched
    assert "" not in searched
    assert final["finish_reason"] == "completed"


@pytest.mark.asyncio
async def test_recommend_ignores_disliked_preference_when_deriving_category():
    class PrefMemory(ProfileMemory):
        def judge(self, message: str) -> MemoryDecision:
            return MemoryDecision(True, message, "test")

        async def recall(self, user_id: str, query: str) -> list[Any]:
            return [
                LongMemory(memory_id="1", user_id="1", memory_type="dislike", content="我不喜欢打游戏"),
                LongMemory(memory_id="2", user_id="1", memory_type="preference", content="我喜欢宅在家里"),
            ]

    llm = FakeLlm(
        ["为你推荐几款宅家好物哦～"],
        route_response='{"route":"recommend","confidence":0.92,"rewritten_query":"推荐","slots":{}}',
    )
    tools = ProductTools([_product()])
    events, final = await _run_graph(
        llm, message="我不喜欢打游戏，帮我推荐商品", tools=tools, memory=PrefMemory()
    )
    searched = [call[1]["keyword"] for call in tools.calls if call[0] == "search_products"]
    assert "家居生活" in searched
    assert "数码配件" not in searched
    assert final["finish_reason"] == "completed"


@pytest.mark.asyncio
async def test_after_sale_fabricated_commitment_uses_safe_reply_with_citations():
    tools = FakeTools(order=_sample_order())
    retriever = FakeRetriever([_chunk()])
    llm = FakeLlm(
        ["已为您登记并提交技术团队核查，稍后联系您，免费更换一台全新耳机～"],
        route_response='{"route":"after_sale","confidence":0.92,"rewritten_query":"退换货政策","slots":{}}',
    )
    events, final = await _run_graph(
        llm, message="我要退货 SM202612300001", tools=tools, retriever=retriever
    )
    assert _tokens(events) == final["final_answer"]
    assert final["final_answer"].startswith(AFTER_SALE_SAFE_REPLY[:300])
    assert "提交技术团队" not in final["final_answer"]
    assert final["finish_reason"] == "completed"


@pytest.mark.asyncio
async def test_after_sale_detailed_policy_answer_not_blocked_by_repair_or_apply_wording():
    # 政策原文中的“免费维修”“提交售后申请”属于正常办理指引，不应被误判为代客承诺后替换成笼统兜底
    tools = FakeTools()
    retriever = FakeRetriever([_chunk()])
    answer = (
        "关于退货：签收 7 天内商品完好未拆封使用、配件包装齐全可申请无理由退货[1]；"
        "质量问题可在签收 15 天内申请退换货或免费维修，需提供订单号与故障描述。"
        "办理时在「我的订单」提交售后申请，审核通过后寄回，仓库签收后 1-3 个工作日原路退款。"
    )
    llm = FakeLlm([answer], route_response='{"route":"after_sale","confidence":0.92,"slots":{}}')
    events, final = await _run_graph(llm, message="你好可以退货吗？", tools=tools, retriever=retriever)
    assert final["finish_reason"] == "completed"
    assert _tokens(events) == answer
    assert "免费维修" in final["final_answer"]
    assert "15 天" in final["final_answer"]
    assert "转人工" not in final["final_answer"]
    assert "【参考资料】" in llm.messages[0]["content"]
    assert "分点写清适用条件" in llm.messages[0]["content"]


@pytest.mark.asyncio
async def test_after_sale_paraphrased_requests_offer_option_then_handoff():
    # 第一次：正常细致回答政策，不主动抛转人工选项
    first = FakeLlm(
        [
            "签收 7 天内商品完好可申请无理由退货，质量问题 15 天内可退换或免费维修；"
            "在「我的订单」申请售后，仓库签收后 1-3 个工作日原路退款。请告诉我具体诉求和订单号～"
        ],
        route_response='{"route":"after_sale","confidence":0.92,"slots":{}}',
    )
    events, final = await _run_graph(
        first,
        message="你好可以退货吗？",
        tools=FakeTools(),
        retriever=FakeRetriever([_chunk()]),
        memory=ProfileMemory(),
    )
    assert final["intent"]["route"] == "after_sale"
    assert final["finish_reason"] == "completed"
    assert first.compose_calls == 1
    assert "转人工" not in final["final_answer"]
    assert not [event for event in events if event.get("type") == "handoff"]

    # 第二次换述追问同类售后：一次降级 → 细致说明 + 抛出转人工选项
    second = FakeLlm(["不应生成"], route_response='{"route":"after_sale","confidence":0.92,"slots":{}}')
    memory_second = ProfileMemory(
        task_state={
            "recentQuestions": [{"sig": "你好可以退货吗", "route": "after_sale", "topic": "after_sale"}]
        }
    )
    events2, final2 = await _run_graph(
        second,
        message="你能帮我换货吗？",
        tools=FakeTools(),
        retriever=FakeRetriever([_chunk()]),
        memory=memory_second,
    )
    assert final2["intent"]["route"] == "clarify"
    assert final2["clarify"]["reason"] == "repeated_question"
    assert _tokens(events2) == REPEAT_CLARIFY_QUESTIONS["after_sale"]
    assert "15 天" in final2["final_answer"] and "原路退款" in final2["final_answer"]
    assert "回复「转人工」" in final2["final_answer"]
    assert second.compose_calls == 0

    # 第三次仍重复退换货：再降级 → 自动接入人工客服（保底）
    third = FakeLlm(["不应生成"])
    memory_third = ProfileMemory(
        task_state={
            "recentQuestions": [
                {"sig": "你好可以退货吗", "route": "after_sale", "topic": "after_sale"},
                {"sig": "你能帮我换货吗", "route": "after_sale", "topic": "after_sale"},
            ]
        }
    )
    events3, final3 = await _run_graph(
        third,
        message="我要退货",
        tools=FakeTools(),
        retriever=FakeRetriever([_chunk()]),
        memory=memory_third,
    )
    handoff_events = [event for event in events3 if event.get("type") == "handoff"]
    assert len(handoff_events) == 1
    assert handoff_events[0]["reasonCode"] == "repeated_question"
    assert final3["finish_reason"] == "handoff"
    assert "人工客服" in final3["final_answer"]
    assert third.compose_calls == 0


# ---------- 4. 三层降级：同一问题反复提问 ----------


@pytest.mark.asyncio
async def test_repeat_question_second_time_clarifies_and_third_time_hands_off():
    llm = FakeLlm(["不应生成"], route_response='{"route":"knowledge","confidence":0.9,"slots":{}}')
    memory_once = ProfileMemory(
        task_state={"recentQuestions": [{"sig": "你好可以退货吗", "route": "knowledge"}]}
    )
    events, final = await _run_graph(
        llm,
        message="你好可以退货吗？",
        tools=FakeTools(),
        retriever=FakeRetriever([_chunk()]),
        memory=memory_once,
    )
    assert final["intent"]["route"] == "clarify"
    assert final["clarify"]["reason"] == "repeated_question"
    assert _tokens(events) == REPEAT_CLARIFY_QUESTIONS["after_sale"]
    assert "15 天" in final["final_answer"]
    assert "回复「转人工」" in final["final_answer"]
    assert llm.compose_calls == 0

    memory_twice = ProfileMemory(
        task_state={
            "recentQuestions": [
                {"sig": "你好可以退货吗", "route": "knowledge"},
                {"sig": "你好可以退货吗", "route": "knowledge"},
            ]
        }
    )
    llm2 = FakeLlm(["不应生成"])
    events2, final2 = await _run_graph(
        llm2,
        message="你好可以退货吗？",
        tools=FakeTools(),
        retriever=FakeRetriever([_chunk()]),
        memory=memory_twice,
    )
    handoff_events = [event for event in events2 if event.get("type") == "handoff"]
    assert len(handoff_events) == 1
    assert handoff_events[0]["reasonCode"] == "repeated_question"
    assert final2["finish_reason"] == "handoff"
    assert "人工客服" in final2["final_answer"]
    assert llm2.compose_calls == 0


@pytest.mark.asyncio
async def test_repeat_question_similar_paraphrase_detected():
    llm = FakeLlm(
        ["不应生成"],
        route_response='{"route":"recommend","confidence":0.9,"rewritten_query":"推荐","slots":{}}',
    )
    memory = ProfileMemory(
        task_state={"recentQuestions": [{"sig": "根据我的喜好给我推荐商品", "route": "recommend"}]}
    )
    events, final = await _run_graph(
        llm,
        message="根据我之前的喜好帮我推荐商品",
        tools=ProductTools([_product()]),
        memory=memory,
    )
    assert final["intent"]["route"] == "clarify"
    assert final["clarify"]["reason"] == "repeated_question"


# ---------- 5. 三层降级：画像频繁更换 ----------


@pytest.mark.asyncio
async def test_profile_conflict_second_layer_clarifies_then_third_layer_hands_off():
    pending = {
        "level": 1,
        "pending": {"memory_key": "nickname", "before_value": "我叫小美", "after_value": "我叫小明"},
    }
    llm = FakeLlm(["不应生成"], route_response='{"route":"chitchat","confidence":0.9,"slots":{}}')
    events, final = await _run_graph(
        llm,
        message="我叫小明",
        tools=FakeTools(),
        memory=ProfileMemory(profile=pending),
    )
    assert final["intent"]["route"] == "clarify"
    assert final["clarify"]["reason"] == "profile_confirm"
    assert "小明" in _tokens(events)
    assert "是" in _tokens(events)
    assert llm.compose_calls == 0

    unstable = {"level": 2, "pending": None}
    llm2 = FakeLlm(["不应生成"])
    events2, final2 = await _run_graph(
        llm2,
        message="以后叫我小刚",
        tools=FakeTools(),
        memory=ProfileMemory(profile=unstable),
    )
    handoff_events = [event for event in events2 if event.get("type") == "handoff"]
    assert len(handoff_events) == 1
    assert handoff_events[0]["reasonCode"] == "profile_churn"
    assert final2["finish_reason"] == "handoff"
    assert "人工客服" in final2["final_answer"]
    assert llm2.compose_calls == 0


@pytest.mark.asyncio
async def test_profile_pending_confirmation_resolves_without_llm():
    pending = {
        "level": 1,
        "pending": {"memory_key": "nickname", "before_value": "我叫小美", "after_value": "我叫小明"},
    }
    memory = ProfileMemory(profile=pending)
    llm = FakeLlm(["不应生成"])
    events, final = await _run_graph(llm, message="是", tools=FakeTools(), memory=memory)
    assert memory.resolved == [True]
    assert _tokens(events) == "好的，已按最新信息更新～ 以后我会记住：我叫小明 😊"
    assert final["finish_reason"] == "completed"
    assert llm.route_calls == 0 and llm.compose_calls == 0


@pytest.mark.asyncio
async def test_unrelated_question_still_works_while_profile_pending():
    pending = {
        "level": 1,
        "pending": {"memory_key": "nickname", "before_value": "我叫小美", "after_value": "我叫小明"},
    }
    llm = FakeLlm(
        ["现在有冬季满减活动哦～"],
        route_response='{"route":"activity","confidence":0.9,"rewritten_query":"活动","slots":{}}',
    )
    events, final = await _run_graph(
        llm,
        message="现在有什么活动",
        tools=FakeTools(activities=[{"activityNo": "ACT-0001", "title": "冬季满减活动"}]),
        memory=ProfileMemory(profile=pending),
    )
    assert final["intent"]["route"] == "activity"
    assert final["finish_reason"] == "completed"
