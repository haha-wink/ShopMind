import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from app.agent_service import AgentService
from app.config import Settings, get_settings
from app.embeddings import DashScopeEmbeddingClient
from app.graph.builder import build_graph
from app.knowledge import PgKbRetriever
from app.llm import DashScopeClient
from app.memory import MemoryService, PgMemoryStore
from app.schemas import AgentRequest
from app.security import check_internal_auth
from app.telemetry import TelemetryClient
from app.tools import InternalToolClient

logger = logging.getLogger(__name__)


def _error_response(status_code: int, code: str, message: str, request_id: str, retryable: bool) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "requestId": request_id, "retryable": retryable},
    )


def create_app(
    settings: Settings | None = None,
    graph: Any | None = None,
    telemetry: TelemetryClient | None = None,
    enable_telemetry: bool | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    created_embedder: DashScopeEmbeddingClient | None = None
    created_tool_client: InternalToolClient | None = None
    memory_service: MemoryService | None = None
    if graph is None:
        llm = DashScopeClient(settings)
        embedder = DashScopeEmbeddingClient(settings)
        created_embedder = embedder
        retriever = PgKbRetriever(settings, embedder)
        created_tool_client = InternalToolClient(settings)
        if settings.memory_enabled:
            memory_store = PgMemoryStore(settings)
            memory_service = MemoryService(settings, memory_store, embedder=embedder, llm=llm)
        graph = build_graph(
            llm,
            settings,
            retriever=retriever,
            tool_client=created_tool_client,
            memory=memory_service,
        )
    if telemetry is None and enable_telemetry is None:
        enable_telemetry = settings.telemetry_enabled
    if telemetry is None and enable_telemetry:
        telemetry = TelemetryClient(settings)

    service = AgentService(graph=graph, settings=settings, telemetry=telemetry, memory=memory_service)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        if telemetry is not None:
            await telemetry.aclose()
        if created_embedder is not None:
            await created_embedder.aclose()
        if created_tool_client is not None:
            await created_tool_client.aclose()

    app = FastAPI(title="ShopMind AI Service", version="0.1.0", lifespan=lifespan)
    app.state.service = service
    app.state.settings = settings

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"status": "UP", "degraded": False}

    @app.get("/readyz")
    async def readyz() -> dict[str, Any]:
        return {
            "status": "UP",
            "llmProvider": settings.llm_provider,
            "llmModel": settings.llm_model,
            "embeddingModel": settings.embedding_model,
            "rerankEnabled": settings.rerank_enabled,
        }

    @app.post("/internal/v1/agent/stream")
    async def agent_stream(request: Request):
        raw_body = await request.body()
        request_id = request.headers.get("x-request-id") or ""
        ok, reason = check_internal_auth(settings, request.headers, raw_body)
        if not ok:
            logger.warning("internal auth rejected: %s", reason)
            return _error_response(401, "AUTH_UNAUTHORIZED", "内部接口鉴权失败", request_id, False)
        try:
            payload = json.loads(raw_body)
            agent_request = AgentRequest.model_validate(payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            logger.warning("invalid agent request: %s", exc)
            return _error_response(400, "VALIDATION_FAILED", "请求参数不合法", request_id, False)

        async def event_source():
            async for frame in service.stream(agent_request):
                yield frame

        return StreamingResponse(
            event_source(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Request-Id": request_id,
            },
        )

    return app


app = create_app()
