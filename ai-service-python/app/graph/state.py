import operator
from typing import Annotated, Any, TypedDict


class AgentState(TypedDict, total=False):
    """LangGraph State（P1 最小集，字段定义见 docs/architecture/langgraph-state.md）。"""

    # ---------- 输入区 ----------
    request_id: str
    conversation_id: str
    user_id: str
    user_message: str
    history: list[dict[str, str]]
    options: dict[str, Any]

    # ---------- 过程区 ----------
    input_guard: dict[str, Any]
    short_memory: dict[str, Any]
    profile_conflict: dict[str, Any]
    memory_decision: dict[str, Any]
    long_memories: list[dict[str, Any]]
    memory_command: dict[str, Any] | None
    intent: dict[str, Any]
    clarify: dict[str, Any] | None
    handoff: dict[str, Any] | None
    sub_agent: dict[str, Any]
    retrieval_decision: dict[str, Any]
    retrieval: dict[str, Any]
    order_result: dict[str, Any]
    product_result: dict[str, Any]
    activity_result: dict[str, Any]
    after_sale_result: dict[str, Any]
    tool_calls: Annotated[list[dict[str, Any]], operator.add]
    product_cards: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    degraded: bool
    degrade_reasons: Annotated[list[str], operator.add]

    # ---------- 输出区 ----------
    draft_answer: str
    final_answer: str
    output_guard: dict[str, Any]
    finish_reason: str
    usage: dict[str, int]
