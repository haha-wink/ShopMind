from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.graph.builder import build_graph
from app.graph.nodes import AgentNodes
from app.knowledge import (
    KbRetrievalError,
    PgKbRetriever,
    RetrievedChunk,
    bm25_scores,
    fuse_candidates,
    tokenize,
)
from tests.test_graph import FakeLlm


class FakeEmbedder:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.queries: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.queries.append(texts)
        if self.error is not None:
            raise self.error
        return [[0.1] * 1024 for _ in texts]


class FakeReranker:
    def __init__(self, scores: list[float] | None = None, error: Exception | None = None) -> None:
        self.scores = scores
        self.error = error
        self.calls = 0

    async def rerank(self, query: str, candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        scores = self.scores or [0.9 - 0.1 * index for index in range(len(candidates))]
        result: list[RetrievedChunk] = []
        for index, chunk in enumerate(candidates):
            score = scores[index] if index < len(scores) else 0.0
            result.append(
                RetrievedChunk(
                    doc_id=chunk.doc_id,
                    doc_no=chunk.doc_no,
                    chunk_index=chunk.chunk_index,
                    title=chunk.title,
                    content=chunk.content,
                    score=score,
                    source="rerank",
                    source_url=chunk.source_url,
                    version=chunk.version,
                    effective_at=chunk.effective_at,
                    vector_score=chunk.vector_score,
                    bm25_score=chunk.bm25_score,
                    fusion_score=chunk.fusion_score,
                    rerank_score=score,
                )
            )
        result.sort(key=lambda item: item.score, reverse=True)
        return result


def chunk(
    doc_no: str,
    content: str,
    *,
    chunk_index: int = 0,
    title: str = "政策",
    score: float = 0.8,
    source: str = "vector",
    source_url: str = "",
    version: int = 1,
    effective_at: str | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        doc_id=doc_no,
        doc_no=doc_no,
        chunk_index=chunk_index,
        title=title,
        content=content,
        score=score,
        source=source,
        source_url=source_url,
        version=version,
        effective_at=effective_at,
    )


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = chunks
        self.queries: list[str] = []

    async def retrieve(self, query: str, *, top_k: int | None = None) -> list[RetrievedChunk]:
        self.queries.append(query)
        return self._chunks


async def run_graph(
    llm: FakeLlm,
    retriever: FakeRetriever | None = None,
    message: str = "退换货政策是什么",
    route_response: str = '{"route":"knowledge","confidence":0.95,"rewritten_query":"退换货政策","slots":{}}',
    **setting_overrides: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings = Settings(llm_api_key="test", reply_max_chars=300, **setting_overrides)
    graph = build_graph(llm, settings, retriever=retriever)
    initial: dict[str, Any] = {
        "request_id": "req-p6",
        "conversation_id": "1001",
        "user_id": "1",
        "user_message": message,
        "history": [],
        "options": {"reply_max_chars": 300, "max_steps": 8, "degrade_on_tool_error": True},
        "tool_calls": [],
        "degrade_reasons": [],
    }
    events: list[dict[str, Any]] = []
    final: dict[str, Any] = {}
    async for mode, chunk_data in graph.astream(initial, stream_mode=["custom", "values"]):
        if mode == "custom":
            events.append(chunk_data)
        else:
            final = chunk_data
    return events, final


def load_ingest_module():
    path = Path(__file__).resolve().parent.parent.parent / "scripts" / "ingest_kb.py"
    spec = importlib.util.spec_from_file_location("ingest_kb_p6", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_tokenize_chinese_bigrams_and_alnum():
    tokens = tokenize("退换货政策 X1 7天")
    assert "退换" in tokens
    assert "换货" in tokens
    assert "x1" in tokens
    assert "7" in tokens
    assert "天" in tokens


def test_bm25_ranks_relevant_chunk_first():
    chunks = [
        chunk("KB-0002", "现货商品付款后 24 小时内发货，江浙沪皖次日达。", title="配送时效与运费说明"),
        chunk("KB-0001", "自签收之日起 7 天内，商品完好可申请无理由退换货。", title="退换货政策"),
        chunk("KB-0003", "电子产品提供 12 个月整机保修。", title="保修与售后政策"),
    ]
    scored = bm25_scores("退换货", chunks)
    assert scored
    assert scored[0][0].doc_no == "KB-0001"
    assert scored[0][1] > 0


def test_fuse_candidates_rrf_combines_vector_and_bm25_and_dedupes():
    doc_a = chunk("KB-0001", "退换货政策", score=0.9, source="vector")
    doc_b_vec = chunk("KB-0002", "配送时效", score=0.5, source="vector")
    doc_b_bm25 = chunk("KB-0002", "配送时效", score=10.0, source="bm25")
    doc_c = chunk("KB-0003", "保修政策", score=5.0, source="bm25")
    fused = fuse_candidates([doc_a, doc_b_vec], [doc_b_bm25, doc_c], vector_weight=0.65, bm25_weight=0.35, rrf_k=60)
    assert len(fused) == 3
    top = fused[0]
    assert top.doc_no == "KB-0002"
    assert top.source == "hybrid"
    assert top.rank_vector == 2
    assert top.rank_bm25 == 1
    assert top.vector_score == pytest.approx(0.5)
    assert top.bm25_score == pytest.approx(10.0)
    assert top.score == pytest.approx(1.0)
    assert top.fusion_score == pytest.approx(0.65 / 62 + 0.35 / 61)
    by_doc = {item.doc_no: item for item in fused}
    assert by_doc["KB-0001"].source == "vector"
    assert by_doc["KB-0003"].source == "bm25"
    assert by_doc["KB-0003"].score == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_retriever_rerank_on_filters_threshold_and_preserves_metadata(monkeypatch):
    settings = Settings(
        llm_api_key="test",
        rerank_enabled=True,
        rag_score_threshold=0.3,
        rag_rerank_min_score=0.08,
        rag_rerank_top_k=2,
    )
    embedder = FakeEmbedder()
    reranker = FakeReranker(scores=[0.2, 0.06])
    retriever = PgKbRetriever(settings, embedder, reranker=reranker)
    vector_hits = [
        chunk(
            "KB-0001",
            "退换货政策",
            score=0.85,
            source="vector",
            source_url="docs/kb/KB-0001.md",
            version=3,
            effective_at="2026-12-01T00:00:00+08:00",
        ),
        chunk("KB-0002", "配送时效", score=0.7, source="vector"),
    ]
    bm25_hits = [chunk("KB-0002", "配送时效", score=8.0, source="bm25")]
    monkeypatch.setattr(retriever, "_search_sync", lambda query, vector: (vector_hits, bm25_hits))

    results = await retriever.retrieve("退换货政策")

    assert reranker.calls == 1
    assert [item.doc_no for item in results] == ["KB-0002"]
    assert results[0].source == "rerank"
    assert results[0].score == pytest.approx(0.2)
    assert results[0].rerank_score == pytest.approx(0.2)


@pytest.mark.asyncio
async def test_retriever_rerank_failure_falls_back_to_hybrid(monkeypatch):
    settings = Settings(llm_api_key="test", rerank_enabled=True, rag_score_threshold=0.3)
    reranker = FakeReranker(error=RuntimeError("rerank down"))
    retriever = PgKbRetriever(settings, FakeEmbedder(), reranker=reranker)
    vector_hits = [chunk("KB-0001", "退换货政策", score=0.85, source="vector")]
    monkeypatch.setattr(retriever, "_search_sync", lambda query, vector: (vector_hits, []))

    results = await retriever.retrieve("退换货政策")

    assert [item.doc_no for item in results] == ["KB-0001"]
    assert results[0].source == "vector"


@pytest.mark.asyncio
async def test_retriever_rerank_off_uses_hybrid_threshold(monkeypatch):
    settings = Settings(llm_api_key="test", rerank_enabled=False, rag_score_threshold=0.3, rag_rerank_top_k=5)
    retriever = PgKbRetriever(settings, FakeEmbedder())
    assert retriever._reranker is None
    vector_hits = [
        chunk("KB-0001", "退换货政策", score=0.82, source="vector"),
        chunk("KB-0002", "配送时效", score=0.10, source="vector"),
    ]
    bm25_hits = [chunk("KB-0003", "保修说明", score=4.0, source="bm25")]
    monkeypatch.setattr(retriever, "_search_sync", lambda query, vector: (vector_hits, bm25_hits))

    results = await retriever.retrieve("退换货政策")

    assert [item.doc_no for item in results] == ["KB-0001", "KB-0003"]
    assert all(item.score >= 0.3 for item in results)
    assert all(item.source != "rerank" for item in results)


@pytest.mark.asyncio
async def test_retriever_embedding_failure_falls_back_to_bm25(monkeypatch):
    settings = Settings(llm_api_key="test", rerank_enabled=False)
    retriever = PgKbRetriever(settings, FakeEmbedder(error=RuntimeError("embedding down")))
    captured: dict[str, str | None] = {}

    def fake_search(query: str, vector: str | None):
        captured["vector"] = vector
        return [], [chunk("KB-0001", "退换货政策", score=5.0, source="bm25")]

    monkeypatch.setattr(retriever, "_search_sync", fake_search)
    results = await retriever.retrieve("退换货政策")
    assert captured["vector"] is None
    assert [item.doc_no for item in results] == ["KB-0001"]


@pytest.mark.asyncio
async def test_retriever_raises_when_embedding_and_bm25_both_unavailable(monkeypatch):
    settings = Settings(llm_api_key="test", rerank_enabled=False)
    retriever = PgKbRetriever(settings, FakeEmbedder(error=RuntimeError("embedding down")))
    monkeypatch.setattr(retriever, "_search_sync", lambda query, vector: ([], []))
    with pytest.raises(KbRetrievalError):
        await retriever.retrieve("退换货政策")


def test_eligible_sql_filters_status_visibility_and_effective_window():
    sql = PgKbRetriever.CANDIDATE_SQL
    assert "metadata->>'status'" in sql
    assert "metadata->>'visibility'" in sql
    assert "effectiveFrom" in sql
    assert "effectiveUntil" in sql
    assert "now()" in sql


@pytest.mark.asyncio
async def test_knowledge_emits_citation_source_metadata():
    source_chunk = chunk(
        "ACT-0001",
        "冬季满减活动：满 199 减 30。",
        title="冬季满减活动",
        score=0.88,
        source="rerank",
        source_url="content/activities/ACT-0001.md",
        version=4,
        effective_at="2026-12-01T00:00:00+08:00",
    )
    llm = FakeLlm(
        ["满 199 元减 30 元[1]。"],
        route_response='{"route":"knowledge","confidence":0.9,"rewritten_query":"满减活动","slots":{}}',
    )
    events, final = await run_graph(llm, FakeRetriever([source_chunk]))
    citation_event = next(event for event in events if event["type"] == "citation")
    citation = citation_event["citations"][0]
    assert citation["docNo"] == "ACT-0001"
    assert citation["sourceUrl"] == "http://localhost:5173/sources/ACT-0001"
    assert citation["version"] == 4
    assert citation["effectiveAt"] == "2026-12-01T00:00:00+08:00"
    assert citation["score"] == pytest.approx(0.88)
    assert "content" not in citation
    assert final["retrieval"]["strategy"] == "hybrid"
    assert final["retrieval"]["rerank_applied"] is True


@pytest.mark.asyncio
async def test_retrieval_decision_skips_smalltalk_without_citation():
    retriever = FakeRetriever([chunk("KB-0001", "退换货政策")])
    llm = FakeLlm(
        ["你好呀～ 有什么可以帮您？"],
        route_response='{"route":"knowledge","confidence":0.8,"rewritten_query":"你好","slots":{}}',
    )
    events, final = await run_graph(llm, retriever, message="你好")
    assert retriever.queries == []
    assert not any(event["type"] == "citation" for event in events)
    assert final["retrieval_decision"]["need"] is False
    assert final["retrieval_decision"]["reason"] == "smalltalk_only"
    assert final["finish_reason"] == "completed"
    assert llm.compose_calls == 1


@pytest.mark.asyncio
async def test_after_sale_policy_question_routes_to_knowledge_and_emits_citation():
    retriever = FakeRetriever(
        [chunk("KB-0001", "自签收之日起 7 天内可申请无理由退换货。", title="退换货政策", score=0.7, source="rerank")]
    )
    llm = FakeLlm(
        ["签收后 7 天内商品完好可申请无理由退换货[1]。"],
        route_response='{"route":"after_sale","confidence":0.9,"rewritten_query":"退换货政策","slots":{}}',
    )
    events, final = await run_graph(llm, retriever, message="我这个东西不想要了，怎么退？")
    assert final["intent"]["route"] == "knowledge"
    assert any(event["type"] == "citation" for event in events)
    assert final["finish_reason"] == "completed"


def test_after_sale_action_request_stays_after_sale():
    assert AgentNodes._resolve_route("after_sale", {}, "我要退货") == "after_sale"
    assert AgentNodes._resolve_route("after_sale", {}, "我要投诉") == "after_sale"
    assert AgentNodes._resolve_route("after_sale", {}, "我这个东西不想要了，怎么退？") == "knowledge"
    assert AgentNodes._resolve_route("after_sale", {}, "退货流程是什么") == "knowledge"


@pytest.mark.asyncio
async def test_knowledge_retries_raw_query_when_rewritten_has_no_hits():
    class RetrieverByQuery:
        def __init__(self) -> None:
            self.queries: list[str] = []

        async def retrieve(self, query: str, *, top_k: int | None = None) -> list[RetrievedChunk]:
            self.queries.append(query)
            if query == "口语原文":
                return [chunk("KB-0001", "退换货政策")]
            return []

    retriever = RetrieverByQuery()
    llm = FakeLlm(
        ["支持七天无理由退货[1]。"],
        route_response='{"route":"knowledge","confidence":0.9,"rewritten_query":"改写词","slots":{}}',
    )
    events, final = await run_graph(llm, retriever, message="口语原文")  # type: ignore[arg-type]
    assert retriever.queries == ["改写词", "口语原文"]
    assert any(event["type"] == "citation" for event in events)
    assert final["retrieval"]["query"] == "口语原文"


def test_select_chunks_for_context_respects_budget():
    settings = Settings(llm_api_key="test", rag_context_max_chars=7)
    nodes = AgentNodes(FakeLlm(["x"]), settings)
    chunks = [chunk("KB-0001", "一二三四五六"), chunk("KB-0002", "七八九十")]
    selected = nodes._select_chunks_for_context(chunks)
    assert [item.doc_no for item in selected] == ["KB-0001"]


def test_ingest_metadata_includes_p6_fields():
    module = load_ingest_module()
    doc = {
        "docNo": "ACT-0001",
        "title": "冬季满减活动",
        "category": "活动",
        "sourceType": "ACTIVITY",
        "sourceUrl": "content/activities/ACT-0001.md",
        "version": 2,
        "visibility": "PUBLIC",
        "status": "PUBLISHED",
        "effectiveFrom": "2026-12-01T00:00:00+08:00",
        "effectiveUntil": "2026-12-31T23:59:59+08:00",
        "updatedAt": "2026-12-30T20:00:00+08:00",
    }
    metadata = module.build_metadata(doc)
    assert metadata["status"] == "PUBLISHED"
    assert metadata["updatedAt"] == "2026-12-30T20:00:00+08:00"
    assert metadata["effectiveAt"] == "2026-12-01T00:00:00+08:00"
    assert metadata["sourceUrl"] == "content/activities/ACT-0001.md"
    assert metadata["version"] == 2
    policy = module.build_metadata({"docNo": "KB-0001", "updatedAt": "2026-12-30T14:38:10+08:00"})
    assert policy["effectiveAt"] == "2026-12-30T14:38:10+08:00"
    assert policy["status"] == "PUBLISHED"
