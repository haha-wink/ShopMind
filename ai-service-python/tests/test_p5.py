from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag

from app.agent_service import trim_history
from app.config import Settings
from app.graph.builder import build_graph
from app.graph.nodes import (
    AgentNodes,
    _consume_emoji_delta,
    _has_activity_intent,
    normalize_emoji_shortcodes,
    sanitize_emoji_text,
)
from app.memory import LongMemory, MemoryCipher, MemoryCommand, MemoryService, ShortMemory
from app.prompts import build_system_prompt
from tests.test_graph import FakeLlm


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 30, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: Any) -> None:
        self.now = self.now + timedelta(**kwargs)


class InMemoryMemoryStore:
    """与 PgMemoryStore 语义一致的内存实现，用于单测隔离/去重/TTL/淘汰逻辑。"""

    def __init__(self) -> None:
        self.short: dict[tuple[str, str], ShortMemory] = {}
        self.long: dict[str, list[LongMemory]] = {}

    def get_short(self, conversation_id: str, user_id: str) -> ShortMemory | None:
        item = self.short.get((conversation_id, user_id))
        return copy.deepcopy(item) if item else None

    def upsert_short(self, memory: ShortMemory) -> None:
        self.short[(memory.conversation_id, memory.user_id)] = copy.deepcopy(memory)

    def delete_short(self, conversation_id: str, user_id: str) -> None:
        self.short.pop((conversation_id, user_id), None)

    def clear_short_user(self, user_id: str) -> int:
        keys = [key for key in self.short if key[1] == user_id]
        for key in keys:
            self.short.pop(key, None)
        return len(keys)

    def list_long(self, user_id: str) -> list[LongMemory]:
        return [copy.deepcopy(item) for item in self.long.get(user_id, []) if item.status == "ACTIVE"]

    def insert_long(self, memory: LongMemory) -> None:
        self.long.setdefault(memory.user_id, []).append(copy.deepcopy(memory))

    def update_long(self, memory: LongMemory) -> None:
        rows = self.long.get(memory.user_id, [])
        for index, row in enumerate(rows):
            if row.memory_id == memory.memory_id and row.status == "ACTIVE":
                rows[index] = copy.deepcopy(memory)
                return

    def soft_delete_long(self, user_id: str, memory_ids: list[str]) -> int:
        wanted = set(memory_ids)
        count = 0
        for row in self.long.get(user_id, []):
            if row.memory_id in wanted and row.status == "ACTIVE":
                row.status = "DELETED"
                row.deleted_at = datetime.now(UTC)
                row.content = ""
                row.content_enc = None
                row.embedding = None
                count += 1
        return count

    def clear_long(self, user_id: str) -> int:
        rows = [row for row in self.long.get(user_id, []) if row.status == "ACTIVE"]
        return self.soft_delete_long(user_id, [row.memory_id for row in rows])

    def touch_long(self, user_id: str, memory_ids: list[str]) -> None:
        wanted = set(memory_ids)
        for row in self.long.get(user_id, []):
            if row.memory_id in wanted and row.status == "ACTIVE":
                row.access_count += 1


class FakeEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * 8
            if "耳机" in text:
                vector[0] = 1.0
            if "手环" in text:
                vector[1] = 1.0
            if "喜欢" in text or "偏好" in text:
                vector[2] = 1.0
            if "小明" in text:
                vector[3] = 1.0
            vector[7] = 0.1
            vectors.append(vector)
        return vectors


class ScriptedLlm:
    """用于测试 LLM 抽取置信度过滤。"""

    def __init__(self, response: str) -> None:
        self._response = response
        self.calls: list[list[dict[str, str]]] = []

    async def stream_chat(
        self, messages: list[dict[str, str]], *, temperature: float | None = None, max_tokens: int | None = None
    ) -> AsyncIterator[str]:
        self.calls.append(messages)
        yield self._response

    def usage(self):  # pragma: no cover - 仅满足接口
        from app.llm import LlmUsage

        return LlmUsage()


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "llm_api_key": "test",
        "memory_llm_extract_enabled": False,
        "memory_long_max_items": 50,
        "memory_recall_top_k": 3,
        "memory_recall_threshold": 0.25,
        "memory_encryption_key": "unit-test-memory-key",
    }
    base.update(overrides)
    return Settings(**base)


def _service(store: InMemoryMemoryStore | None = None, clock: FakeClock | None = None, **overrides: Any):
    store = store or InMemoryMemoryStore()
    clock = clock or FakeClock()
    service = MemoryService(
        _settings(**overrides),
        store,
        embedder=FakeEmbedder(),
        llm=None,
        now_fn=clock,
    )
    return service, store, clock


# ---------- 加密与敏感信息 ----------
def test_cipher_roundtrip_and_tamper_detection():
    cipher = MemoryCipher("secret-key")
    blob = cipher.encrypt("我的手机号是 138****5678")
    assert blob != b""
    assert b"138" not in blob
    assert cipher.decrypt(blob) == "我的手机号是 138****5678"
    tampered = blob[:-1] + bytes([blob[-1] ^ 0x01])
    with pytest.raises(InvalidTag):
        cipher.decrypt(tampered)
    with pytest.raises(InvalidTag):
        MemoryCipher("another-key").decrypt(blob)


async def test_sensitive_memory_is_minimized_encrypted_and_decryptable():
    service, store, _ = _service()
    reply = await service.execute_command(
        MemoryCommand("remember", content="我的手机号是 13812345678"),
        user_id="1",
        conversation_id="c1",
        message="记住我的手机号是 13812345678",
        history=[],
    )
    assert "加密" in reply
    rows = store.long["1"]
    assert len(rows) == 1
    row = rows[0]
    assert row.sensitive is True
    assert row.content == ""
    assert row.content_enc is not None
    assert b"13812345678" not in row.content_enc
    active = await service.active_memories("1")
    assert active and active[0].content == "我的手机号是 138****5678"
    assert row.pinned is True and row.retention == "explicit"


# ---------- 写入抽取、去重与隔离 ----------
async def test_after_turn_extracts_nickname_and_preference_with_dedupe():
    service, store, _ = _service()
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="你好，我叫小明，我喜欢蓝牙耳机",
        assistant_answer="你好小明，很高兴认识你～",
        intent={"route": "chitchat", "slots": {}},
    )
    rows = store.long["1"]
    assert {row.memory_type for row in rows} == {"nickname", "preference"}
    nickname = next(row for row in rows if row.memory_type == "nickname")
    assert nickname.content == "我叫小明"
    pref = next(row for row in rows if row.memory_type == "preference")
    first_id = pref.memory_id

    await service.after_turn(
        user_id="1",
        conversation_id="c2",
        request_id="r2",
        user_message="我喜欢蓝牙耳机，也喜欢运动手环",
        assistant_answer="好的～",
        intent={"route": "chitchat", "slots": {}},
    )
    rows = store.long["1"]
    assert len([row for row in rows if row.memory_type == "preference"]) == 2
    updated = next(row for row in rows if row.memory_type == "preference" and "耳机" in row.content)
    assert updated.memory_id == first_id
    assert updated.source_conversation_id == "c2"
    assert any("手环" in row.content for row in rows)

    short = await service.load_short("c2", "1")
    assert short is not None
    assert short.turn_count == 1
    assert "蓝牙耳机" in short.summary


async def test_cross_user_isolation():
    service, store, _ = _service()
    await service.after_turn(
        user_id="A",
        conversation_id="c-a",
        request_id="r1",
        user_message="我叫小明，我喜欢蓝牙耳机",
        assistant_answer="记住啦",
        intent={"route": "chitchat", "slots": {}},
    )
    assert len(await service.active_memories("A")) == 2
    assert await service.active_memories("B") == []
    assert await service.recall("B", "我叫什么") == []

    reply_b = await service.execute_command(
        MemoryCommand("recall", recall_kind="name"),
        user_id="B",
        conversation_id="c-b",
        message="我叫什么",
        history=[],
    )
    assert "小明" not in reply_b
    assert "不记得" in reply_b or "没有" in reply_b

    reply_a = await service.execute_command(
        MemoryCommand("recall", recall_kind="name"),
        user_id="A",
        conversation_id="c-a2",
        message="我叫什么",
        history=[],
    )
    assert "小明" in reply_a and "来源" not in reply_a and "保存" not in reply_a

    # B 清除记忆不影响 A
    await service.execute_command(
        MemoryCommand("clear"), user_id="B", conversation_id="c-b", message="清除我的记忆", history=[]
    )
    assert len(await service.active_memories("A")) == 2


# ---------- 显式记住 / 忘掉 / 清除 ----------
async def test_explicit_commands_priority_and_recall_source():
    service, store, _ = _service()
    remember_reply = await service.execute_command(
        MemoryCommand("remember", content="我喜欢蓝牙耳机"),
        user_id="1",
        conversation_id="new-conv",
        message="记住我喜欢蓝牙耳机",
        history=[],
    )
    assert "记住啦" in remember_reply
    rows = store.long["1"]
    assert len(rows) == 1
    assert rows[0].pinned is True and rows[0].retention == "explicit"

    reply = await service.execute_command(
        MemoryCommand("recall", recall_kind="preference"),
        user_id="1",
        conversation_id="another-new-conv",
        message="我喜欢什么",
        history=[],
    )
    assert "蓝牙耳机" in reply
    assert "来源" not in reply and "保存" not in reply

    forget_reply = await service.execute_command(
        MemoryCommand("forget", target="我喜欢蓝牙耳机"),
        user_id="1",
        conversation_id="another-new-conv",
        message="忘掉我喜欢蓝牙耳机",
        history=[],
    )
    assert "忘掉" in forget_reply
    assert await service.active_memories("1") == []
    after_forget = await service.execute_command(
        MemoryCommand("recall", recall_kind="preference"),
        user_id="1",
        conversation_id="another-new-conv",
        message="我喜欢什么",
        history=[],
    )
    assert "不记得" in after_forget or "没有" in after_forget

    await service.after_turn(
        user_id="1",
        conversation_id="conv-x",
        request_id="rx",
        user_message="我喜欢运动手环",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    assert await service.load_short("conv-x", "1") is not None
    clear_reply = await service.execute_command(
        MemoryCommand("clear"), user_id="1", conversation_id="conv-x", message="清除我的记忆", history=[]
    )
    assert "清除" in clear_reply
    assert await service.active_memories("1") == []
    assert await service.load_short("conv-x", "1") is None


def test_parse_command_explicit_and_non_memory_guards():
    service, _, _ = _service()
    remember = service.parse_command("请记住我喜欢蓝牙耳机")
    assert remember is not None and remember.action == "remember" and "蓝牙耳机" in remember.content
    clear = service.parse_command("清除我的记忆")
    assert clear is not None and clear.action == "clear"
    forget = service.parse_command("忘掉我喜欢蓝牙耳机的记忆")
    assert forget is not None and forget.action == "forget" and "耳机" in forget.target
    assert service.parse_command("怎么删除订单信息") is None
    assert service.parse_command("忘记密码怎么办") is None
    name = service.parse_command("我叫什么")
    assert name is not None and name.action == "recall" and name.recall_kind == "name"


# ---------- TTL / 条数上限 / 业务有效期 / pinned 保留 ----------
async def test_ttl_and_business_valid_until_expire_memories():
    clock = FakeClock()
    service, store, _ = _service(clock=clock, memory_long_ttl_days=180, memory_short_ttl_days=7)
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="我叫小明，我喜欢蓝牙耳机",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r2",
        user_message="我最近买了蓝牙耳机",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    types = {row.memory_type for row in store.long["1"]}
    assert "nickname" in types and "event" in types

    # 短期记忆 7 天 TTL 过期
    clock.advance(days=8)
    assert await service.load_short("c1", "1") is None

    # 业务事件 30 天有效期内可召回，超过后失效（普通记忆 TTL 仍是 180 天）
    clock.advance(days=23)  # 合计 31 天
    active = await service.active_memories("1")
    assert any(row.memory_type == "nickname" for row in active)
    assert all(row.memory_type != "event" for row in active)
    await service.maintenance("1")
    assert all(row.memory_type != "event" for row in store.list_long("1"))

    # 超过 180 天普通记忆 TTL 失效
    clock.advance(days=151)
    assert await service.active_memories("1") == []
    await service.maintenance("1")
    assert store.list_long("1") == []


async def test_max_items_eviction_protects_pinned_and_explicit():
    clock = FakeClock()
    service, store, _ = _service(clock=clock, memory_long_max_items=3)
    await service.execute_command(
        MemoryCommand("remember", content="我叫小明"),
        user_id="1",
        conversation_id="c0",
        message="记住我叫小明",
        history=[],
    )
    for idx, color in enumerate(["红色", "蓝色", "绿色", "紫色"]):
        clock.advance(minutes=1)
        await service.after_turn(
            user_id="1",
            conversation_id="c1",
            request_id=f"r{idx}",
            user_message=f"我喜欢{color}",
            assistant_answer="好的",
            intent={"route": "chitchat", "slots": {}},
        )
    rows = store.list_long("1")
    assert len(rows) == 3
    assert any(row.memory_key == "nickname" and row.pinned for row in rows)
    assert sum(1 for row in rows if row.memory_type == "preference") == 2
    # 被淘汰的是最早的普通偏好（红色），最近写入保留
    contents = " ".join(row.content for row in rows)
    assert "红色" not in contents
    assert "紫色" in contents


# ---------- 召回 top-k 与 20 轮窗口 ----------
async def test_recall_top_k_orders_relevant_memories_first():
    service, store, _ = _service(memory_recall_top_k=2)
    for content in ["我喜欢红色", "我喜欢蓝色", "我喜欢蓝牙耳机", "我喜欢运动手环"]:
        await service.execute_command(
            MemoryCommand("remember", content=content),
            user_id="1",
            conversation_id="c1",
            message=f"记住{content}",
            history=[],
        )
    results = await service.recall("1", "我喜欢什么耳机")
    assert len(results) == 2
    assert "耳机" in results[0].content
    assert results[0].score >= results[1].score


async def test_summary_keeps_early_info_beyond_20_turns():
    clock = FakeClock()
    service, store, _ = _service(clock=clock, memory_summary_max_chars=800)
    await service.after_turn(
        user_id="1",
        conversation_id="long-conv",
        request_id="r0",
        user_message="我最开始说我在杭州，想咨询发货时效",
        assistant_answer="杭州仓就近发货哦",
        intent={"route": "knowledge", "slots": {}},
    )
    for idx in range(1, 25):
        clock.advance(minutes=1)
        await service.after_turn(
            user_id="1",
            conversation_id="long-conv",
            request_id=f"r{idx}",
            user_message=f"第 {idx} 轮问题：退换货政策是什么",
            assistant_answer=f"第 {idx} 轮回答：签收后 7 天内可申请",
            intent={"route": "knowledge", "slots": {}},
        )
    short = await service.load_short("long-conv", "1")
    assert short is not None
    assert short.turn_count == 25
    # 最近 20 轮历史不包含最早一轮，但短期摘要保留
    recent_history = [
        turn
        for idx in range(5, 25)
        for turn in (
            {"role": "user", "content": f"第 {idx} 轮问题：退换货政策是什么"},
            {"role": "assistant", "content": f"第 {idx} 轮回答：签收后 7 天内可申请"},
        )
    ]
    reply = await service.execute_command(
        MemoryCommand("recall", recall_kind="previous"),
        user_id="1",
        conversation_id="long-conv",
        message="我之前问过什么",
        history=recent_history,
        short_memory=short,
    )
    assert "杭州" in reply
    assert "短期摘要" in reply


async def test_short_summary_respects_max_chars_and_slots_persist():
    clock = FakeClock()
    service, store, _ = _service(clock=clock, memory_summary_max_chars=200)
    for idx in range(10):
        clock.advance(minutes=1)
        await service.after_turn(
            user_id="1",
            conversation_id="c1",
            request_id=f"r{idx}",
            user_message=f"第 {idx} 个问题：" + "退换货" * 10,
            assistant_answer="回答" * 20,
            intent={"route": "order", "slots": {"orderNo": f"SM20261230{idx:04d}"}},
            tool_calls=[{"toolName": "orders.detail", "resultSummary": "查到订单详情", "status": "SUCCESS"}],
        )
    short = await service.load_short("c1", "1")
    assert short is not None
    assert len(short.summary) <= 240
    assert "早期摘要" in short.summary
    assert short.slots["orderNo"] == "SM202612300009"
    assert "orders.detail" in short.tool_summary
    assert short.task_state["lastRoute"] == "order"


def test_trim_history_keeps_last_20_turns_and_respects_budget():
    history: list[dict[str, str]] = []
    for idx in range(25):
        history.append({"role": "user", "content": f"问题{idx}"})
        history.append({"role": "assistant", "content": f"回答{idx}"})
    trimmed = trim_history(history, max_turns=20, token_budget=10000)
    assert len(trimmed) == 40
    assert trimmed[0] == {"role": "user", "content": "问题5"}
    assert trimmed[-1] == {"role": "assistant", "content": "回答24"}

    trimmed_budget = trim_history(history, max_turns=20, token_budget=30)
    assert len(trimmed_budget) < 40
    assert trimmed_budget[-1] == {"role": "assistant", "content": "回答24"}
    assert trimmed_budget[0]["role"] == "user"

    long_item = "长" * 3000
    trimmed_item = trim_history([{"role": "user", "content": long_item}], max_turns=20, token_budget=10000)
    assert len(trimmed_item[0]["content"]) == 2000


async def test_llm_memory_extraction_filters_low_confidence():
    store = InMemoryMemoryStore()
    clock = FakeClock()
    response = (
        '{"memories":[{"type":"fact","key":"birthday","content":"我的生日是五月一日","confidence":0.9},'
        '{"type":"preference","key":"preference:红色","content":"我喜欢红色","confidence":0.3}]}'
    )
    llm = ScriptedLlm(response)
    service = MemoryService(
        _settings(memory_llm_extract_enabled=True, memory_min_confidence=0.6),
        store,
        embedder=FakeEmbedder(),
        llm=llm,
        now_fn=clock,
    )
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="我生日在五月一日",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    assert llm.calls
    rows = store.list_long("1")
    assert len(rows) == 1
    assert "生日" in rows[0].content


async def test_prompt_includes_short_and_long_memory_sections():
    service, store, _ = _service()
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="我叫小明，我喜欢蓝牙耳机",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    short = await service.load_short("c1", "1")
    memories = await service.recall("1", "我叫什么")
    long_states = [item.to_state() for item in memories]
    prompt = build_system_prompt(
        300,
        route="chitchat",
        short_memory_text=short.to_prompt() if short else "",
        long_memories=long_states,
    )
    assert "【短期会话记忆】" in prompt
    assert "【长期用户记忆】" in prompt
    assert "我叫小明" in prompt
    assert "保存时间" in prompt


# ---------- Graph 集成：无记忆不编造 / 跨会话召回 / 记忆注入 ----------
async def _run_graph(
    llm: FakeLlm, service: MemoryService, message: str, *, user_id: str = "1", history: list | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = _settings()
    graph = build_graph(llm, settings, memory=service)
    initial: dict[str, Any] = {
        "request_id": "req-p5",
        "conversation_id": "conv-p5",
        "user_id": user_id,
        "user_message": message,
        "history": history or [],
        "options": {"reply_max_chars": 300, "max_steps": 8, "degrade_on_tool_error": True},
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


async def test_graph_memory_query_without_memory_answers_honestly():
    service, _, _ = _service()
    llm = FakeLlm(["不应该出现"])
    events, final = await _run_graph(llm, service, "我叫什么")
    answer = "".join(event["delta"] for event in events if event["type"] == "token")
    assert "不记得" in answer or "没有" in answer
    assert llm.total_calls == 0
    assert final["finish_reason"] == "completed"
    assert final["memory_command"]["action"] == "recall"


async def test_graph_new_conversation_recalls_long_memory_with_source_and_isolation():
    service, store, _ = _service()
    await service.after_turn(
        user_id="A",
        conversation_id="old-conv",
        request_id="r1",
        user_message="我叫小明，我喜欢蓝牙耳机",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    llm = FakeLlm(["不应该出现"])
    events, final = await _run_graph(llm, service, "我叫什么", user_id="A")
    answer = "".join(event["delta"] for event in events if event["type"] == "token")
    assert "小明" in answer
    assert "来源" not in answer and "保存" not in answer
    assert llm.total_calls == 0

    events_b, final_b = await _run_graph(llm, service, "我叫什么", user_id="B")
    answer_b = "".join(event["delta"] for event in events_b if event["type"] == "token")
    assert "小明" not in answer_b
    assert "不记得" in answer_b or "没有" in answer_b


async def test_graph_explicit_remember_then_clear_via_commands():
    service, store, _ = _service()
    llm = FakeLlm(["不应该出现"])
    events, final = await _run_graph(llm, service, "记住我喜欢蓝牙耳机")
    answer = "".join(event["delta"] for event in events if event["type"] == "token")
    assert "记住啦" in answer
    assert len(store.list_long("1")) == 1
    assert llm.total_calls == 0

    events_clear, final_clear = await _run_graph(llm, service, "清除我的记忆")
    answer_clear = "".join(event["delta"] for event in events_clear if event["type"] == "token")
    assert "清除" in answer_clear
    assert store.list_long("1") == []
    assert final_clear["memory_command"]["action"] == "clear"

    events_pref, _ = await _run_graph(llm, service, "我喜欢什么")
    answer_pref = "".join(event["delta"] for event in events_pref if event["type"] == "token")
    assert "蓝牙耳机" not in answer_pref


# ---------- 2026-12-30 联调问题修复：路由 / emoji / 记忆规范化 ----------
def test_activity_routing_excludes_self_intro_and_outdoor_activity():
    message = "我现在叫小美，喜欢英语不喜欢数学，喜欢长跑和户外活动"
    assert _has_activity_intent(message) is False
    assert AgentNodes._resolve_route("chitchat", {}, message) == "chitchat"
    assert _has_activity_intent("喜欢长跑和户外活动") is False
    assert _has_activity_intent("我喜欢参加户外活动") is False
    assert _has_activity_intent("现在有什么活动") is True
    assert _has_activity_intent("买耳机 299 能优惠多少") is True
    assert _has_activity_intent("满多少包邮") is True
    assert _has_activity_intent("我喜欢耳机，现在有什么活动") is True
    # 模型偶发把自述判为 abort 时，规则纠偏为 chitchat
    assert AgentNodes._resolve_route("abort", {}, message) == "chitchat"
    assert AgentNodes._resolve_route("abort", {}, "今天股票涨了吗") == "abort"


def test_emoji_shortcode_sanitization_and_stream_pending():
    assert normalize_emoji_shortcodes("你好呀[waving_hand]") == "你好呀👋"
    assert normalize_emoji_shortcodes("[ waving_hand ] 你好") == "👋 你好"
    assert normalize_emoji_shortcodes("你好[not_a_real_emoji]呀") == "你好呀"
    assert normalize_emoji_shortcodes("政策依据见[1][2]") == "政策依据见[1][2]"
    assert sanitize_emoji_text("你好[waving") == "你好"
    visible, pending = _consume_emoji_delta("", "你好[wavin")
    assert visible == "你好" and pending == "[wavin"
    visible, pending = _consume_emoji_delta(pending, "g_hand] 呀")
    assert visible == "👋 呀" and pending == ""


async def test_graph_self_intro_with_outdoor_activity_is_not_routed_to_activity():
    service, _, _ = _service()
    llm = FakeLlm(
        ["你好呀，小美！"],
        route_response='{"route":"chitchat","confidence":0.98,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, service, "我现在叫小美，喜欢英语不喜欢数学，喜欢长跑和户外活动")
    answer = "".join(event["delta"] for event in events if event["type"] == "token")
    assert final["intent"]["route"] == "chitchat"
    assert "进行中的活动" not in answer
    assert final["finish_reason"] == "completed"


async def test_rule_extraction_normalizes_rename_preferences_and_conflicts():
    service, store, _ = _service()
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="我叫小明，喜欢看文学方面的书籍，不喜欢英语喜欢运动，打篮球",
        assistant_answer="你好呀，小明！",
        intent={"route": "chitchat", "slots": {}},
    )
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r2",
        user_message="我现在叫小美，喜欢英语不喜欢数学，喜欢长跑和户外活动",
        assistant_answer="你好呀，小美！",
        intent={"route": "chitchat", "slots": {}},
    )
    rows = store.list_long("1")
    nicknames = [row for row in rows if row.memory_type == "nickname"]
    assert len(nicknames) == 1
    assert nicknames[0].content == "我叫小美"

    contents = [row.content for row in rows if row.memory_type == "preference"]
    assert "我不喜欢英语" not in contents  # 喜欢英语后旧的对立偏好应失效
    assert "我喜欢英语" in contents
    assert "我不喜欢数学" in contents
    assert "我喜欢长跑" in contents
    assert "我喜欢户外活动" in contents
    assert "我喜欢长跑和户外活动" not in contents  # 并列项拆分后不存整句
    assert len(contents) == len(set(contents))

    before = len(rows)
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r3",
        user_message="我现在叫小美，喜欢英语不喜欢数学，喜欢长跑和户外运动",
        assistant_answer="你好呀，小美！",
        intent={"route": "chitchat", "slots": {}},
    )
    rows_after_repeat = store.list_long("1")
    assert len(rows_after_repeat) == before  # 重复自述（活动/运动同义）不新增重复记忆
    outdoor = [row for row in rows_after_repeat if "户外" in row.content]
    assert len(outdoor) == 1


async def test_preference_recall_shows_latest_likes_and_dislikes_separately():
    clock = FakeClock()
    service, store, _ = _service(clock=clock)
    for idx, text in enumerate(
        [
            "我喜欢红色",
            "我喜欢蓝色",
            "我喜欢绿色",
            "我喜欢紫色",
            "我喜欢橙色",
            "我喜欢英语",
            "我不喜欢数学",
        ]
    ):
        clock.advance(minutes=1)
        await service.after_turn(
            user_id="1",
            conversation_id="c1",
            request_id=f"r{idx}",
            user_message=text,
            assistant_answer="好的",
            intent={"route": "chitchat", "slots": {}},
        )
    reply = await service.execute_command(
        MemoryCommand("recall", recall_kind="preference"),
        user_id="1",
        conversation_id="c2",
        message="我喜欢什么",
        history=[],
    )
    assert "我喜欢英语" in reply
    assert "我不喜欢数学" in reply
    assert "来源" not in reply and "保存" not in reply
    # 只列最近 5 个喜欢，并且不把“不喜欢”混进喜欢列表
    assert reply.count("我喜欢") == 5
    assert reply.count("我不喜欢") == 1


def llm_calls_are_user_only(service: MemoryService) -> bool:
    llm = service._llm
    assert isinstance(llm, ScriptedLlm) and llm.calls
    prompt_text = llm.calls[-1][1]["content"]
    return "用户本轮消息" in prompt_text and "只抽取用户本轮消息" in prompt_text and "好的" not in prompt_text


async def test_llm_extraction_normalizes_fact_preference_and_nickname():
    store = InMemoryMemoryStore()
    clock = FakeClock()
    response = (
        '{"memories":['
        '{"type":"fact","key":"wrong","content":"不喜欢英语","confidence":0.9},'
        '{"type":"preference","key":"whatever","content":"我喜欢长跑和户外运动","confidence":0.9},'
        '{"type":"preference","key":"compound","content":"运动，打篮球","confidence":0.9},'
        '{"type":"nickname","key":"nickname","content":"小美","confidence":0.9}'
        "]}"
    )
    llm = ScriptedLlm(response)
    service = MemoryService(
        _settings(memory_llm_extract_enabled=True, memory_min_confidence=0.6),
        store,
        embedder=FakeEmbedder(),
        llm=llm,
        now_fn=clock,
    )
    await service.after_turn(
        user_id="1",
        conversation_id="c1",
        request_id="r1",
        user_message="帮我总结一下：",
        assistant_answer="好的",
        intent={"route": "chitchat", "slots": {}},
    )
    rows = store.list_long("1")
    assert any(row.memory_type == "nickname" and row.content == "我叫小美" for row in rows)
    prefs = {row.content: row for row in rows if row.memory_type == "preference"}
    assert "我不喜欢英语" in prefs
    assert prefs["我不喜欢英语"].memory_key.startswith("dislike:")
    assert "我喜欢长跑" in prefs and "我喜欢户外运动" in prefs
    assert "我喜欢运动" in prefs and "我喜欢打篮球" in prefs
    assert not any("长跑和户外运动" in content for content in prefs)
    assert not any("运动，打篮球" in content for content in prefs)
    assert llm_calls_are_user_only(service)


async def test_graph_streaming_sanitizes_emoji_shortcodes():
    service, _, _ = _service()
    llm = FakeLlm(
        ["你好呀[wavin", "g_hand] 政策见[1]"],
        route_response='{"route":"chitchat","confidence":0.99,"rewritten_query":"","slots":{}}',
    )
    events, final = await _run_graph(llm, service, "你好")
    answer = "".join(event["delta"] for event in events if event["type"] == "token")
    assert "waving_hand" not in answer
    assert "👋" in answer
    assert final["final_answer"] == answer
    assert "[1]" in answer


def test_profile_prompt_grounding_and_source_constraints():
    prompt = build_system_prompt(
        300,
        route="chitchat",
        short_memory_text="会话滚动摘要：我在杭州",
        long_memories=[
            {"content": "我叫小美", "createdAt": "2026-12-30T21:00:00+08:00"},
            {"content": "我喜欢英语", "createdAt": "2026-12-30T21:05:00+08:00"},
        ],
    )
    assert "禁止推断性格" in prompt
    assert "禁止文学化扩写" in prompt
    assert "以保存时间更新的记录为准" in prompt
    assert "说明来自本会话前面的对话" in prompt
    assert "说明来自之前会话并附保存时间" in prompt
    assert "禁止输出 [waving_hand]" in prompt


async def test_graph_injects_short_and_long_memory_into_composer_prompt():
    service, store, _ = _service()
    await service.after_turn(
        user_id="1",
        conversation_id="conv-p5",
        request_id="r1",
        user_message="我给你说一下：我最开始说我在杭州",
        assistant_answer="好的，杭州仓就近发货",
        intent={"route": "chitchat", "slots": {}},
    )
    await service.execute_command(
        MemoryCommand("remember", content="我喜欢蓝牙耳机"),
        user_id="1",
        conversation_id="conv-p5",
        message="记住我喜欢蓝牙耳机",
        history=[],
    )
    llm = FakeLlm(["好的"], route_response='{"route":"chitchat","confidence":0.99,"rewritten_query":"你好","slots":{}}')
    events, final = await _run_graph(llm, service, "我平时喜欢什么风格的礼物呀")
    system_prompt = llm.messages[0]["content"]
    assert "【短期会话记忆】" in system_prompt
    assert "杭州" in system_prompt
    assert "【长期用户记忆】" in system_prompt
    assert "蓝牙耳机" in system_prompt
    assert final["finish_reason"] == "completed"
    assert final["long_memories"][0]["content"] == "我喜欢蓝牙耳机"
