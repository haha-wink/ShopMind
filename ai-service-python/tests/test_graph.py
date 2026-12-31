from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.config import Settings
from app.graph.builder import build_graph
from app.graph.nodes import FALLBACK_REPLY
from app.llm import LlmClient, LlmError, LlmUsage
from app.prompts import ROUTE_PROMPT_MARKER

DEFAULT_ROUTE = '{"route":"chitchat","confidence":1.0,"rewritten_query":"","slots":{}}'


class FakeLlm(LlmClient):
    def __init__(
        self,
        deltas: list[str],
        error: LlmError | None = None,
        route_response: str = DEFAULT_ROUTE,
    ) -> None:
        self._deltas = deltas
        self._error = error
        self._route_response = route_response
        self._usage = LlmUsage(prompt_tokens=10, completion_tokens=3, total_tokens=13)
        self.messages: list[dict[str, str]] = []
        self.total_calls = 0
        self.route_calls = 0
        self.compose_calls = 0

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        self.total_calls += 1
        is_route = bool(messages) and ROUTE_PROMPT_MARKER in messages[0].get("content", "")
        if is_route:
            self.route_calls += 1
            if self._error is not None:
                raise self._error
            yield self._route_response
            return
        self.compose_calls += 1
        self.messages = messages
        if self._error is not None:
            raise self._error
        for delta in self._deltas:
            yield delta

    def usage(self) -> LlmUsage:
        return self._usage


async def _run(llm: FakeLlm, reply_max_chars: int = 300) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = Settings(llm_api_key="test", reply_max_chars=300)
    graph = build_graph(llm, settings)
    initial: dict[str, Any] = {
        "request_id": "req-1",
        "conversation_id": "1001",
        "user_id": "1",
        "user_message": "你好",
        "history": [{"role": "user", "content": "在吗"}, {"role": "assistant", "content": "在的"}],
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


async def test_streams_tokens_and_completes():
    llm = FakeLlm(["你", "好", "！"])
    events, final = await _run(llm)

    assert [e["type"] for e in events] == ["token", "token", "token"]
    assert "".join(e["delta"] for e in events) == "你好！"
    assert final["final_answer"] == "你好！"
    assert final["finish_reason"] == "completed"
    assert final["usage"]["prompt_tokens"] == 10
    roles = [m["role"] for m in llm.messages]
    assert roles == ["system", "user", "assistant", "user"]


async def test_stream_budget_never_exceeds_reply_max_chars():
    llm = FakeLlm(["一二三四五", "六七八"])
    events, final = await _run(llm, reply_max_chars=5)

    emitted = "".join(e["delta"] for e in events)
    assert len(emitted) == 5
    assert final["final_answer"] == emitted
    assert final["draft_answer"] == "一二三四五六七八"
    assert final["output_guard"]["truncated"] is True


async def test_upstream_error_degrades_to_fallback_text():
    llm = FakeLlm([], error=LlmError("LLM_UPSTREAM_ERROR", "boom"))
    events, final = await _run(llm)

    assert len(events) == 1
    assert events[0]["delta"] == FALLBACK_REPLY
    assert final["finish_reason"] == "degraded"
    assert final["degraded"] is True
    assert final["final_answer"] == FALLBACK_REPLY


async def test_quota_error_propagates_to_caller():
    llm = FakeLlm([], error=LlmError("LLM_QUOTA_EXCEEDED", "quota"))
    with pytest.raises(LlmError) as exc_info:
        await _run(llm)
    assert exc_info.value.code == "LLM_QUOTA_EXCEEDED"
