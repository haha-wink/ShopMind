-- ============================================================
-- P5 三级记忆体系（PostgreSQL 16 + pgvector）
-- 短期记忆 conversation_memory：按 conversation_id + user_id 隔离，默认 7 天 TTL
-- 长期记忆 user_long_term_memory：按 user_id 严格隔离，结构化 + embedding，默认 50 条 / 180 天
-- 可重复执行（IF NOT EXISTS）
-- ============================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ------------------------------------------------------------
-- 短期记忆：会话级滚动摘要 / 槽位 / 任务状态 / 工具结果摘要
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

COMMENT ON TABLE conversation_memory IS 'P5 短期会话记忆（按 conversation_id + user_id 隔离，默认 7 天 TTL）';
COMMENT ON COLUMN conversation_memory.summary IS '超出 20 轮的滚动摘要（保留早期会话关键信息）';
COMMENT ON COLUMN conversation_memory.slots IS '已确认槽位/实体，如 {"orderNo":"SM...","productKeyword":"耳机"}';
COMMENT ON COLUMN conversation_memory.task_state IS '任务进度，如 {"pendingQuestion":"...","lastRoute":"order"}';
COMMENT ON COLUMN conversation_memory.tool_summary IS '最近工具结果摘要';

-- ------------------------------------------------------------
-- 长期记忆：用户级偏好/称呼/重要事实/带有效期业务事件
-- ------------------------------------------------------------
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

COMMENT ON TABLE user_long_term_memory IS 'P5 长期用户记忆（按 user_id 严格隔离；默认 ≤50 条、TTL 180 天）';
COMMENT ON COLUMN user_long_term_memory.memory_key IS '同用户去重键，如 nickname / preference:耳机 / explicit:...';
COMMENT ON COLUMN user_long_term_memory.content IS '非敏感记忆正文；敏感记忆为空（密文在 content_enc）';
COMMENT ON COLUMN user_long_term_memory.content_enc IS '敏感字段 AES-GCM 密文（密钥来自环境变量 MEMORY_ENCRYPTION_KEY）';
COMMENT ON COLUMN user_long_term_memory.pinned IS '高优先级/用户明确要求保留，不参与普通条数与时间淘汰';
COMMENT ON COLUMN user_long_term_memory.retention IS 'normal | explicit；explicit 不参与普通淘汰';
COMMENT ON COLUMN user_long_term_memory.status IS 'ACTIVE | DELETED | EXPIRED（软删同时清空向量与密文）';
COMMENT ON COLUMN user_long_term_memory.valid_from IS '业务事件生效时间（NULL 表示无受限）';
COMMENT ON COLUMN user_long_term_memory.valid_until IS '业务事件失效时间（到期不召回，不等 180 天 TTL）';
