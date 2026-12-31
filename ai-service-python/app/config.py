from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BASE_DIR.parent


class Settings(BaseSettings):
    """环境变量配置，默认读取仓库根目录 .env（本地开发）或进程环境变量（容器）。"""

    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    log_level: str = "INFO"

    # ---------- 模型 ----------
    llm_provider: str = "dashscope"
    llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_api_key: str = ""
    llm_model: str = "qwen-flash"
    llm_temperature: float = 0.3
    llm_max_tokens: int = 800
    llm_timeout_seconds: float = 60.0

    # ---------- 服务间调用 ----------
    java_internal_base_url: str = "http://localhost:8088"
    tool_base_url: str = ""
    tool_timeout_seconds: float = 3.0
    internal_api_token: str = "shopmind-dev-internal-token-change-me"
    internal_hmac_secret: str = "shopmind-dev-hmac-secret-change-me"
    web_base_url: str = "http://localhost:5173"

    # ---------- PostgreSQL（知识库向量检索） ----------
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "shopmind_vector"
    postgres_user: str = "shopmind"
    postgres_password: str = "shopmind_pg_dev_password"

    # ---------- Embedding / Rerank / RAG ----------
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-v3"
    embedding_dimension: int = 1024
    rerank_enabled: bool = True
    rerank_base_url: str = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    rerank_api_key: str = ""
    rerank_model: str = "gte-rerank-v2"
    rag_chunk_size: int = 500
    rag_chunk_overlap: int = 80
    rag_recall_top_k: int = 20
    rag_rerank_top_k: int = 5
    rag_rerank_candidates: int = 10
    rag_score_threshold: float = 0.3
    rag_keyword_min_similarity: float = 0.05
    rag_keyword_exact_boost: float = 0.6
    rag_vector_weight: float = 0.65
    rag_bm25_weight: float = 0.35
    rag_rrf_k: int = 60
    rag_context_max_chars: int = 3000
    # gte-rerank-v2 的 relevance_score 分布：无关文档约 0.006，相关文档约 0.17~0.43，故阈值取 0.08
    rag_rerank_min_score: float = 0.08

    # ---------- Agent / SSE ----------
    agent_max_steps: int = 8
    reply_max_chars: int = 300
    sse_timeout_seconds: int = 120
    telemetry_enabled: bool = True

    # ---------- 多 Agent / 转人工（P7） ----------
    handoff_confidence_threshold: float = 0.6
    clarify_max_count: int = 1
    handoff_contact_label: str = "在线人工客服"
    handoff_contact_channel: str = "App/网页「联系客服」入口"
    handoff_contact_hours: str = "每日 9:00-21:00"

    # ---------- 三级记忆（P5） ----------
    memory_enabled: bool = True
    memory_write_enabled: bool = True
    memory_short_ttl_days: int = 7
    memory_long_ttl_days: int = 180
    memory_long_max_items: int = 50
    memory_recall_top_k: int = 3
    memory_recall_threshold: float = 0.25
    memory_min_confidence: float = 0.6
    memory_llm_extract_enabled: bool = True
    memory_encryption_key: str = ""
    memory_summary_max_chars: int = 800
    memory_history_max_turns: int = 20
    memory_history_token_budget: int = 6000

    @property
    def effective_embedding_api_key(self) -> str:
        return self.embedding_api_key or self.llm_api_key

    @property
    def effective_tool_base_url(self) -> str:
        return (self.tool_base_url or self.java_internal_base_url).rstrip("/")

    @property
    def effective_web_base_url(self) -> str:
        return self.web_base_url.rstrip("/")

    @property
    def effective_rerank_api_key(self) -> str:
        return self.rerank_api_key or self.effective_embedding_api_key

    def pg_kwargs(self) -> dict[str, object]:
        return {
            "host": self.postgres_host,
            "port": self.postgres_port,
            "dbname": self.postgres_db,
            "user": self.postgres_user,
            "password": self.postgres_password,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
