from typing import Any

from langgraph.graph import END, START, StateGraph

from app.config import Settings
from app.graph.nodes import AgentNodes
from app.graph.state import AgentState
from app.knowledge import KbRetriever
from app.llm import LlmClient
from app.tools import ToolClient

ROUTE_TO_NODE = {
    "knowledge": "knowledge",
    "order": "order",
    "product": "product",
    "activity": "activity",
    "recommend": "recommend",
    "after_sale": "after_sale",
}


def _after_input_guard(state: AgentState) -> str:
    guard = state.get("input_guard") or {}
    return "supervisor" if guard.get("passed", True) else "end"


def _after_memory_load(state: AgentState) -> str:
    if state.get("memory_command") is not None:
        return "end"
    return "supervisor"


def _after_supervisor(state: AgentState) -> str:
    intent: dict[str, Any] = state.get("intent") or {}
    route = intent.get("route")
    if route == "knowledge":
        return "retrieval_decision"
    if route in ("clarify", "handoff"):
        return route
    if route in ROUTE_TO_NODE:
        return ROUTE_TO_NODE[route]
    if route in ("chitchat", "composer", "abort"):
        return "composer"
    return "composer"


def _after_after_sale(state: AgentState) -> str:
    # 售后无政策依据/需人工时由 Handoff 节点统一收敛
    return "handoff" if state.get("handoff") else "composer"


def _after_retrieval_decision(state: AgentState) -> str:
    decision: dict[str, Any] = state.get("retrieval_decision") or {}
    return "knowledge" if decision.get("need", True) else "composer"


def build_graph(
    llm: LlmClient,
    settings: Settings,
    retriever: KbRetriever | None = None,
    tool_client: ToolClient | None = None,
    memory: Any | None = None,
):
    """START → InputGuard → MemoryLoad → Supervisor → (RetrievalDecision → Knowledge | 各子 Agent | Clarify | Handoff)
    → Composer → OutputGuard → END；AfterSale 无政策依据时转 Handoff。"""
    nodes = AgentNodes(llm, settings, retriever=retriever, tools=tool_client, memory=memory)
    graph = StateGraph(AgentState)

    graph.add_node("input_guard", nodes.input_guard)
    graph.add_node("memory_load", nodes.memory_load)
    graph.add_node("supervisor", nodes.supervisor)
    graph.add_node("retrieval_decision", nodes.retrieval_decision)
    graph.add_node("knowledge", nodes.knowledge)
    graph.add_node("order", nodes.order)
    graph.add_node("product", nodes.product)
    graph.add_node("activity", nodes.activity)
    graph.add_node("recommend", nodes.recommend)
    graph.add_node("after_sale", nodes.after_sale)
    graph.add_node("clarify", nodes.clarify)
    graph.add_node("handoff", nodes.handoff)
    graph.add_node("composer", nodes.composer)
    graph.add_node("output_guard", nodes.output_guard)

    graph.add_edge(START, "input_guard")
    graph.add_conditional_edges(
        "input_guard", _after_input_guard, {"supervisor": "memory_load", "end": END}
    )
    graph.add_conditional_edges(
        "memory_load", _after_memory_load, {"supervisor": "supervisor", "end": END}
    )
    graph.add_conditional_edges(
        "supervisor",
        _after_supervisor,
        {
            "retrieval_decision": "retrieval_decision",
            "order": "order",
            "product": "product",
            "activity": "activity",
            "recommend": "recommend",
            "after_sale": "after_sale",
            "clarify": "clarify",
            "handoff": "handoff",
            "composer": "composer",
        },
    )
    graph.add_conditional_edges(
        "retrieval_decision",
        _after_retrieval_decision,
        {"knowledge": "knowledge", "composer": "composer"},
    )
    graph.add_conditional_edges(
        "after_sale",
        _after_after_sale,
        {"composer": "composer", "handoff": "handoff"},
    )
    for node_name in ROUTE_TO_NODE.values():
        if node_name == "after_sale":
            continue
        graph.add_edge(node_name, "composer")
    graph.add_edge("clarify", "output_guard")
    graph.add_edge("handoff", "output_guard")
    graph.add_edge("composer", "output_guard")
    graph.add_edge("output_guard", END)

    return graph.compile()
