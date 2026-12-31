import logging
from typing import Protocol

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)
BATCH_SIZE = 10


class EmbeddingError(Exception):
    """Embedding 调用失败。"""


class EmbeddingClient(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class DashScopeEmbeddingClient:
    """DashScope OpenAI 兼容模式 Embedding 客户端（text-embedding-v3，默认 1024 维，≤10 条/批）。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(timeout=15.0)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        api_key = self._settings.effective_embedding_api_key
        if not api_key:
            raise EmbeddingError("Embedding API Key 未配置")
        url = self._settings.embedding_base_url.rstrip("/") + "/embeddings"
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            try:
                response = await self._client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self._settings.embedding_model,
                        "input": batch,
                        "dimensions": self._settings.embedding_dimension,
                    },
                )
            except httpx.HTTPError as exc:
                raise EmbeddingError(f"Embedding 请求失败: {exc}") from exc
            if response.status_code >= 400:
                raise EmbeddingError(f"Embedding 返回 {response.status_code}: {response.text[:200]}")
            try:
                data = response.json().get("data") or []
                ordered = [item["embedding"] for item in sorted(data, key=lambda item: item.get("index", 0))]
            except (ValueError, KeyError, TypeError) as exc:
                raise EmbeddingError(f"Embedding 响应格式异常: {exc}") from exc
            if len(ordered) != len(batch):
                raise EmbeddingError(f"Embedding 数量不匹配: 期望 {len(batch)} 实际 {len(ordered)}")
            for vector in ordered:
                if len(vector) != self._settings.embedding_dimension:
                    raise EmbeddingError(
                        f"Embedding 维度不匹配: 期望 {self._settings.embedding_dimension} 实际 {len(vector)}"
                    )
            vectors.extend(ordered)
        return vectors

    async def aclose(self) -> None:
        await self._client.aclose()
