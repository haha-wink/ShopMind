-- ============================================================
-- P7 人物画像/称呼频繁更替降级：画像变更审计（可重复执行）
-- 规则：24h 内同一主题首次变更自动生效并记 AUTO_UPDATE；再次冲突记 CONFLICT_PENDING
--       并暂不覆盖；连续冲突超过上限记 UNSTABLE，暂停自动覆盖并在召回时抑制画像记忆；
--       不稳定期间再次冲突记 REJECTED。所有记录带 request_id 与变更前后值便于回溯。
-- ============================================================

CREATE TABLE IF NOT EXISTS profile_change_audit (
    id           BIGSERIAL    PRIMARY KEY,
    user_id      VARCHAR(64)  NOT NULL,
    memory_key   VARCHAR(128) NOT NULL,
    action       VARCHAR(32)  NOT NULL,
    before_value TEXT         NULL,
    after_value  TEXT         NULL,
    request_id   VARCHAR(64)  NULL,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_profile_audit_user_key_time
    ON profile_change_audit (user_id, memory_key, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_profile_audit_user_time
    ON profile_change_audit (user_id, created_at DESC);

COMMENT ON TABLE profile_change_audit IS 'P7 画像/称呼变更与降级审计（按 user_id + memory_key 24h 窗口判定）';
COMMENT ON COLUMN profile_change_audit.action IS 'CREATE | AUTO_UPDATE | CONFLICT_PENDING | UNSTABLE | REJECTED | CONFIRMED';
