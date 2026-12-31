-- ============================================================
-- ShopMind AI 库初始化（PostgreSQL 16 + pgvector）
-- 用途：知识库切片向量检索 + LangGraph checkpoint
-- 注意：本库归 AI 服务所有，Java 业务服务不读写
-- ============================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm; -- 关键词召回兜底（trigram）

-- ------------------------------------------------------------
-- 知识库切片（元数据与原文在 MySQL kb_document，这里只存检索所需字段 + 向量）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS kb_chunk (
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

CREATE INDEX IF NOT EXISTS idx_kb_chunk_doc_id ON kb_chunk (doc_id);
CREATE INDEX IF NOT EXISTS idx_kb_chunk_embedding ON kb_chunk USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_kb_chunk_content_trgm ON kb_chunk USING gin (content gin_trgm_ops);

COMMENT ON TABLE kb_chunk IS '知识库切片与向量（text-embedding-v3，1024 维，cosine）';
COMMENT ON COLUMN kb_chunk.metadata IS '检索过滤条件，如 {"category":"退换货","sourceType":"POLICY"}';

-- ------------------------------------------------------------
-- P5 三级记忆：短期会话记忆 + 长期用户记忆（与 migrations/002_p5_memory.sql 一致）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS conversation_memory (
    conversation_id VARCHAR(64)  NOT NULL,
    user_id         VARCHAR(64)  NOT NULL,
    summary         TEXT         NOT NULL DEFAULT '',
    slots           JSONB        NOT NULL DEFAULT '{}'::jsonb,
    task_state      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    tool_summary    TEXT         NOT NULL DEFAULT '',
    turn_count      INT          NOT NULL DEFAULT 0,
    last_turn_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ  NOT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_conversation_memory_user ON conversation_memory (user_id, last_turn_at DESC);
CREATE INDEX IF NOT EXISTS idx_conversation_memory_expires ON conversation_memory (expires_at);

CREATE TABLE IF NOT EXISTS user_long_term_memory (
    id                     BIGSERIAL    PRIMARY KEY,
    memory_id              VARCHAR(64)  NOT NULL UNIQUE,
    user_id                VARCHAR(64)  NOT NULL,
    memory_type            VARCHAR(32)  NOT NULL DEFAULT 'fact',
    memory_key             VARCHAR(128) NOT NULL,
    content                TEXT         NOT NULL DEFAULT '',
    content_enc            BYTEA        NULL,
    sensitive              BOOLEAN      NOT NULL DEFAULT FALSE,
    embedding              vector(1024) NULL,
    confidence             REAL         NOT NULL DEFAULT 0.8,
    source_conversation_id VARCHAR(64)  NULL,
    source_turn            VARCHAR(64)  NULL,
    valid_from             TIMESTAMPTZ  NULL,
    valid_until            TIMESTAMPTZ  NULL,
    pinned                 BOOLEAN      NOT NULL DEFAULT FALSE,
    retention              VARCHAR(16)  NOT NULL DEFAULT 'normal',
    status                 VARCHAR(16)  NOT NULL DEFAULT 'ACTIVE',
    last_accessed_at       TIMESTAMPTZ  NULL,
    access_count           INT          NOT NULL DEFAULT 0,
    created_at             TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at             TIMESTAMPTZ  NOT NULL DEFAULT now(),
    expires_at             TIMESTAMPTZ  NOT NULL,
    deleted_at             TIMESTAMPTZ  NULL
);

CREATE INDEX IF NOT EXISTS idx_ultm_user_status ON user_long_term_memory (user_id, status);
CREATE INDEX IF NOT EXISTS idx_ultm_user_key ON user_long_term_memory (user_id, memory_key);
CREATE INDEX IF NOT EXISTS idx_ultm_expires ON user_long_term_memory (expires_at);
CREATE INDEX IF NOT EXISTS idx_ultm_embedding ON user_long_term_memory USING hnsw (embedding vector_cosine_ops);

-- ------------------------------------------------------------
-- LangGraph checkpoint
-- 由 Python 侧 AsyncPostgresSaver.setup() 首次启动时自动建表
-- （checkpoint_migrations / checkpoints / checkpoint_blobs / checkpoint_writes），
-- 此处不手工建表，避免与库内版本定义不一致。
-- ------------------------------------------------------------
