"""独立复核 RAG 评测结果的脚本。

从原始逐题结果 JSON 重新计算指标，并与汇总 JSON 逐一比对；同时校验：
- 语料/问题/标签完整性（重复 ID、重复问题、标签文档是否存在）；
- 语料与评测集 SHA-256 指纹是否与结果文件一致；
- 评测 Top K 是否小于语料文档数（避免 K 超过语料规模造成虚高）；
- 每题返回文档数是否不超过 Top K。

用法（仓库根目录）：
    ai-service-python\\.venv\\Scripts\\python.exe scripts\\eval\\verify_rag_eval.py
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent

CORPUS = ROOT / "scripts/eval/rag_eval_corpus.json"
DATASET = ROOT / "scripts/eval/rag_eval_queries.json"
RESULTS = ROOT / "docs/eval/rag-v2-results.json"


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * pct) - 1))
    return ordered[index]


def recompute(rows: list[dict[str, Any]], results: dict[str, dict[str, Any]], k_values: list[int]) -> dict[str, Any]:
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
        first_rank = next((i + 1 for i, doc in enumerate(docs) if doc in expected), None)
        if first_rank is not None and first_rank <= 5:
            mrr5 += 1.0 / first_rank
        dcg = sum(1.0 / math.log2(i + 2) for i, doc in enumerate(docs[:5]) if doc in expected)
        idcg = sum(1.0 / math.log2(i + 2) for i in range(min(len(expected), 5)))
        ndcg5 += dcg / idcg if idcg > 0 else 0.0
        if len(expected) == 1:
            top1_exact_total += 1
            if docs and docs[0] == expected[0]:
                top1_exact_hits += 1
    total_a = max(1, len(answerable))
    latencies = [float(results[row["id"]]["latency_ms"]) for row in rows]
    summary: dict[str, Any] = {
        "answerable_total": len(answerable),
        "negative_total": len(negatives),
    }
    for k in k_values:
        summary[f"hit@{k}"] = round(hit[k] / total_a, 4)
        summary[f"recall@{k}"] = round(recall[k] / total_a, 4)
    negative_empty = sum(1 for row in negatives if not results[row["id"]]["docs"])
    summary.update(
        {
            "mrr@5": round(mrr5 / total_a, 4),
            "ndcg@5": round(ndcg5 / total_a, 4),
            "single_label_top1_accuracy": round(top1_exact_hits / max(1, top1_exact_total), 4),
            "negative_empty_rate": round(negative_empty / max(1, len(negatives)), 4),
            "latency_ms_mean": round(statistics.fmean(latencies), 1) if latencies else 0.0,
            "latency_ms_p50": round(percentile(latencies, 0.5), 1),
            "latency_ms_p95": round(percentile(latencies, 0.95), 1),
        }
    )
    return summary


def main() -> int:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    payload = json.loads(RESULTS.read_text(encoding="utf-8"))

    corpus_docs = {doc["doc_no"] for doc in corpus["docs"]}
    rows = dataset["queries"]
    problems: list[str] = []

    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        problems.append("评测集存在重复 ID")
    texts = [row["query"] for row in rows]
    if len(texts) != len(set(texts)):
        problems.append("评测集存在重复问题文本")
    for row in rows:
        for doc_no in row["expected_docs"]:
            if doc_no not in corpus_docs:
                problems.append(f"{row['id']} 标注了不存在的文档 {doc_no}")

    if payload.get("dataset_sha256") != sha256_of(DATASET):
        problems.append("结果文件中的评测集指纹与当前问题文件不一致（数据可能已变更）")
    if payload.get("corpus_sha256") != sha256_of(CORPUS):
        problems.append("结果文件中的语料指纹与当前语料文件不一致（数据可能已变更）")

    results_corpus = set(payload.get("corpus", {}).get("doc_nos", []))
    if results_corpus != corpus_docs:
        problems.append("结果文件中的语料文档集合与语料 JSON 不一致")
    if payload.get("dataset") != DATASET.name:
        problems.append("结果文件中的评测集文件名与校验脚本不一致")

    k_values = [int(k) for k in payload.get("k_values", [])]
    top_k = int(payload["settings"]["rag_rerank_top_k"])
    doc_count = int(payload["corpus"]["doc_count"])
    if not k_values:
        problems.append("结果文件缺少 k_values")
    if any(k > top_k for k in k_values):
        problems.append("存在超过评测 Top K 的指标口径")
    if top_k >= doc_count:
        problems.append(f"评测 Top K={top_k} 未小于语料文档数 {doc_count}，指标可能虚高")

    for mode, mode_results in payload["results"].items():
        for row in rows:
            docs = mode_results[row["id"]]["docs"]
            if len(docs) > top_k:
                problems.append(f"{mode}/{row['id']} 返回文档数 {len(docs)} 超过 Top K={top_k}")
            unknown = set(docs) - corpus_docs
            if unknown:
                problems.append(f"{mode}/{row['id']} 返回了语料外文档 {sorted(unknown)}")
        recomputed = recompute(rows, mode_results, k_values)
        recorded = payload["summaries"][mode]
        for key, value in recomputed.items():
            recorded_value = recorded.get(key)
            if isinstance(value, float) and isinstance(recorded_value, (int, float)):
                if abs(value - recorded_value) > 1e-4:
                    problems.append(f"{mode}.{key} 复核不一致: 重算={value} 记录={recorded_value}")
            elif value != recorded_value:
                problems.append(f"{mode}.{key} 复核不一致: 重算={value} 记录={recorded_value}")
        print(
            f"[verify] {mode}: recall@1={recorded['recall@1']:.1%} recall@3={recorded['recall@3']:.1%} "
            f"recall@5={recorded['recall@5']:.1%} hit@1={recorded['hit@1']:.1%} "
            f"hit@3={recorded['hit@3']:.1%} hit@5={recorded['hit@5']:.1%} "
            f"neg_empty={recorded['negative_empty_rate']:.1%}"
        )
        print(
            f"[verify]   独立重算一致；{mode} 每题平均返回文档数="
            f"{statistics.fmean(len(mode_results[row['id']]['docs']) for row in rows):.2f}"
        )

    print(
        f"[verify] corpus docs={len(corpus_docs)} chunks={payload['corpus']['chunk_count']} "
        f"queries={len(rows)} answerable={sum(1 for r in rows if r['expected_docs'])} "
        f"negatives={sum(1 for r in rows if not r['expected_docs'])} top_k={top_k}"
    )
    if problems:
        print("[verify] FAILED:")
        for item in problems:
            print(" -", item)
        return 1
    print("[verify] PASSED: 数据完整性、指纹、K 约束、负样本口径与全部汇总指标复核一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
