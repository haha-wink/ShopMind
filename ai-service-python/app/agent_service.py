import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import Settings
from app.llm import LlmError
from app.schemas import AgentRequest
from app.telemetry import TelemetryClient

logger = logging.getLogger(__name__)
SHANGHAI = timezone(timedelta(hours=8))


def _iso_now() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


def trim_history(
    history: list[dict[str, str]],
    *,
    max_turns: int = 20,
    token_budget: int = 6000,
    max_item_chars: int = 2000,
) -> list[dict[str, str]]:
    """上下文记忆防御性裁剪：最近 max_turns 轮（user+assistant），单条限长 + 总预算从最早轮次丢弃。"""
    cleaned: list[dict[str, str]] = []
    for turn in history or []:
        role = turn.get("role")
        content = str(turn.get("content") or "")[:max_item_chars]
        if role in ("user", "assistant") and content.strip():
            cleaned.append({"role": role, "content": content})
    turns: list[list[dict[str, str]]] = []
    for item in cleaned:
        if item["role"] == "user" or not turns:
            turns.append([item])
        else:
            turns[-1].append(item)
    if max_turns > 0:
        turns = turns[-max_turns:]
    kept: list[list[dict[str, str]]] = []
    used = 0
    for turn in reversed(turns):
        cost = sum(max(1, len(item["content"])) for item in turn)
        if kept and token_budget > 0 and used + cost > token_budget:
            break
        kept.append(turn)
        used += cost
    kept.reverse()
    return [item for turn in kept for item in turn]


class AgentService:
    """把 LangGraph 的流式执行转换为对外的 SSE 事件（token/citation/product_card/tool_status/done/error）。"""

    def __init__(
        self,
        graph: Any,
        settings: Settings,
        telemetry: TelemetryClient | None = None,
        memory: Any | None = None,
    ) -> None:
        self._graph = graph
        self._settings = settings
        self._telemetry = telemetry
        self._memory = memory

    async def stream(self, request: AgentRequest) -> AsyncIterator[str]:
        start = time.monotonic()
        seq = 0

        def frame(event: str, payload: dict[str, Any]) -> str:
            nonlocal seq
            seq += 1
            data = {"seq": seq, **payload}
            return f"id: {seq}\nevent: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        history = trim_history(
            [turn.model_dump() for turn in request.history],
            max_turns=self._settings.memory_history_max_turns,
            token_budget=self._settings.memory_history_token_budget,
        )
        initial: dict[str, Any] = {
            "request_id": request.request_id,
            "conversation_id": request.conversation_id,
            "user_id": request.user_id,
            "user_message": request.message,
            "history": history,
            "options": {
                "reply_max_chars": request.options.reply_max_chars,
                "max_steps": request.options.max_steps,
                "degrade_on_tool_error": request.options.degrade_on_tool_error,
            },
            "tool_calls": [],
            "degrade_reasons": [],
            "short_memory": {},
            "long_memories": [],
            "memory_command": None,
        }

        final_state: dict[str, Any] = {}
        llm_error: LlmError | None = None
        try:
            async for mode, chunk in self._graph.astream(initial, stream_mode=["custom", "values"]):
                if mode == "custom":
                    event_type = chunk.get("type")
                    if event_type == "token":
                        yield frame("token", {"delta": chunk.get("delta", "")})
                    elif event_type == "citation":
                        yield frame("citation", {"citations": chunk.get("citations", [])})
                    elif event_type == "product_card":
                        yield frame("product_card", {"products": chunk.get("products", [])})
                    elif event_type == "tool_status":
                        yield frame("tool_status", {k: v for k, v in chunk.items() if k != "type"})
                    elif event_type == "handoff":
                        yield frame("handoff", {k: v for k, v in chunk.items() if k != "type"})
                elif mode == "values":
                    final_state = chunk
        except LlmError as exc:
            llm_error = exc
        except Exception:  # noqa: BLE001
            logger.exception("agent graph failed requestId=%s", request.request_id)
            latency_ms = int((time.monotonic() - start) * 1000)
            yield frame(
                "error",
                {
                    "code": "INTERNAL_ERROR",
                    "message": "AI 服务内部异常，请稍后重试",
                    "requestId": request.request_id,
                    "retryable": True,
                },
            )
            self._report_llm(request, {}, latency_ms, "FAILED", "INTERNAL_ERROR")
            return

        latency_ms = int((time.monotonic() - start) * 1000)

        if llm_error is not None:
            known = ("LLM_QUOTA_EXCEEDED", "LLM_UPSTREAM_ERROR")
            code = llm_error.code if llm_error.code in known else "LLM_UPSTREAM_ERROR"
            message = (
                "模型配额已用尽，请联系管理员"
                if code == "LLM_QUOTA_EXCEEDED"
                else "模型服务暂时不可用，请稍后重试"
            )
            yield frame(
                "error",
                {
                    "code": code,
                    "message": message,
                    "requestId": request.request_id,
                    "retryable": code == "LLM_UPSTREAM_ERROR",
                },
            )
            self._report_llm(request, {}, latency_ms, "FAILED", code)
            return

        usage = final_state.get("usage") or {}
        payload_usage = {
            "promptTokens": int(usage.get("prompt_tokens", 0) or 0),
            "completionTokens": int(usage.get("completion_tokens", 0) or 0),
            "totalTokens": int(usage.get("total_tokens", 0) or 0),
        }
        finish_reason = final_state.get("finish_reason") or "completed"
        yield frame(
            "done",
            {
                "finishReason": finish_reason,
                "usage": payload_usage,
                "latencyMs": latency_ms,
            },
        )
        self._report_llm(request, payload_usage, latency_ms, "SUCCESS", None)
        self._report_tool_calls(request, final_state.get("tool_calls") or [])
        self._schedule_memory_write(request, final_state)

    def _schedule_memory_write(self, request: AgentRequest, final_state: dict[str, Any]) -> None:
        """回答结束后异步写入短期/长期记忆，不阻塞 SSE；失败只记录日志。"""
        if self._memory is None or not getattr(self._memory, "enabled", True):
            return
        if final_state.get("memory_command"):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("no running loop, skip memory write")
            return
        user_message = str(final_state.get("user_message") or request.message)
        assistant_answer = str(final_state.get("final_answer") or "")
        intent = final_state.get("intent") if isinstance(final_state.get("intent"), dict) else {}
        tool_calls = final_state.get("tool_calls") if isinstance(final_state.get("tool_calls"), list) else []
        finish_reason = str(final_state.get("finish_reason") or "completed")

        async def _run() -> None:
            try:
                await self._memory.after_turn(
                    user_id=request.user_id,
                    conversation_id=request.conversation_id,
                    request_id=request.request_id,
                    user_message=user_message,
                    assistant_answer=assistant_answer,
                    intent=intent,
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    command_handled=False,
                )
            except Exception:  # noqa: BLE001 - 记忆写入失败不影响回答
                logger.exception("async memory write failed requestId=%s", request.request_id)

        loop.create_task(_run())

    def _report_tool_calls(self, request: AgentRequest, tool_calls: list[dict[str, Any]]) -> None:
        if self._telemetry is None or not tool_calls:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("no running loop, skip tool telemetry report")
            return
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            item = {
                "requestId": request.request_id,
                "conversationId": request.conversation_id,
                "userId": request.user_id,
                "toolName": str(call.get("toolName") or "tool"),
                "argsJson": call.get("argsJson") if isinstance(call.get("argsJson"), dict) else {},
                "resultSummary": str(call.get("resultSummary") or ""),
                "status": "FAILED" if call.get("status") == "FAILED" else "SUCCESS",
                "errorCode": call.get("errorCode"),
                "latencyMs": int(call.get("latencyMs") or 0),
                "createdAt": str(call.get("createdAt") or _iso_now()),
            }
            loop.create_task(self._telemetry.report_tool_call(item))

    def _report_llm(
        self,
        request: AgentRequest,
        usage: dict[str, int],
        latency_ms: int,
        status: str,
        error_code: str | None,
    ) -> None:
        if self._telemetry is None:
            return
        item = {
            "requestId": request.request_id,
            "conversationId": request.conversation_id,
            "userId": request.user_id,
            "callType": "chat",
            "provider": self._settings.llm_provider,
            "model": self._settings.llm_model,
            "promptTokens": usage.get("promptTokens", 0),
            "completionTokens": usage.get("completionTokens", 0),
            "totalTokens": usage.get("totalTokens", 0),
            "latencyMs": latency_ms,
            "status": status,
            "errorCode": error_code,
            "createdAt": _iso_now(),
        }
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._telemetry.report_llm_call(item))
        except RuntimeError:
            logger.debug("no running loop, skip telemetry report")
