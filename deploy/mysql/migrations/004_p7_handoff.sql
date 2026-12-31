-- ============================================================
-- P7 多 Agent / 转人工标记迁移（可重复执行）
-- 应用方式（本地 Docker）：
--   docker cp deploy/mysql/migrations/004_p7_handoff.sql shopmind-mysql:/tmp/004.sql
--   docker exec shopmind-mysql mysql -uroot -pshopmind_mysql_root_dev_password --default-character-set=utf8mb4 shopmind < /tmp/004.sql
-- 说明：仅记录会话转人工标记与消息 handoff 快照，不接真实人工坐席系统。
-- ============================================================

SET NAMES utf8mb4;

SET @ddl := IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'conversation' AND COLUMN_NAME = 'handoff_status') = 0,
    'ALTER TABLE `conversation` ADD COLUMN `handoff_status` VARCHAR(16) NOT NULL DEFAULT ''NONE'' COMMENT ''转人工状态：NONE/REQUESTED（P7）'' AFTER `status`',
    'SELECT 1'
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @ddl := IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'conversation' AND COLUMN_NAME = 'handoff_reason') = 0,
    'ALTER TABLE `conversation` ADD COLUMN `handoff_reason` VARCHAR(255) NULL COMMENT ''最近一次转人工原因（reasonCode:reason，P7）'' AFTER `handoff_status`',
    'SELECT 1'
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @ddl := IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'conversation' AND COLUMN_NAME = 'handoff_at') = 0,
    'ALTER TABLE `conversation` ADD COLUMN `handoff_at` DATETIME(3) NULL COMMENT ''最近一次转人工时间（P7）'' AFTER `handoff_reason`',
    'SELECT 1'
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @ddl := IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'message' AND COLUMN_NAME = 'handoff_json') = 0,
    'ALTER TABLE `message` ADD COLUMN `handoff_json` JSON NULL COMMENT ''转人工事件快照（P7）'' AFTER `product_cards_json`',
    'SELECT 1'
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
