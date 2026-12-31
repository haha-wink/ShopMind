import asyncio
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Protocol

import httpx
import psycopg

from app.config import Settings
from app.embeddings import EmbeddingClient

logger = logging.getLogger(__name__)

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[a-zA-Z0-9]+")

# 检索前过滤：仅 PUBLISHED、PUBLIC、处于生效时间窗内的切片（过期活动/下架文档不进入候选）
ELIGIBLE_FILTER = """
    COALESCE(NULLIF(metadata->>'visibility', ''), 'PUBLIC') = 'PUBLIC'
    AND COALESCE(NULLIF(metadata->>'status', ''), 'PUBLISHED') = 'PUBLISHED'
    AND (metadata->>'effectiveFrom' IS NULL OR (metadata->>'effectiveFrom')::timestamptz <= now())
    AND (metadata->>'effectiveUntil' IS NULL OR (metadata->>'effectiveUntil')::timestamptz >= now())
"""


@dataclass
class RetrievedChunk:
    doc_id: str
    doc_no: str
    chunk_index: int
    title: str
    content: str
    score: float
    source: str = "vector"
    source_url: str = ""
    version: int = 1
    effective_at: str | None = None
    effective_from: str | None = None
    effective_until: str | None = None
    vector_score: float = 0.0
    bm25_score: float = 0.0
    fusion_score: float = 0.0
    rank_vector: int | None = None
    rank_bm25: int | None = None
    rerank_score: float | None = None


class KbRetriever(Protocol):
    async def retrieve(self, query: str, *, top_k: int | None = None) -> list[RetrievedChunk]: ...


class KbRetrievalError(Exception):
    """知识库检索不可用（数据库或 Embedding 均失败）。"""


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in vector) + "]"


def tokenize(text: str) -> list[str]:
    """轻量中文分词：中文按字符 bigram（单字保留），英文/数字按词小写。"""
    tokens: list[str] = []
    for match in TOKEN_RE.finditer(text or ""):
        segment = match.group(0)
        if CJK_RE.fullmatch(segment):
            if len(segment) == 1:
                tokens.append(segment)
            else:
                tokens.extend(segment[index : index + 2] for index in range(len(segment) - 1))
        else:
            tokens.append(segment.lower())
    return tokens


def bm25_scores(
    query: str,
    chunks: list[RetrievedChunk],
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[tuple[RetrievedChunk, float]]:
    """在候选切片集合上做 BM25 打分（标题+正文），返回分数 > 0 的降序结果。"""
    query_tokens = tokenize(query)
    if not query_tokens or not chunks:
        return []
    query_tf = Counter(query_tokens)
    doc_tokens = [tokenize(f"{chunk.title}\n{chunk.content}") for chunk in chunks]
    doc_count = len(chunks)
    avg_len = sum(len(tokens) for tokens in doc_tokens) / doc_count if doc_count else 1.0
    avg_len = avg_len or 1.0
    document_frequency: Counter[str] = Counter()
    for tokens in doc_tokens:
        for term in set(tokens):
            document_frequency[term] += 1
    scored: list[tuple[RetrievedChunk, float]] = []
    for chunk, tokens in zip(chunks, doc_tokens, strict=False):
        if not tokens:
            continue
        term_frequency = Counter(tokens)
        doc_len = len(tokens)
        score = 0.0
        for term, query_count in query_tf.items():
            freq = term_frequency.get(term, 0)
            if freq == 0:
                continue
            df = document_frequency.get(term, 0)
            idf = math.log(1.0 + (doc_count - df + 0.5) / (df + 0.5))
            denominator = freq + k1 * (1.0 - b + b * doc_len / avg_len)
            score += query_count * idf * (freq * (k1 + 1.0)) / denominator
        if score > 0:
            scored.append((chunk, score))
    scored.sort(key=lambda item: item[1], reverse=True)
    return scored


def _metadata_fields(metadata: Any) -> dict[str, Any]:
    data = metadata if isinstance(metadata, dict) else {}
    try:
        version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    effective_from = str(data.get("effectiveFrom")) if data.get("effectiveFrom") else None
    effective_until = str(data.get("effectiveUntil")) if data.get("effectiveUntil") else None
    effective_at = data.get("effectiveAt") or effective_from or data.get("updatedAt") or None
    return {
        "source_url": str(data.get("sourceUrl") or ""),
        "version": version,
        "effective_at": str(effective_at) if effective_at else None,
        "effective_from": effective_from,
        "effective_until": effective_until,
    }


def fuse_candidates(
    vector_hits: list[RetrievedChunk],
    bm25_hits: list[RetrievedChunk],
    *,
    vector_weight: float = 0.65,
    bm25_weight: float = 0.35,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """向量 + BM25 加权 RRF 融合去重。

    - 排序分：fusion_score = w_vec/(k+rank_vec) + w_bm25/(k+rank_bm25)
    - 阈值/展示分：score = max(向量余弦归一化, BM25 归一化)，Rerank 开启时会被 Rerank 分覆盖
    """
    merged: dict[tuple[str, int], dict[str, Any]] = {}
    for rank, chunk in enumerate(vector_hits, start=1):
        key = (chunk.doc_no, chunk.chunk_index)
        entry = merged.setdefault(key, {"base": chunk})
        entry["vector_chunk"] = chunk
        entry["vector_score"] = max(0.0, min(1.0, float(chunk.score)))
        entry["rank_vector"] = rank
    max_bm25 = max((max(0.0, float(chunk.score)) for chunk in bm25_hits), default=0.0)
    for rank, chunk in enumerate(bm25_hits, start=1):
        key = (chunk.doc_no, chunk.chunk_index)
        entry = merged.setdefault(key, {"base": chunk})
        entry["bm25_chunk"] = chunk
        entry["bm25_score"] = max(0.0, float(chunk.score))
        entry["bm25_norm"] = entry["bm25_score"] / max_bm25 if max_bm25 > 0 else 0.0
        entry["rank_bm25"] = rank

    fused: list[RetrievedChunk] = []
    for entry in merged.values():
        base: RetrievedChunk = entry.get("vector_chunk") or entry["base"]
        rank_vector = entry.get("rank_vector")
        rank_bm25 = entry.get("rank_bm25")
        fusion_score = 0.0
        if rank_vector is not None:
            fusion_score += vector_weight / (rrf_k + rank_vector)
        if rank_bm25 is not None:
            fusion_score += bm25_weight / (rrf_k + rank_bm25)
        vector_score = float(entry.get("vector_score", 0.0))
        bm25_score = float(entry.get("bm25_score", 0.0))
        bm25_norm = float(entry.get("bm25_norm", 0.0))
        if rank_vector is not None and rank_bm25 is not None:
            source = "hybrid"
        elif rank_vector is not None:
            source = "vector"
        else:
            source = "bm25"
        pre_score = max(vector_score, bm25_norm)
        fused.append(
            replace(
                base,
                score=round(pre_score, 6),
                source=source,
                vector_score=round(vector_score, 6),
                bm25_score=round(bm25_score, 6),
                fusion_score=round(fusion_score, 8),
                rank_vector=rank_vector,
                rank_bm25=rank_bm25,
            )
        )
    fused.sort(key=lambda item: (item.fusion_score, item.score), reverse=True)
    return fused


class DashScopeReranker:
    """DashScope gte-rerank-v2（P6 起默认开启，可通过 RERANK_ENABLED=false 关闭）。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(timeout=10.0)

    async def rerank(self, query: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        if not candidates:
            return []
        api_key = self._settings.effective_rerank_api_key
        if not api_key:
            raise RuntimeError("Rerank API Key 未配置")
        response = await self._client.post(
            self._settings.rerank_base_url,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": self._settings.rerank_model,
                "input": {"query": query, "documents": [item.content for item in candidates]},
                "parameters": {"return_documents": False},
            },
        )
        response.raise_for_status()
        results = response.json().get("output", {}).get("results") or []
        reranked: list[RetrievedChunk] = []
        for result in results:
            index = result.get("index")
            if not isinstance(index, int) or index < 0 or index >= len(candidates):
                continue
            original = candidates[index]
            score = max(0.0, min(1.0, float(result.get("relevance_score", 0.0))))
            reranked.append(replace(original, score=score, source="rerank", rerank_score=score))
        reranked.sort(key=lambda item: item.score, reverse=True)
        return reranked

    async def aclose(self) -> None:
        await self._client.aclose()


class PgKbRetriever:
    """混合检索：pgvector 向量召回 + 轻量 BM25（中文 bigram）→ RRF 融合去重 → 可选 Rerank → 阈值过滤。

    说明：psycopg 同步查询放在线程池执行，兼容 Windows 本地开发与 Linux 容器部署。
    """

    VECTOR_SQL = f"""
        SELECT doc_id::text, doc_no, chunk_index, title, content, metadata,
               1 - (embedding <=> %s::vector) AS score
        FROM kb_chunk
        WHERE embedding IS NOT NULL
          AND {ELIGIBLE_FILTER}
        ORDER BY embedding <=> %s::vector
        LIMIT %s
    """
    CANDIDATE_SQL = f"""
        SELECT doc_id::text, doc_no, chunk_index, title, content, metadata
        FROM kb_chunk
        WHERE {ELIGIBLE_FILTER}
        ORDER BY doc_no, chunk_index
    """

    def __init__(
        self,
        settings: Settings,
        embedder: EmbeddingClient,
        reranker: DashScopeReranker | None = None,
    ) -> None:
        self._settings = settings
        self._embedder = embedder
        if reranker is not None:
            self._reranker: DashScopeReranker | None = reranker
        else:
            self._reranker = DashScopeReranker(settings) if settings.rerank_enabled else None

    async def retrieve(self, query: str, *, top_k: int | None = None) -> list[RetrievedChunk]:
        query = (query or "").strip()
        if not query:
            return []
        limit = top_k or self._settings.rag_rerank_top_k

        vector_literal_value: str | None = None
        embedding_error: Exception | None = None
        try:
            vectors = await self._embedder.embed([query])
            vector_literal_value = vector_literal(vectors[0])
        except Exception as exc:  # noqa: BLE001 - 向量失败时退回 BM25 召回
            embedding_error = exc
            logger.warning("vector embedding failed, fallback to bm25: %s", exc)

        vector_hits, bm25_hits = await asyncio.to_thread(self._search_sync, query, vector_literal_value)
        if vector_literal_value is None and not bm25_hits:
            raise KbRetrievalError(f"Embedding 不可用且 BM25 无命中: {embedding_error}")

        fused = fuse_candidates(
            vector_hits,
            bm25_hits,
            vector_weight=self._settings.rag_vector_weight,
            bm25_weight=self._settings.rag_bm25_weight,
            rrf_k=self._settings.rag_rrf_k,
        )
        # 混合相关性阈值（Rerank 关闭或失败时即最终阈值）
        hybrid_threshold = self._settings.rag_score_threshold
        hybrid_filtered = [item for item in fused if item.score >= hybrid_threshold]

        rerank_applied = False
        filtered = hybrid_filtered
        if self._reranker is not None and hybrid_filtered:
            rerank_input = hybrid_filtered[: max(1, self._settings.rag_rerank_candidates)]
            try:
                reranked = await self._reranker.rerank(query, rerank_input)
                if reranked:
                    rerank_applied = True
                    min_rerank = self._settings.rag_rerank_min_score
                    filtered = [item for item in reranked if item.score >= min_rerank]
            except Exception as exc:  # noqa: BLE001 - Rerank 失败退化为混合检索排序
                logger.warning("rerank failed, fallback to hybrid score: %s", exc)

        logger.info(
            "rag retrieval query=%r mode=hybrid rerank_enabled=%s rerank_applied=%s "
            "vector_hits=%d bm25_hits=%d fused=%d hybrid_kept=%d kept=%d top_score=%.4f",
            query,
            self._settings.rerank_enabled,
            rerank_applied,
            len(vector_hits),
            len(bm25_hits),
            len(fused),
            len(hybrid_filtered),
            len(filtered),
            filtered[0].score if filtered else 0.0,
        )
        return filtered[:limit]

    def _search_sync(
        self,
        query: str,
        vector_literal_value: str | None,
    ) -> tuple[list[RetrievedChunk], list[RetrievedChunk]]:
        vector_hits: list[RetrievedChunk] = []
        bm25_hits: list[RetrievedChunk] = []
        with psycopg.connect(**self._settings.pg_kwargs()) as conn:
            eligible: list[RetrievedChunk] | None = None
            try:
                eligible = self._fetch_eligible(conn)
            except Exception as exc:  # noqa: BLE001
                logger.warning("fetch eligible chunks failed: %s", exc)
                if vector_literal_value is None:
                    raise KbRetrievalError(f"加载检索候选失败: {exc}") from exc
            if vector_literal_value is not None:
                try:
                    vector_hits = self._vector_search(conn, vector_literal_value)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("vector search failed: %s", exc)
            if eligible:
                bm25_hits = self._bm25_search(query, eligible)
            elif vector_literal_value is None:
                raise KbRetrievalError("无可用检索候选")
        return vector_hits, bm25_hits

    def _fetch_eligible(self, conn: psycopg.Connection) -> list[RetrievedChunk]:
        with conn.cursor() as cur:
            cur.execute(self.CANDIDATE_SQL)
            rows = cur.fetchall()
        return [self._row_to_chunk(row, score=0.0, source="bm25") for row in rows]

    def _vector_search(self, conn: psycopg.Connection, literal: str) -> list[RetrievedChunk]:
        with conn.cursor() as cur:
            cur.execute(self.VECTOR_SQL, (literal, literal, self._settings.rag_recall_top_k))
            rows = cur.fetchall()
        return [self._row_to_chunk(row, score=float(row[6]), source="vector") for row in rows]

    def _bm25_search(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        scored = bm25_scores(query, chunks)
        limit = max(1, self._settings.rag_recall_top_k)
        return [
            replace(chunk, score=round(score, 6), source="bm25", bm25_score=round(score, 6))
            for chunk, score in scored[:limit]
        ]

    @staticmethod
    def _row_to_chunk(row: tuple[Any, ...], *, score: float, source: str) -> RetrievedChunk:
        metadata = _metadata_fields(row[5])
        return RetrievedChunk(
            doc_id=str(row[0]),
            doc_no=str(row[1]),
            chunk_index=int(row[2]),
            title=str(row[3]),
            content=str(row[4]),
            score=score,
            source=source,
            **metadata,
        )
