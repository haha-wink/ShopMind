"""RAG 检索链路量化评测脚本。

默认在隔离评测库 shopmind_vector_eval 上，对 81 篇评测语料 / 225 条自然口语问题运行：
- hybrid_rerank     默认在线链路：向量 + BM25 → RRF → 阈值 → Rerank → 阈值 → Top K
- hybrid_no_rerank  关闭 Rerank 的混合检索
- vector_only       仅向量召回（按同一阈值过滤）
- bm25_only         仅 BM25 召回（按归一化分与同一阈值过滤）

评测统一使用生产 Top K = 5，不调用生成 LLM；输出：
- Markdown 报告（默认 docs/eval/rag-v2-report.md）
- 原始逐题 JSON（默认 docs/eval/rag-v2-results.json，含语料/问题 SHA-256 指纹）

前置：先执行 scripts/eval/build_eval_corpus.py 构建隔离评测库。
用法（仓库根目录）：
    ai-service-python/.venv/Scripts/python.exe scripts/eval_rag.py
或：
    cd ai-service-python && uv run python ../scripts/eval_rag.py
复核：
    ai-service-python/.venv/Scripts/python.exe scripts/eval/verify_rag_eval.py
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ai-service-python"))

import psycopg
from app.config import Settings, get_settings
from app.embeddings import DashScopeEmbeddingClient, EmbeddingClient
from app.knowledge import PgKbRetriever, RetrievedChunk, vector_literal

ALL_MODES = ("hybrid_rerank", "hybrid_no_rerank", "vector_only", "bm25_only")
MODE_LABELS = {
    "hybrid_rerank": "混合检索 + Rerank（默认在线）",
    "hybrid_no_rerank": "混合检索（关闭 Rerank）",
    "vector_only": "仅向量召回",
    "bm25_only": "仅 BM25 召回",
}


class CachingEmbedder:
    """复用查询向量，避免不同消融配置重复请求 Embedding API。"""

    def __init__(self, inner: EmbeddingClient) -> None:
        self._inner = inner
        self._cache: dict[str, list[float]] = {}

    async def embed(self, texts: list[str]) -> list[list[float]]:
        missing = [text for text in texts if text not in self._cache]
        if missing:
            vectors = await self._inner.embed(missing)
            for text, vector in zip(missing, vectors, strict=False):
                self._cache[text] = vector
        return [self._cache[text] for text in texts]

    async def aclose(self) -> None:
        close = getattr(self._inner, "aclose", None)
        if close is not None:
            await close()


class RagEvaluator:
    def __init__(self, settings: Settings, top_k: int = 10) -> None:
        self.settings = settings
        self.top_k = top_k
        self.embedder = CachingEmbedder(DashScopeEmbeddingClient(settings))
        online_settings = settings.model_copy(update={"rerank_enabled": True, "rag_rerank_top_k": top_k})
        self.hybrid_rerank = PgKbRetriever(online_settings, self.embedder)
        offline_settings = settings.model_copy(update={"rerank_enabled": False, "rag_rerank_top_k": top_k})
        self.hybrid_no_rerank = PgKbRetriever(offline_settings, self.embedder)

    async def run_mode(self, mode: str, query: str) -> tuple[list[RetrievedChunk], float, bool]:
        start = time.perf_counter()
        rerank_applied = False
        if mode == "hybrid_rerank":
            chunks = await self.hybrid_rerank.retrieve(query)
            rerank_applied = any(chunk.source == "rerank" for chunk in chunks)
        elif mode == "hybrid_no_rerank":
            chunks = await self.hybrid_no_rerank.retrieve(query)
        elif mode in {"vector_only", "bm25_only"}:
            chunks = await self._run_single_recall(mode, query)
        else:
            raise ValueError(f"未知模式: {mode}")
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return chunks, elapsed_ms, rerank_applied

    async def _run_single_recall(self, mode: str, query: str) -> list[RetrievedChunk]:
        vectors = await self.embedder.embed([query])
        literal = vector_literal(vectors[0])
        vector_hits, bm25_hits = await asyncio.to_thread(self.hybrid_rerank._search_sync, query, literal)
        threshold = self.settings.rag_score_threshold
        limit = self.top_k
        if mode == "vector_only":
            filtered = [chunk for chunk in vector_hits if chunk.score >= threshold]
            return filtered[:limit]
        max_bm25 = max((max(0.0, chunk.score) for chunk in bm25_hits), default=0.0)
        if max_bm25 <= 0:
            return []
        filtered = [chunk for chunk in bm25_hits if chunk.score / max_bm25 >= threshold]
        return filtered[:limit]

    async def aclose(self) -> None:
        for retriever in (self.hybrid_rerank, self.hybrid_no_rerank):
            reranker = getattr(retriever, "_reranker", None)
            if reranker is not None:
                await reranker.aclose()
        await self.embedder.aclose()


def ranked_docs(chunks: list[RetrievedChunk], top_k: int = 5) -> list[str]:
    docs: list[str] = []
    for chunk in chunks:
        if chunk.doc_no not in docs:
            docs.append(chunk.doc_no)
        if len(docs) >= top_k:
            break
    return docs


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * pct) - 1))
    return ordered[index]


def metrics_for(
    rows: list[dict[str, Any]],
    results: dict[str, dict[str, Any]],
    k_values: tuple[int, ...] = (1, 3, 5),
) -> dict[str, Any]:
    answerable = [row for row in rows if row["expected_docs"]]
    negatives = [row for row in rows if not row["expected_docs"]]
    hit = {k: 0.0 for k in k_values}
    recall = {k: 0.0 for k in k_values}
    mrr5 = 0.0
    ndcg5 = 0.0
    top1_exact_total = 0
    top1_exact_hits = 0
    for row in answerable:
        expected = list(dict.fromkeys(row["expected_docs"]))
        docs = results[row["id"]]["docs"]
        for k in k_values:
            top = docs[:k]
            if any(doc in expected for doc in top):
                hit[k] += 1.0
            recall[k] += len(set(expected) & set(top)) / len(expected)
        first_rank = next((index + 1 for index, doc in enumerate(docs) if doc in expected), None)
        if first_rank is not None and first_rank <= 5:
            mrr5 += 1.0 / first_rank
        dcg = sum(1.0 / math.log2(index + 2) for index, doc in enumerate(docs[:5]) if doc in expected)
        idcg = sum(1.0 / math.log2(index + 2) for index in range(min(len(expected), 5)))
        ndcg5 += dcg / idcg if idcg > 0 else 0.0
        if len(expected) == 1:
            top1_exact_total += 1
            if docs and docs[0] == expected[0]:
                top1_exact_hits += 1
    total_a = max(1, len(answerable))
    negative_empty = sum(1 for row in negatives if not results[row["id"]]["docs"])
    latencies = [float(results[row["id"]]["latency_ms"]) for row in rows]
    metrics: dict[str, Any] = {
        "answerable_total": len(answerable),
        "negative_total": len(negatives),
    }
    for k in k_values:
        metrics[f"hit@{k}"] = round(hit[k] / total_a, 4)
        metrics[f"recall@{k}"] = round(recall[k] / total_a, 4)
    metrics.update(
        {
            "mrr@5": round(mrr5 / total_a, 4),
            "ndcg@5": round(ndcg5 / total_a, 4),
            "single_label_top1_accuracy": round(top1_exact_hits / max(1, top1_exact_total), 4),
            "negative_empty_rate": round(negative_empty / max(1, len(negatives)), 4),
            "negative_false_positive_rate": round(1 - negative_empty / max(1, len(negatives)), 4),
            "latency_ms_mean": round(statistics.fmean(latencies), 1) if latencies else 0.0,
            "latency_ms_p50": round(percentile(latencies, 0.5), 1),
            "latency_ms_p95": round(percentile(latencies, 0.95), 1),
        }
    )
    return metrics


def category_metrics(
    rows: list[dict[str, Any]],
    results: dict[str, dict[str, Any]],
    k_values: tuple[int, ...] = (1, 3, 5),
) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["category"]].append(row)
    output: list[dict[str, Any]] = []
    for category, group in grouped.items():
        metrics = metrics_for(group, results, k_values)
        output.append({"category": category, "total": len(group), **metrics})
    return output


def doc_coverage(rows: list[dict[str, Any]], results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, int]] = {}
    for row in rows:
        expected = row["expected_docs"]
        if not expected:
            continue
        docs = results[row["id"]]["docs"]
        for doc_no in expected:
            item = stats.setdefault(doc_no, {"expected": 0, "hit@1": 0, "hit@5": 0})
            item["expected"] += 1
            if docs[:1] and docs[0] == doc_no:
                item["hit@1"] += 1
            if doc_no in docs[:5]:
                item["hit@5"] += 1
    return [
        {
            "doc_no": doc_no,
            **values,
            "hit@1_rate": round(values["hit@1"] / values["expected"], 4),
            "hit@5_rate": round(values["hit@5"] / values["expected"], 4),
        }
        for doc_no, values in sorted(stats.items())
    ]


def rerank_threshold_sensitivity(
    rows: list[dict[str, Any]],
    results: dict[str, dict[str, Any]],
    thresholds: tuple[float, ...] = (0.08, 0.10, 0.12, 0.14, 0.15, 0.16, 0.18, 0.20),
) -> list[dict[str, Any]]:
    """基于已返回的 Rerank 分数离线重算不同阈值下的指标（Top K=5，仅用于观察趋势）。"""
    answerable = [row for row in rows if row["expected_docs"]]
    negatives = [row for row in rows if not row["expected_docs"]]
    output: list[dict[str, Any]] = []
    for threshold in thresholds:
        docs_map: dict[str, list[str]] = {}
        for row in rows:
            chunks = [
                chunk
                for chunk in results.get(row["id"], {}).get("chunks", [])
                if chunk.get("rerank_score") is not None and float(chunk["rerank_score"]) >= threshold
            ][:5]
            docs: list[str] = []
            for chunk in chunks:
                if chunk["doc_no"] not in docs:
                    docs.append(chunk["doc_no"])
            docs_map[row["id"]] = docs
        hit1 = hit5 = recall5 = mrr5 = 0.0
        for row in answerable:
            expected = list(dict.fromkeys(row["expected_docs"]))
            docs = docs_map[row["id"]]
            if docs[:1] and docs[0] in expected:
                hit1 += 1.0
            if any(doc in expected for doc in docs[:5]):
                hit5 += 1.0
            recall5 += len(set(expected) & set(docs[:5])) / len(expected)
            rank = next((index + 1 for index, doc in enumerate(docs[:5]) if doc in expected), None)
            if rank is not None:
                mrr5 += 1.0 / rank
        total_a = max(1, len(answerable))
        neg_empty = sum(1 for row in negatives if not docs_map[row["id"]])
        output.append(
            {
                "threshold": threshold,
                "hit@1": round(hit1 / total_a, 4),
                "hit@5": round(hit5 / total_a, 4),
                "recall@5": round(recall5 / total_a, 4),
                "mrr@5": round(mrr5 / total_a, 4),
                "negative_empty_rate": round(neg_empty / max(1, len(negatives)), 4),
            }
        )
    return output


def corpus_stats(settings: Settings) -> dict[str, Any]:
    with psycopg.connect(**settings.pg_kwargs()) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*), count(DISTINCT doc_no) FROM kb_chunk")
        chunks, docs = cur.fetchone()
        cur.execute(
            """
            SELECT count(DISTINCT doc_no) FROM kb_chunk
            WHERE metadata->>'effectiveUntil' IS NOT NULL
              AND (metadata->>'effectiveUntil')::timestamptz < now()
            """
        )
        expired_docs = int(cur.fetchone()[0] or 0)
        cur.execute("SELECT doc_no FROM kb_chunk ORDER BY doc_no")
        doc_nos = [row[0] for row in cur.fetchall()]
    return {
        "database": settings.postgres_db,
        "chunk_count": int(chunks),
        "doc_count": int(docs),
        "expired_doc_count": expired_docs,
        "doc_nos": doc_nos,
    }


def public_settings(settings: Settings, top_k: int) -> dict[str, Any]:
    return {
        "postgres_db": settings.postgres_db,
        "embedding_model": settings.embedding_model,
        "embedding_dimension": settings.embedding_dimension,
        "rerank_model": settings.rerank_model,
        "rerank_enabled": True,
        "rag_chunk_size": settings.rag_chunk_size,
        "rag_chunk_overlap": settings.rag_chunk_overlap,
        "rag_recall_top_k": settings.rag_recall_top_k,
        "rag_rerank_top_k": top_k,
        "production_rag_rerank_top_k": settings.rag_rerank_top_k,
        "rag_rerank_candidates": settings.rag_rerank_candidates,
        "rag_score_threshold": settings.rag_score_threshold,
        "rag_rerank_min_score": settings.rag_rerank_min_score,
        "rag_vector_weight": settings.rag_vector_weight,
        "rag_bm25_weight": settings.rag_bm25_weight,
        "rag_rrf_k": settings.rag_rrf_k,
        "rag_context_max_chars": settings.rag_context_max_chars,
    }


def serialize_chunk(chunk: RetrievedChunk) -> dict[str, Any]:
    return {
        "doc_no": chunk.doc_no,
        "chunk_index": chunk.chunk_index,
        "title": chunk.title,
        "score": round(float(chunk.score), 6),
        "source": chunk.source,
        "vector_score": round(float(chunk.vector_score), 6),
        "bm25_score": round(float(chunk.bm25_score), 6),
        "fusion_score": round(float(chunk.fusion_score), 8),
        "rank_vector": chunk.rank_vector,
        "rank_bm25": chunk.rank_bm25,
        "rerank_score": round(float(chunk.rerank_score), 6) if chunk.rerank_score is not None else None,
    }


def failure_hit(docs: list[str], expected: list[str], k: int = 5) -> bool:
    return not any(doc in expected for doc in docs[:k])


def build_report(
    dataset_name: str,
    rows: list[dict[str, Any]],
    corpus: dict[str, Any],
    settings_snapshot: dict[str, Any],
    summaries: dict[str, dict[str, Any]],
    categories: dict[str, list[dict[str, Any]]],
    coverage: dict[str, list[dict[str, Any]]],
    threshold_rows: list[dict[str, Any]],
    raw_results: dict[str, dict[str, dict[str, Any]]],
    k_values: tuple[int, ...] = (1, 3, 5),
    fingerprints: dict[str, str] | None = None,
) -> str:
    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    fingerprints = fingerprints or {}
    top_k = settings_snapshot["rag_rerank_top_k"]
    corpus_expired = int(corpus.get("expired_doc_count", 0))
    lines = [
        "# ShopMind RAG 检索量化测试报告（v2 独立评测集）",
        "",
        f"- 生成时间：{now}",
        (
            f"- 评测集：`{dataset_name}`（{len(rows)} 条；可回答 {sum(1 for r in rows if r['expected_docs'])} 条，"
            f"负样本/应拒答 {sum(1 for r in rows if not r['expected_docs'])} 条）"
        ),
        (
            f"- 评测语料：隔离 PostgreSQL 库 `{corpus.get('database', '')}` 的 `kb_chunk`，"
            f"共 {corpus['chunk_count']} 个切片 / {corpus['doc_count']} 篇文档；其中 {corpus_expired} 篇为已过期活动文档"
            "（由生效时间窗过滤条件排除）。"
        ),
        (
            f"- 指纹：corpus SHA-256 `{fingerprints.get('corpus_sha256', '')}`；"
            f"queries SHA-256 `{fingerprints.get('dataset_sha256', '')}`"
        ),
        (
            "- 评测范围：仅检索层（召回 → 融合 → 阈值 → Rerank → Top K），不调用生成 LLM；"
            f"各配置统一按生产 Top K = {top_k} 评估；混合阈值 {settings_snapshot['rag_score_threshold']}、"
            f"Rerank 阈值 {settings_snapshot['rag_rerank_min_score']}。"
        ),
        "",
        (
            "> 方法与可信度说明：语料与问题在评测前独立冻结，评测库为隔离快照（不修改业务库）；"
            "问题为按真实客服场景清单编写的用户自然表达，不通过检索模型或自动 QA 反推生成，"
            "expected_docs 按业务规则预先标注。数据为模拟构造，不是线上真实流量日志；"
            "指标仅衡量检索层排序与拒答，不代表最终生成回答正确率，且未基于本测试集调参。"
        ),
        "",
        "## 1. 总体指标（Top-K 召回率）",
        "",
    ]
    header = (
        "| 配置 | "
        + " | ".join(f"Recall@{k}" for k in k_values)
        + " | "
        + " | ".join(f"Hit@{k}" for k in k_values)
        + " | MRR@5 | nDCG@5 | 单标签 Top1 | 负样本空召回率 | 平均延迟(ms) |"
    )
    separator = "|---|" + "---:|" * (2 * len(k_values) + 5)
    lines.extend([header, separator])
    for mode in ALL_MODES:
        if mode not in summaries:
            continue
        m = summaries[mode]
        recall_cells = " | ".join(f"{m[f'recall@{k}']:.1%}" for k in k_values)
        hit_cells = " | ".join(f"{m[f'hit@{k}']:.1%}" for k in k_values)
        lines.append(
            f"| {MODE_LABELS[mode]} | {recall_cells} | {hit_cells} | "
            f"{m['mrr@5']:.3f} | {m['ndcg@5']:.3f} | {m['single_label_top1_accuracy']:.1%} | "
            f"{m['negative_empty_rate']:.1%} | {m['latency_ms_mean']:.1f} |"
        )
    lines.extend(
        [
            "",
            (
                "> 指标说明：Hit@K 为 Top K 是否命中任一标注文档；Recall@K 为多标注文档覆盖率；"
                "MRR@5 / nDCG@5 为文档级排序指标；负样本空召回率越高表示误召回越少。"
                "关闭 Rerank / 单路召回模式的延迟受 Embedding 缓存影响，仅默认在线链路延迟为端到端实测值。"
            ),
        ]
    )
    if "hybrid_rerank" in summaries:
        online_metrics = summaries["hybrid_rerank"]
        lines.append(
            f"> 默认在线链路端到端延迟：平均 {online_metrics['latency_ms_mean']:.1f}ms，"
            f"P50 {online_metrics['latency_ms_p50']:.1f}ms，P95 {online_metrics['latency_ms_p95']:.1f}ms"
            "（含 Embedding 与 Rerank 网络请求）。"
        )
    lines.extend(
        [
            "",
            "## 2. 默认在线链路（混合 + Rerank）分类表现",
            "",
            (
                "| 类别 | 题数 | "
                + " | ".join(f"Recall@{k}" for k in k_values)
                + " | "
                + " | ".join(f"Hit@{k}" for k in k_values)
                + " | MRR@5 | 负样本空召回率 |"
            ),
            "|---|---:|" + "---:|" * (2 * len(k_values) + 2),
        ]
    )
    for item in categories.get("hybrid_rerank", []):
        has_answerable = item["answerable_total"] > 0
        has_negative = item["negative_total"] > 0
        recall_cells = " | ".join(
            f"{item[f'recall@{k}']:.1%}" if has_answerable else "—" for k in k_values
        )
        hit_cells = " | ".join(
            f"{item[f'hit@{k}']:.1%}" if has_answerable else "—" for k in k_values
        )
        mrr5 = f"{item['mrr@5']:.3f}" if has_answerable else "—"
        negative_empty = f"{item['negative_empty_rate']:.1%}" if has_negative else "—"
        lines.append(
            f"| {item['category']} | {item['total']} | {recall_cells} | {hit_cells} | "
            f"{mrr5} | {negative_empty} |"
        )

    lines.extend(
        [
            "",
            "## 3. 文档覆盖情况（默认在线链路）",
            "",
            "| 文档 | 应命中次数 | Hit@1 | Hit@5 | Hit@1 比例 | Hit@5 比例 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for item in coverage.get("hybrid_rerank", []):
        lines.append(
            f"| {item['doc_no']} | {item['expected']} | {item['hit@1']} | {item['hit@5']} | "
            f"{item['hit@1_rate']:.1%} | {item['hit@5_rate']:.1%} |"
        )

    lines.extend(
        [
            "",
            "## 4. Rerank 阈值敏感性（基于默认在线链路的 Rerank 分数离线重算）",
            "",
            "| Rerank 阈值 | Hit@1 | Hit@5 | Recall@5 | MRR@5 | 负样本空召回率 |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for item in threshold_rows:
        lines.append(
            f"| {item['threshold']:.2f} | {item['hit@1']:.1%} | {item['hit@5']:.1%} | "
            f"{item['recall@5']:.1%} | {item['mrr@5']:.3f} | {item['negative_empty_rate']:.1%} |"
        )

    lines.extend(["", "## 5. 失败案例与误召回（默认在线链路）", ""])
    online = raw_results.get("hybrid_rerank", {})
    misses = [row for row in rows if row["expected_docs"] and failure_hit(online[row["id"]]["docs"], row["expected_docs"], 5)]
    false_positives = [row for row in rows if not row["expected_docs"] and online[row["id"]]["docs"]]
    lines.append(f"### 5.1 可回答题未命中（Hit@5 = 0）：{len(misses)} 条")
    lines.append("")
    if misses:
        lines.extend(
            [
                "| ID | 类别 | 用户问题 | 标注文档 | 实际返回 |",
                "|---|---|---|---|---|",
            ]
        )
        for row in misses[:60]:
            docs = ", ".join(online[row["id"]]["docs"]) or "（空）"
            lines.append(
                f"| {row['id']} | {row['category']} | {row['query']} | "
                f"{', '.join(row['expected_docs'])} | {docs} |"
            )
        if len(misses) > 60:
            lines.append("")
            lines.append(f"> 仅展示前 60 条，完整明细见 JSON。共 {len(misses)} 条。")
    else:
        lines.append("无。")
    lines.append("")
    lines.append(f"### 5.2 负样本/过期活动误召回：{len(false_positives)} 条")
    lines.append("")
    if false_positives:
        lines.extend(
            [
                "| ID | 类别 | 用户问题 | 实际返回（Top 5） |",
                "|---|---|---|---|",
            ]
        )
        for row in false_positives[:60]:
            docs = ", ".join(online[row["id"]]["docs"])
            lines.append(f"| {row['id']} | {row['category']} | {row['query']} | {docs} |")
        if len(false_positives) > 60:
            lines.append("")
            lines.append(f"> 仅展示前 60 条，完整明细见 JSON。共 {len(false_positives)} 条。")
    else:
        lines.append("无。")

    lines.extend(
        [
            "",
            "## 6. 逐题明细（默认在线链路）",
            "",
            "| ID | 类别 | 用户问题 | 标注文档 | 实际返回（Top K） | 是否命中 |",
            "|---|---|---|---|---|---|",
        ]
    )
    for row in rows:
        docs = online[row["id"]]["docs"]
        expected = row["expected_docs"]
        if expected:
            verdict = "✅" if not failure_hit(docs, expected, 5) else "❌"
        else:
            verdict = "✅" if not docs else "❌"
        lines.append(
            f"| {row['id']} | {row['category']} | {row['query']} | "
            f"{', '.join(expected) or '（应拒答）'} | {', '.join(docs) or '（空）'} | {verdict} |"
        )
    lines.extend(
        [
            "",
            (
                f"> 说明：本评测语料为 {corpus['doc_count']} 篇独立文档（{corpus['doc_count'] - corpus_expired} 篇有正样本标注，"
                f"{corpus_expired} 篇为已过期活动仅用于噪声/负样本测试）；Top K={top_k} 与生产配置一致。"
                "该指标衡量检索层排序与拒答能力，不代表最终回答正确率；阈值敏感性仅作分析，未据此调参。"
            ),
            "",
        ]
    )
    return "\n".join(lines)


async def run(args: argparse.Namespace) -> None:
    dataset_path = Path(args.dataset)
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = dataset["queries"]
    if args.limit > 0:
        rows = rows[: args.limit]
    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    for mode in modes:
        if mode not in ALL_MODES:
            raise SystemExit(f"未知模式: {mode}")

    settings = get_settings()
    if args.postgres_db:
        settings = settings.model_copy(update={"postgres_db": args.postgres_db})
    k_values = tuple(sorted({k for k in (1, 3, 5, 10) if k <= args.top_k} | {args.top_k}))
    corpus_path = Path(args.corpus) if args.corpus else None
    fingerprints = {
        "dataset_sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
        "corpus_sha256": (
            hashlib.sha256(corpus_path.read_bytes()).hexdigest()
            if corpus_path is not None and corpus_path.exists()
            else ""
        ),
    }
    corpus = corpus_stats(settings)
    settings_snapshot = public_settings(settings, args.top_k)
    evaluator = RagEvaluator(settings, top_k=args.top_k)
    summaries: dict[str, dict[str, Any]] = {}
    categories: dict[str, list[dict[str, Any]]] = {}
    coverage: dict[str, list[dict[str, Any]]] = {}
    raw_results: dict[str, dict[str, dict[str, Any]]] = {}
    all_mode_results: dict[str, dict[str, dict[str, Any]]] = {}

    try:
        for mode in modes:
            mode_results: dict[str, dict[str, Any]] = {}
            for index, row in enumerate(rows, start=1):
                chunks, elapsed_ms, rerank_applied = await evaluator.run_mode(mode, row["query"])
                mode_results[row["id"]] = {
                    "latency_ms": round(elapsed_ms, 1),
                    "rerank_applied": rerank_applied,
                    "docs": ranked_docs(chunks, evaluator.top_k),
                    "chunks": [serialize_chunk(chunk) for chunk in chunks],
                }
                if args.verbose:
                    print(f"[{mode}] {index}/{len(rows)} {row['id']} {row['query']} -> {mode_results[row['id']]['docs']}")
            summaries[mode] = metrics_for(rows, mode_results, k_values)
            categories[mode] = category_metrics(rows, mode_results, k_values)
            coverage[mode] = doc_coverage(rows, mode_results)
            raw_results[mode] = mode_results
            all_mode_results[mode] = mode_results
    finally:
        await evaluator.aclose()

    threshold_rows: list[dict[str, Any]] = []
    if "hybrid_rerank" in raw_results:
        threshold_rows = rerank_threshold_sensitivity(rows, raw_results["hybrid_rerank"])
    report_text = build_report(
        dataset_path.name,
        rows,
        corpus,
        settings_snapshot,
        summaries,
        categories,
        coverage,
        threshold_rows,
        raw_results if "hybrid_rerank" in raw_results else all_mode_results,
        k_values=k_values,
        fingerprints=fingerprints,
    )
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report_text, encoding="utf-8")

    json_payload = {
        "dataset": dataset_path.name,
        "dataset_version": dataset.get("version"),
        "dataset_sha256": fingerprints["dataset_sha256"],
        "corpus_file": corpus_path.name if corpus_path is not None else "",
        "corpus_sha256": fingerprints["corpus_sha256"],
        "k_values": list(k_values),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "corpus": corpus,
        "settings": settings_snapshot,
        "summaries": summaries,
        "categories": categories,
        "doc_coverage": coverage,
        "results": all_mode_results,
    }
    json_path = Path(args.json_out)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(json_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"dataset={dataset_path} queries={len(rows)}")
    print(f"report={report_path}")
    print(f"json={json_path}")
    for mode in modes:
        m = summaries[mode]
        recall_str = " ".join(f"recall@{k}={m[f'recall@{k}']:.3f}" for k in k_values)
        hit_str = " ".join(f"hit@{k}={m[f'hit@{k}']:.3f}" for k in k_values)
        print(
            f"{mode}: {recall_str} {hit_str} mrr@5={m['mrr@5']:.3f} "
            f"ndcg@5={m['ndcg@5']:.3f} neg_empty={m['negative_empty_rate']:.3f} "
            f"latency_mean={m['latency_ms_mean']:.1f}ms"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="ShopMind RAG 检索链路量化评测（隔离评测库）")
    parser.add_argument("--dataset", default=str(ROOT / "scripts/eval/rag_eval_queries.json"))
    parser.add_argument("--corpus", default=str(ROOT / "scripts/eval/rag_eval_corpus.json"))
    parser.add_argument("--report", default=str(ROOT / "docs/eval/rag-v2-report.md"))
    parser.add_argument("--json-out", default=str(ROOT / "docs/eval/rag-v2-results.json"))
    parser.add_argument("--postgres-db", default="shopmind_vector_eval", help="评测专用 PostgreSQL 库名")
    parser.add_argument("--modes", default=",".join(ALL_MODES))
    parser.add_argument("--top-k", type=int, default=5, help="评测返回的 Top K（默认 5，与生产一致）")
    parser.add_argument("--limit", type=int, default=0, help="仅评测前 N 条（调试用）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
