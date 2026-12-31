"""P7 多 Agent 输入/输出契约、工具权限白名单与终止条件（见 docs/architecture/langgraph-state.md §2.5）。"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentName(StrEnum):
    SHOPPING = "shopping"
    ORDER = "order"
    AFTER_SALE = "after_sale"
    ACTIVITY = "activity"
    KNOWLEDGE = "knowledge"
    CLARIFY = "clarify"
    HANDOFF = "handoff"


class TerminationStatus(StrEnum):
    COMPLETED = "completed"
    CLARIFY = "clarify"
    HANDOFF = "handoff"
    DEGRADED = "degraded"
    REFUSED = "refused"
    NO_MATCH = "no_match"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"


class HandoffReasonCode(StrEnum):
    USER_REQUEST = "user_request"
    HIGH_RISK_AFTER_SALE = "high_risk_after_sale"
    REPEATED_FAILURE = "repeated_failure"
    LOW_CONFIDENCE = "low_confidence"
    TOOL_FAILURE = "tool_failure"
    PROFILE_CHURN = "profile_churn"
    REPEATED_QUESTION = "repeated_question"


# 每个子 Agent 可调用的业务工具白名单（在工具客户端层强校验，越权直接拒绝）
TOOL_WHITELISTS: dict[str, frozenset[str]] = {
    AgentName.SHOPPING.value: frozenset({"products.search", "products.categories", "kb.search"}),
    AgentName.ORDER.value: frozenset({"orders.list", "orders.detail", "orders.logistics"}),
    AgentName.AFTER_SALE.value: frozenset({"orders.detail", "orders.logistics", "kb.search", "handoff"}),
    # products.search 仅用于把商品关键词解析为 productId（活动工具按 productId 过滤），只读
    AgentName.ACTIVITY.value: frozenset({"activities.active", "activities.quote", "products.search", "kb.search"}),
    AgentName.KNOWLEDGE.value: frozenset({"kb.search"}),
    AgentName.CLARIFY.value: frozenset(),
    AgentName.HANDOFF.value: frozenset(),
}

# 单个子 Agent 单轮最多发起的工具调用次数（终止条件/防失控）
SUB_AGENT_MAX_STEPS: dict[str, int] = {
    AgentName.SHOPPING.value: 6,
    AgentName.ORDER.value: 4,
    AgentName.AFTER_SALE.value: 4,
    AgentName.ACTIVITY.value: 4,
    AgentName.KNOWLEDGE.value: 2,
    AgentName.CLARIFY.value: 1,
    AgentName.HANDOFF.value: 1,
}


def is_tool_allowed(agent: str, tool: str) -> bool:
    return tool in TOOL_WHITELISTS.get(str(agent or ""), frozenset())


class HandoffContact(BaseModel):
    model_config = ConfigDict(extra="ignore")

    label: str = "在线人工客服"
    channel: str = "App/网页「联系客服」入口"
    hours: str = "每日 9:00-21:00"


class HandoffPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reasonCode: str
    reason: str
    message: str
    contact: HandoffContact = Field(default_factory=HandoffContact)


class SubAgentBaseInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    request_id: str = ""
    conversation_id: str = ""
    user_id: str = ""
    message: str = ""
    route: str = ""
    slots: dict[str, Any] = Field(default_factory=dict)
    rewritten_query: str = ""


class SubAgentBaseOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    agent: str
    status: str
    steps: int = 0
    degraded: bool = False
    denied_tools: list[str] = Field(default_factory=list)


class ShoppingAgentInput(SubAgentBaseInput):
    product_keyword: str = ""
    preferences: list[str] = Field(default_factory=list)


class ShoppingAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.SHOPPING.value
    status: Literal["completed", "no_match", "clarify", "unavailable"] = "completed"
    facts: str = ""
    product_cards: list[dict[str, Any]] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)
    catalog_url: str = ""


class OrderAgentInput(SubAgentBaseInput):
    order_no: str = ""
    tracking_no: str = ""
    time_ref: str = ""


class OrderAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.ORDER.value
    status: Literal["found", "not_found", "list", "empty", "unavailable"] = "unavailable"
    order_result: dict[str, Any] = Field(default_factory=dict)
    order_url: str | None = None


class AfterSaleAgentInput(SubAgentBaseInput):
    order_no: str = ""
    issue_type: str = "OTHER"


class AfterSaleAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.AFTER_SALE.value
    status: Literal["completed", "handoff", "unavailable"] = "unavailable"
    issue_type: str = "OTHER"
    order_no: str | None = None
    order_facts: str = ""
    after_sale_url: str | None = None
    missing_order_no: bool = False
    handoff: HandoffPayload | None = None


class ActivityAgentInput(SubAgentBaseInput):
    product_keyword: str = ""
    amount: str = ""


class ActivityAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.ACTIVITY.value
    status: Literal["ok", "unavailable"] = "unavailable"
    activity_result: dict[str, Any] = Field(default_factory=dict)


class KnowledgeAgentInput(SubAgentBaseInput):
    query: str = ""


class KnowledgeAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.KNOWLEDGE.value
    status: Literal["completed", "refused", "unavailable"] = "refused"
    citations: list[dict[str, Any]] = Field(default_factory=list)
    hit_count: int = 0


class ClarifyAgentInput(SubAgentBaseInput):
    reason: str = "low_confidence"
    question: str = ""


class ClarifyAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.CLARIFY.value
    status: Literal["clarify"] = "clarify"
    question: str = ""
    clarify_count: int = 1


class HandoffAgentInput(SubAgentBaseInput):
    reason_code: str = HandoffReasonCode.LOW_CONFIDENCE.value
    reason: str = ""


class HandoffAgentOutput(SubAgentBaseOutput):
    agent: str = AgentName.HANDOFF.value
    status: Literal["handoff"] = "handoff"
    payload: HandoffPayload
