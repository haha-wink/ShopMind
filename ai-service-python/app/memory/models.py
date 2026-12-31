from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value is not None else None


@dataclass
class ShortMemory:
    """短期会话记忆（PG conversation_memory）。"""

    conversation_id: str
    user_id: str
    summary: str = ""
    slots: dict[str, Any] = field(default_factory=dict)
    task_state: dict[str, Any] = field(default_factory=dict)
    tool_summary: str = ""
    turn_count: int = 0
    last_turn_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def to_state(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "slots": dict(self.slots or {}),
            "taskState": dict(self.task_state or {}),
            "toolSummary": self.tool_summary,
            "turnCount": self.turn_count,
            "expiresAt": _iso(self.expires_at),
        }

    def to_prompt(self) -> str:
        parts: list[str] = []
        if self.summary.strip():
            parts.append(f"会话滚动摘要：\n{self.summary.strip()}")
        if self.slots:
            slot_text = "，".join(f"{key}={value}" for key, value in self.slots.items() if value not in (None, ""))
            if slot_text:
                parts.append(f"已确认槽位：{slot_text}")
        if self.task_state.get("lastRoute"):
            parts.append(f"最近任务：{self.task_state.get('lastRoute')}")
        if self.tool_summary.strip():
            parts.append(f"最近工具结果摘要：{self.tool_summary.strip()}")
        return "\n".join(parts)


@dataclass
class LongMemory:
    """长期用户记忆（PG user_long_term_memory）。"""

    memory_id: str
    user_id: str
    memory_type: str = "fact"
    memory_key: str = ""
    content: str = ""
    content_enc: bytes | None = None
    sensitive: bool = False
    embedding: list[float] | None = None
    confidence: float = 0.8
    source_conversation_id: str | None = None
    source_turn: str | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    pinned: bool = False
    retention: str = "normal"
    status: str = "ACTIVE"
    last_accessed_at: datetime | None = None
    access_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
    deleted_at: datetime | None = None
    score: float = 0.0

    def is_protected(self) -> bool:
        return bool(self.pinned) or self.retention == "explicit"

    def to_state(self) -> dict[str, Any]:
        return {
            "memoryId": self.memory_id,
            "memoryType": self.memory_type,
            "memoryKey": self.memory_key,
            "content": self.content,
            "confidence": round(float(self.confidence), 3),
            "sensitive": self.sensitive,
            "pinned": self.pinned,
            "retention": self.retention,
            "createdAt": _iso(self.created_at),
            "sourceConversationId": self.source_conversation_id,
            "score": round(float(self.score), 4),
        }


@dataclass
class MemoryCandidate:
    memory_type: str
    memory_key: str
    content: str
    confidence: float = 0.85
    pinned: bool = False
    retention: str = "normal"
    valid_from: datetime | None = None
    valid_until: datetime | None = None


@dataclass
class MemoryCommand:
    action: str  # remember | forget | clear | recall
    target: str = ""
    content: str = ""
    recall_kind: str = ""  # name | preference | previous | generic

    def to_state(self) -> dict[str, Any]:
        return {"action": self.action, "target": self.target, "content": self.content, "recallKind": self.recall_kind}


@dataclass
class MemoryDecision:
    need_long_term: bool
    query: str = ""
    reason: str = ""

    def to_state(self) -> dict[str, Any]:
        return {"needLongTerm": self.need_long_term, "query": self.query, "reason": self.reason}
