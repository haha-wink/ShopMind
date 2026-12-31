"""知识库入库脚本（P2 / P4 增量）：MySQL kb_document → 切块 → text-embedding-v3 → PG kb_chunk → 回写索引状态。

用法（在仓库根目录执行）：
    ai-service-python\\.venv\\Scripts\\python.exe scripts\\ingest_kb.py
或：
    cd ai-service-python
    uv run python ../scripts/ingest_kb.py

说明：
- 通过 Java 内部接口拉取全部文档（HMAC 鉴权，status=ALL），不直接连 MySQL；
- 仅索引 PUBLISHED 文档；非 PUBLISHED（ARCHIVED/DRAFT）文档会清理其 PG 切片（P4：活动过期/下架）；
- 按 content_hash + 切片数判断是否需要重算；内容未变但 metadata（version/sourceUrl/effectiveFrom/effectiveUntil/visibility）
  变化时仅更新切片 metadata；--force 强制重建；
- Embedding 每批 ≤10 条，失败按 1s/2s/4s 退避重试，并校验 1024 维；
- 每个文档在 PG 单事务内按 doc_no 替换切片，成功后回写 chunk_count / content_hash。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ai-service-python"))

from app.config import Settings  # noqa: E402
from app.security import sign  # noqa: E402

EMBEDDING_BATCH_SIZE = 10
EMBEDDING_MAX_ATTEMPTS = 4


def signed_headers(settings: Settings, request_id: str, raw_body: bytes = b"") -> dict[str, str]:
    timestamp = str(int(time.time() * 1000))
    return {
        "X-Internal-Token": settings.internal_api_token,
        "X-Request-Id": request_id,
        "X-Timestamp": timestamp,
        "X-Signature": sign(settings.internal_hmac_secret, timestamp, request_id, raw_body),
    }


def fetch_documents(client: httpx.Client, settings: Settings) -> list[dict[str, Any]]:
    url = settings.java_internal_base_url.rstrip("/") + "/internal/v1/kb/documents"
    request_id = str(uuid.uuid4())
    response = client.get(url, params={"status": "ALL"}, headers=signed_headers(settings, request_id))
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != "OK":
        raise RuntimeError(f"拉取文档失败: {payload}")
    return list(payload["data"]["items"])


def build_metadata(doc: dict[str, Any]) -> dict[str, Any]:
    """写入 PG kb_chunk.metadata 的检索元数据（P4/P6）。"""
    metadata: dict[str, Any] = {
        "category": doc.get("category") or "",
        "sourceType": doc.get("sourceType") or "",
        "sourceUrl": doc.get("sourceUrl") or "",
        "version": int(doc.get("version") or 1),
        "visibility": doc.get("visibility") or "PUBLIC",
        "status": str(doc.get("status") or "PUBLISHED").upper(),
    }
    if doc.get("effectiveFrom"):
        metadata["effectiveFrom"] = str(doc["effectiveFrom"])
    if doc.get("effectiveUntil"):
        metadata["effectiveUntil"] = str(doc["effectiveUntil"])
    if doc.get("updatedAt"):
        metadata["updatedAt"] = str(doc["updatedAt"])
    effective_at = doc.get("effectiveFrom") or doc.get("updatedAt")
    if effective_at:
        metadata["effectiveAt"] = str(effective_at)
    return metadata


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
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


def embed_batch(client: httpx.Client, settings: Settings, texts: list[str]) -> list[list[float]]:
    api_key = settings.effective_embedding_api_key
    if not api_key:
        raise RuntimeError("Embedding API Key 未配置")
    url = settings.embedding_base_url.rstrip("/") + "/embeddings"
    last_error: Exception | None = None
    for attempt in range(EMBEDDING_MAX_ATTEMPTS):
        try:
            response = client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": settings.embedding_model,
                    "input": texts,
                    "dimensions": settings.embedding_dimension,
                },
            )
            if response.status_code == 429 or response.status_code >= 500:
                raise RuntimeError(f"status={response.status_code} body={response.text[:200]}")
            response.raise_for_status()
            data = response.json().get("data") or []
            ordered = [item["embedding"] for item in sorted(data, key=lambda item: item.get("index", 0))]
            if len(ordered) != len(texts):
                raise RuntimeError(f"embedding 数量不匹配: {len(ordered)} != {len(texts)}")
            for vector in ordered:
                if len(vector) != settings.embedding_dimension:
                    raise RuntimeError(f"embedding 维度不匹配: {len(vector)} != {settings.embedding_dimension}")
            return ordered
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < EMBEDDING_MAX_ATTEMPTS - 1:
                time.sleep(2**attempt)
    raise RuntimeError(f"embedding 失败（重试 {EMBEDDING_MAX_ATTEMPTS} 次）: {last_error}")


def embed_texts(client: httpx.Client, settings: Settings, texts: list[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = texts[start : start + EMBEDDING_BATCH_SIZE]
        vectors.extend(embed_batch(client, settings, batch))
    return vectors


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


def pg_chunk_count(conn: psycopg.Connection, doc_no: str) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM kb_chunk WHERE doc_no = %s", (doc_no,))
        row = cur.fetchone()
    return int(row[0]) if row else 0


def existing_metadata(conn: psycopg.Connection, doc_no: str) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute("SELECT metadata FROM kb_chunk WHERE doc_no = %s LIMIT 1", (doc_no,))
        row = cur.fetchone()
    if not row or not isinstance(row[0], dict):
        return None
    return row[0]


def replace_chunks(
    conn: psycopg.Connection,
    doc: dict[str, Any],
    chunks: list[str],
    vectors: list[list[float]],
    metadata: dict[str, Any],
) -> None:
    metadata_json = json.dumps(metadata, ensure_ascii=False)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM kb_chunk WHERE doc_no = %s", (doc["docNo"],))
        for index, (content, vector) in enumerate(zip(chunks, vectors)):
            cur.execute(
                """
                INSERT INTO kb_chunk (doc_id, doc_no, chunk_index, title, content, token_count, embedding, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s::jsonb)
                """,
                (
                    int(doc["docId"]),
                    doc["docNo"],
                    index,
                    doc.get("title") or doc["docNo"],
                    content,
                    len(content),
                    vector_literal(vector),
                    metadata_json,
                ),
            )
    conn.commit()


def update_chunk_metadata(conn: psycopg.Connection, doc_no: str, metadata: dict[str, Any]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE kb_chunk SET metadata = %s::jsonb WHERE doc_no = %s",
            (json.dumps(metadata, ensure_ascii=False), doc_no),
        )
    conn.commit()


def delete_chunks(conn: psycopg.Connection, doc_no: str) -> int:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM kb_chunk WHERE doc_no = %s", (doc_no,))
        deleted = cur.rowcount or 0
    conn.commit()
    return int(deleted)


def mark_indexed(client: httpx.Client, settings: Settings, doc_no: str, chunk_count: int, content_hash: str) -> None:
    url = (
        settings.java_internal_base_url.rstrip("/")
        + f"/internal/v1/kb/documents/{doc_no}/chunks-indexed"
    )
    raw = json.dumps({"chunkCount": chunk_count, "contentHash": content_hash}, ensure_ascii=False).encode("utf-8")
    request_id = str(uuid.uuid4())
    headers = {"Content-Type": "application/json", **signed_headers(settings, request_id, raw)}
    response = client.post(url, content=raw, headers=headers)
    response.raise_for_status()


def sync_documents(
    client: httpx.Client,
    settings: Settings,
    conn: psycopg.Connection,
    *,
    force: bool = False,
    doc_no_filter: str = "",
) -> dict[str, int]:
    """拉取全部文档并同步 PG 切片：PUBLISHED 增量入库，非 PUBLISHED 清理切片。"""
    stats = {"indexed": 0, "skipped": 0, "failed": 0, "removed": 0}
    docs = fetch_documents(client, settings)
    if doc_no_filter:
        docs = [doc for doc in docs if doc.get("docNo") == doc_no_filter]
    print(f"[ingest-kb] fetched {len(docs)} document(s) (status=ALL)")
    for doc in docs:
        doc_no = doc["docNo"]
        status = str(doc.get("status") or "").upper()
        try:
            if status != "PUBLISHED":
                deleted = delete_chunks(conn, doc_no)
                if deleted:
                    stats["removed"] += 1
                    print(f"[ingest-kb] removed {doc_no}: status={status} ({deleted} chunks)")
                else:
                    stats["skipped"] += 1
                continue
            content = doc.get("content") or ""
            content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            chunks = chunk_text(content, settings.rag_chunk_size, settings.rag_chunk_overlap)
            if not chunks:
                print(f"[ingest-kb] skip {doc_no}: empty content")
                stats["skipped"] += 1
                continue
            metadata = build_metadata(doc)
            existing_count = pg_chunk_count(conn, doc_no)
            if (
                not force
                and doc.get("contentHash") == content_hash
                and existing_count == len(chunks)
            ):
                if existing_metadata(conn, doc_no) == metadata:
                    print(f"[ingest-kb] skip {doc_no}: unchanged (hash matched, {existing_count} chunks)")
                    stats["skipped"] += 1
                    continue
                update_chunk_metadata(conn, doc_no, metadata)
                mark_indexed(client, settings, doc_no, len(chunks), content_hash)
                stats["indexed"] += 1
                print(f"[ingest-kb] metadata updated {doc_no} ({doc.get('title')})")
                continue
            vectors = embed_texts(client, settings, chunks)
            replace_chunks(conn, doc, chunks, vectors, metadata)
            mark_indexed(client, settings, doc_no, len(chunks), content_hash)
            stats["indexed"] += 1
            print(f"[ingest-kb] indexed {doc_no} ({doc.get('title')}): {len(chunks)} chunk(s)")
        except Exception as exc:  # noqa: BLE001 - 单文档失败不阻塞其它文档
            conn.rollback()
            stats["failed"] += 1
            print(f"[ingest-kb] FAILED {doc_no}: {exc}", file=sys.stderr)
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="ShopMind 知识库切片与向量入库")
    parser.add_argument("--force", action="store_true", help="忽略 content_hash 检查，强制重建所有文档")
    parser.add_argument("--doc-no", default="", help="只处理指定 docNo，例如 KB-0001")
    args = parser.parse_args()

    settings = Settings()
    with httpx.Client(timeout=30.0) as client, psycopg.connect(**settings.pg_kwargs()) as conn:
        stats = sync_documents(client, settings, conn, force=args.force, doc_no_filter=args.doc_no)
    print(
        "[ingest-kb] done indexed={indexed} skipped={skipped} removed={removed} failed={failed}".format(**stats)
    )
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
