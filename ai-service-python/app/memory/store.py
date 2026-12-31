import json
import logging
from datetime import datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.config import Settings
from app.memory.models import LongMemory, ShortMemory

logger = logging.getLogger(__name__)

_LONG_COLUMNS = """
    memory_id, user_id, memory_type, memory_key, content, content_enc, sensitive, embedding,
    confidence, source_conversation_id, source_turn, valid_from, valid_until, pinned, retention,
    status, last_accessed_at, access_count, created_at, updated_at, expires_at, deleted_at
"""


class MemoryStore(Protocol):
    """记忆持久化抽象（全部方法按 user_id / conversation_id 过滤，保证隔离）。"""

    def get_short(self, conversation_id: str, user_id: str) -> ShortMemory | None: ...

    def upsert_short(self, memory: ShortMemory) -> None: ...

    def delete_short(self, conversation_id: str, user_id: str) -> None: ...

    def clear_short_user(self, user_id: str) -> int: ...

    def list_long(self, user_id: str) -> list[LongMemory]: ...

    def insert_long(self, memory: LongMemory) -> None: ...

    def update_long(self, memory: LongMemory) -> None: ...

    def soft_delete_long(self, user_id: str, memory_ids: list[str]) -> int: ...

    def clear_long(self, user_id: str) -> int: ...

    def touch_long(self, user_id: str, memory_ids: list[str]) -> None: ...

    def list_profile_audit(self, user_id: str, since: datetime) -> list[dict[str, Any]]: ...

    def insert_profile_audit(
        self,
        user_id: str,
        memory_key: str,
        action: str,
        before_value: str = "",
        after_value: str = "",
        request_id: str = "",
    ) -> None: ...


def vector_literal(vector: list[float] | None) -> str | None:
    if vector is None:
        return None
    return "[" + ",".join(f"{float(value):.6f}" for value in vector) + "]"


def _parse_vector(raw: Any) -> list[float] | None:
    if raw is None:
        return None
    if isinstance(raw, list):
        return [float(value) for value in raw]
    text = str(raw).strip()
    if not text.startswith("["):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list):
        return None
    return [float(value) for value in parsed]


def _row_to_long(row: tuple[Any, ...]) -> LongMemory:
    return LongMemory(
        memory_id=row[0],
        user_id=row[1],
        memory_type=row[2],
        memory_key=row[3],
        content=row[4] or "",
        content_enc=bytes(row[5]) if row[5] is not None else None,
        sensitive=bool(row[6]),
        embedding=_parse_vector(row[7]),
        confidence=float(row[8] or 0.0),
        source_conversation_id=row[9],
        source_turn=row[10],
        valid_from=row[11],
        valid_until=row[12],
        pinned=bool(row[13]),
        retention=row[14] or "normal",
        status=row[15] or "ACTIVE",
        last_accessed_at=row[16],
        access_count=int(row[17] or 0),
        created_at=row[18],
        updated_at=row[19],
        expires_at=row[20],
        deleted_at=row[21],
    )


class PgMemoryStore:
    """PostgreSQL 记忆存储（短期 conversation_memory + 长期 user_long_term_memory）。

    psycopg 同步调用由上层放到线程池执行，兼容 Windows 本地开发与 Linux 容器部署。
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(**self._settings.pg_kwargs())

    def get_short(self, conversation_id: str, user_id: str) -> ShortMemory | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT conversation_id, user_id, summary, slots, task_state, tool_summary, turn_count,
                       last_turn_at, expires_at, created_at, updated_at
                FROM conversation_memory
                WHERE conversation_id = %s AND user_id = %s AND expires_at > now()
                """,
                (conversation_id, user_id),
            ).fetchone()
        if row is None:
            return None
        return ShortMemory(
            conversation_id=row[0],
            user_id=row[1],
            summary=row[2] or "",
            slots=row[3] if isinstance(row[3], dict) else {},
            task_state=row[4] if isinstance(row[4], dict) else {},
            tool_summary=row[5] or "",
            turn_count=int(row[6] or 0),
            last_turn_at=row[7],
            expires_at=row[8],
            created_at=row[9],
            updated_at=row[10],
        )

    def upsert_short(self, memory: ShortMemory) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversation_memory (
                    conversation_id, user_id, summary, slots, task_state, tool_summary, turn_count,
                    last_turn_at, expires_at, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()))
                ON CONFLICT (conversation_id, user_id) DO UPDATE SET
                    summary = EXCLUDED.summary,
                    slots = EXCLUDED.slots,
                    task_state = EXCLUDED.task_state,
                    tool_summary = EXCLUDED.tool_summary,
                    turn_count = EXCLUDED.turn_count,
                    last_turn_at = EXCLUDED.last_turn_at,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    memory.conversation_id,
                    memory.user_id,
                    memory.summary,
                    Jsonb(memory.slots or {}),
                    Jsonb(memory.task_state or {}),
                    memory.tool_summary,
                    memory.turn_count,
                    memory.last_turn_at,
                    memory.expires_at,
                    memory.created_at,
                    memory.updated_at,
                ),
            )
            conn.commit()

    def delete_short(self, conversation_id: str, user_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM conversation_memory WHERE conversation_id = %s AND user_id = %s",
                (conversation_id, user_id),
            )
            conn.commit()

    def clear_short_user(self, user_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM conversation_memory WHERE user_id = %s", (user_id,))
            conn.commit()
            return int(cur.rowcount or 0)

    def list_long(self, user_id: str) -> list[LongMemory]:
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_LONG_COLUMNS} FROM user_long_term_memory "
                "WHERE user_id = %s AND status = 'ACTIVE' ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
        return [_row_to_long(row) for row in rows]

    def insert_long(self, memory: LongMemory) -> None:
        with self._connect() as conn:
            conn.execute(
                f"""
                INSERT INTO user_long_term_memory (
                    {_LONG_COLUMNS}
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    memory.memory_id,
                    memory.user_id,
                    memory.memory_type,
                    memory.memory_key,
                    memory.content,
                    memory.content_enc,
                    memory.sensitive,
                    vector_literal(memory.embedding),
                    memory.confidence,
                    memory.source_conversation_id,
                    memory.source_turn,
                    memory.valid_from,
                    memory.valid_until,
                    memory.pinned,
                    memory.retention,
                    memory.status,
                    memory.last_accessed_at,
                    memory.access_count,
                    memory.created_at,
                    memory.updated_at,
                    memory.expires_at,
                    memory.deleted_at,
                ),
            )
            conn.commit()

    def update_long(self, memory: LongMemory) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE user_long_term_memory SET
                    memory_type = %s,
                    memory_key = %s,
                    content = %s,
                    content_enc = %s,
                    sensitive = %s,
                    embedding = %s::vector,
                    confidence = %s,
                    source_conversation_id = %s,
                    source_turn = %s,
                    valid_from = %s,
                    valid_until = %s,
                    pinned = %s,
                    retention = %s,
                    updated_at = %s,
                    expires_at = %s
                WHERE user_id = %s AND memory_id = %s AND status = 'ACTIVE'
                """,
                (
                    memory.memory_type,
                    memory.memory_key,
                    memory.content,
                    memory.content_enc,
                    memory.sensitive,
                    vector_literal(memory.embedding),
                    memory.confidence,
                    memory.source_conversation_id,
                    memory.source_turn,
                    memory.valid_from,
                    memory.valid_until,
                    memory.pinned,
                    memory.retention,
                    memory.updated_at,
                    memory.expires_at,
                    memory.user_id,
                    memory.memory_id,
                ),
            )
            conn.commit()

    def list_profile_audit(self, user_id: str, since: datetime) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT memory_key, action, before_value, after_value, request_id, created_at
                FROM profile_change_audit
                WHERE user_id = %s AND created_at >= %s
                ORDER BY created_at ASC, id ASC
                """,
                (user_id, since),
            ).fetchall()
        return [
            {
                "memory_key": row[0],
                "action": row[1],
                "before_value": row[2] or "",
                "after_value": row[3] or "",
                "request_id": row[4] or "",
                "created_at": row[5],
            }
            for row in rows
        ]

    def insert_profile_audit(
        self,
        user_id: str,
        memory_key: str,
        action: str,
        before_value: str = "",
        after_value: str = "",
        request_id: str = "",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO profile_change_audit
                    (user_id, memory_key, action, before_value, after_value, request_id)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    str(user_id)[:64],
                    (memory_key or "")[:128],
                    (action or "")[:32],
                    before_value or "",
                    after_value or "",
                    (request_id or "")[:64] or None,
                ),
            )
            conn.commit()

    def soft_delete_long(self, user_id: str, memory_ids: list[str]) -> int:
        if not memory_ids:
            return 0
        now = datetime.now().astimezone()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE user_long_term_memory SET
                    status = 'DELETED',
                    deleted_at = %s,
                    content = '',
                    content_enc = NULL,
                    embedding = NULL,
                    updated_at = %s
                WHERE user_id = %s AND memory_id = ANY(%s) AND status = 'ACTIVE'
                """,
                (now, now, user_id, list(memory_ids)),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def clear_long(self, user_id: str) -> int:
        now = datetime.now().astimezone()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE user_long_term_memory SET
                    status = 'DELETED',
                    deleted_at = %s,
                    content = '',
                    content_enc = NULL,
                    embedding = NULL,
                    updated_at = %s
                WHERE user_id = %s AND status = 'ACTIVE'
                """,
                (now, now, user_id),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def touch_long(self, user_id: str, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        now = datetime.now().astimezone()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE user_long_term_memory
                SET last_accessed_at = %s, access_count = access_count + 1
                WHERE user_id = %s AND memory_id = ANY(%s) AND status = 'ACTIVE'
                """,
                (now, user_id, list(memory_ids)),
            )
            conn.commit()
