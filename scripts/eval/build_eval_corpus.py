"""把独立评测语料写入隔离的 PostgreSQL 评测库（默认 shopmind_vector_eval）。

特点：
- 只操作独立的评测库，绝不影响业务库 shopmind_vector；
- 复用正文切块与 Embedding 配置（text-embedding-v3，1024 维）；
- 保留 effectiveFrom / effectiveUntil 元数据，让过期活动被检索过滤条件排除；
- 每次重建 kb_chunk 表，保证评测语料与 JSON 快照完全一致。

用法（仓库根目录）：
    ai-service-python\\.venv\\Scripts\\python.exe scripts\\eval\\build_eval_corpus.py
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "ai-service-python"))

import psycopg
from app.config import Settings
from app.embeddings import DashScopeEmbeddingClient
from app.knowledge import vector_literal

DEFAULT_DB = "shopmind_vector_eval"
SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;
DROP TABLE IF EXISTS kb_chunk;
CREATE TABLE kb_chunk (
    id          BIGSERIAL PRIMARY KEY,
    doc_id      BIGINT       NOT NULL,
    doc_no      VARCHAR(32)  NOT NULL,
    chunk_index INT          NOT NULL,
    title       VARCHAR(255) NOT NULL,
    content     TEXT         NOT NULL,
    token_count INT          NOT NULL DEFAULT 0,
    embedding   vector(1024) NULL,
    metadata    JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    UNIQUE (doc_no, chunk_index)
);
CREATE INDEX idx_kb_chunk_embedding ON kb_chunk USING hnsw (embedding vector_cosine_ops);
"""


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    """与 scripts/ingest_kb.py 一致的切块逻辑。"""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    if size <= 0:
        raise ValueError("chunk size 必须大于 0")
    overlap = max(0, min(overlap, size - 1))
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    step = size - overlap
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start += step
    return chunks


def build_metadata(doc: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "category": doc.get("category") or "",
        "sourceType": doc.get("sourceType") or "",
        "sourceUrl": doc.get("sourceUrl") or "eval://scripts/eval/rag_eval_corpus.json",
        "version": int(doc.get("version") or 1),
        "visibility": doc.get("visibility") or "PUBLIC",
        "status": doc.get("status") or "PUBLISHED",
    }
    if doc.get("effectiveFrom"):
        metadata["effectiveFrom"] = str(doc["effectiveFrom"])
    if doc.get("effectiveUntil"):
        metadata["effectiveUntil"] = str(doc["effectiveUntil"])
    if doc.get("updatedAt"):
        metadata["updatedAt"] = str(doc["updatedAt"])
    metadata["effectiveAt"] = str(
        doc.get("effectiveFrom") or doc.get("updatedAt") or "2026-12-31T00:00:00+08:00"
    )
    return metadata


def ensure_database(settings: Settings, dbname: str) -> None:
    admin_kwargs = settings.pg_kwargs()
    admin_kwargs["dbname"] = "postgres"
    with psycopg.connect(**admin_kwargs) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,))
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{dbname}"')
                print(f"[eval-corpus] created database {dbname}")
            else:
                print(f"[eval-corpus] reuse database {dbname}")


async def load_corpus(settings: Settings, corpus_path: Path, dbname: str) -> None:
    raw = corpus_path.read_text(encoding="utf-8")
    payload = json.loads(raw)
    docs = payload["docs"]
    if not docs:
        raise SystemExit("评测语料为空")

    chunks: list[dict[str, Any]] = []
    for doc in docs:
        pieces = chunk_text(doc.get("content") or "", settings.rag_chunk_size, settings.rag_chunk_overlap)
        if not pieces:
            continue
        for index, piece in enumerate(pieces):
            chunks.append(
                {
                    "doc": doc,
                    "chunk_index": index,
                    "content": piece,
                    "metadata": build_metadata(doc),
                }
            )

    embedder = DashScopeEmbeddingClient(settings)
    try:
        vectors = await embedder.embed([item["content"] for item in chunks])
    finally:
        await embedder.aclose()

    target_settings = settings.model_copy(update={"postgres_db": dbname})
    with psycopg.connect(**target_settings.pg_kwargs()) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        with conn.cursor() as cur:
            for item, vector in zip(chunks, vectors, strict=True):
                doc = item["doc"]
                cur.execute(
                    """
                    INSERT INTO kb_chunk (doc_id, doc_no, chunk_index, title, content, token_count, embedding, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s::jsonb)
                    """,
                    (
                        int(doc["doc_id"]),
                        doc["doc_no"],
                        item["chunk_index"],
                        doc.get("title") or doc["doc_no"],
                        item["content"],
                        len(item["content"]),
                        vector_literal(vector),
                        json.dumps(item["metadata"], ensure_ascii=False),
                    ),
                )
        conn.commit()

    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    print(
        f"[eval-corpus] loaded docs={len(docs)} chunks={len(chunks)} db={dbname} "
        f"corpus_sha256={digest}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="构建隔离的 RAG 评测语料库")
    parser.add_argument("--corpus", default=str(ROOT / "scripts/eval/rag_eval_corpus.json"))
    parser.add_argument("--db", default=DEFAULT_DB, help="评测专用 PostgreSQL 库名")
    args = parser.parse_args()

    settings = Settings()
    ensure_database(settings, args.db)
    asyncio.run(load_corpus(settings, Path(args.corpus), args.db))


if __name__ == "__main__":
    main()
