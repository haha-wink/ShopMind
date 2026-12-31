-- ============================================================
-- P4 增量迁移（可重复执行）：活动/政策结构化表 + 同步日志 + kb_document 元数据字段
-- 应用方式（本地 Docker）：
--   docker cp deploy/mysql/migrations/002_p4_activity.sql shopmind-mysql:/tmp/002.sql
--   docker exec shopmind-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot --default-character-set=utf8mb4 shopmind < /tmp/002.sql'
-- 说明：活动结构化数据由本地 Markdown（content/activities/*.md）同步写入，本迁移只建表/补列。
-- ============================================================

SET NAMES utf8mb4;

-- ------------------------------------------------------------
-- 17. 活动主表
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `activity` (
    `id`           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '活动ID',
    `activity_no`  VARCHAR(32)     NOT NULL COMMENT '活动编号，如 ACT-0001',
    `title`        VARCHAR(128)    NOT NULL COMMENT '活动名称',
    `type`         VARCHAR(24)     NOT NULL COMMENT 'FULL_REDUCTION/FREE_SHIPPING/LIMITED_DISCOUNT',
    `scope`        VARCHAR(16)     NOT NULL DEFAULT 'ALL' COMMENT '适用范围：ALL/PRODUCT（分类范围预留）',
    `start_at`     DATETIME(3)     NOT NULL COMMENT '生效开始时间（Asia/Shanghai）',
    `end_at`       DATETIME(3)     NOT NULL COMMENT '失效结束时间（Asia/Shanghai）',
    `status`       VARCHAR(16)     NOT NULL DEFAULT 'ACTIVE' COMMENT 'ACTIVE/ENDED/DISABLED',
    `version`      INT             NOT NULL DEFAULT 1 COMMENT '版本号（内容变化递增）',
    `source`       VARCHAR(32)     NOT NULL DEFAULT 'MARKDOWN' COMMENT '来源，如 MARKDOWN',
    `source_url`   VARCHAR(512)    NOT NULL DEFAULT '' COMMENT '来源文件/链接',
    `content_hash` CHAR(64)        NOT NULL DEFAULT '' COMMENT '源内容 SHA-256',
    `description`  TEXT            NULL COMMENT '活动规则说明文本（同步为 KB 文档正文）',
    `created_at`   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_activity_no` (`activity_no`),
    KEY `idx_activity_status_window` (`status`, `start_at`, `end_at`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '活动主表（P4）';

-- ------------------------------------------------------------
-- 18. 活动规则表（一活动一规则）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `activity_rule` (
    `id`               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '规则ID',
    `activity_id`      BIGINT UNSIGNED NOT NULL COMMENT '活动ID',
    `rule_type`        VARCHAR(24)     NOT NULL COMMENT 'FULL_REDUCTION/FREE_SHIPPING/LIMITED_DISCOUNT',
    `threshold_amount` DECIMAL(10, 2)  NULL COMMENT '门槛金额（满 X）',
    `discount_amount`  DECIMAL(10, 2)  NULL COMMENT '立减金额（减 Y）',
    `discount_rate`    DECIMAL(5, 4)   NULL COMMENT '折扣率（0.8500=8.5折）',
    `discount_price`   DECIMAL(10, 2)  NULL COMMENT '折扣价（限时价）',
    `max_discount`     DECIMAL(10, 2)  NULL COMMENT '折扣封顶金额',
    `shipping_fee`     DECIMAL(10, 2)  NULL COMMENT '包邮活动对应的基础运费（元）',
    `category`         VARCHAR(64)     NULL COMMENT '预留分类范围字段（不参与计算）',
    `created_at`       DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`       DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_activity_rule_activity` (`activity_id`),
    CONSTRAINT `fk_activity_rule_activity` FOREIGN KEY (`activity_id`) REFERENCES `activity` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '活动规则表（P4）';

-- ------------------------------------------------------------
-- 19. 活动-指定商品范围
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `activity_product` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '范围ID',
    `activity_id` BIGINT UNSIGNED NOT NULL COMMENT '活动ID',
    `product_id`  BIGINT UNSIGNED NOT NULL COMMENT '指定商品ID',
    `created_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_activity_product` (`activity_id`, `product_id`),
    KEY `idx_activity_product_product` (`product_id`),
    CONSTRAINT `fk_activity_product_activity` FOREIGN KEY (`activity_id`) REFERENCES `activity` (`id`),
    CONSTRAINT `fk_activity_product_product` FOREIGN KEY (`product_id`) REFERENCES `product` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '活动指定商品范围（P4）';

-- ------------------------------------------------------------
-- 20. 活动同步日志
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `activity_sync_log` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '日志ID',
    `source_file` VARCHAR(255)    NOT NULL DEFAULT '' COMMENT '来源文件（失败定位用，* 表示汇总）',
    `status`      VARCHAR(16)     NOT NULL COMMENT 'SUCCESS/FAILED',
    `message`     VARCHAR(512)    NOT NULL DEFAULT '' COMMENT '同步结果/失败原因',
    `created_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_activity_sync_log_created` (`created_at`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '活动同步日志（P4）';

-- ------------------------------------------------------------
-- kb_document 元数据字段（P4/P6 增量，幂等补列）
-- ------------------------------------------------------------
SET @col_exists := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'kb_document' AND COLUMN_NAME = 'source_url');
SET @ddl := IF(@col_exists = 0,
    'ALTER TABLE `kb_document` ADD COLUMN `source_url` VARCHAR(512) NOT NULL DEFAULT '''' COMMENT ''来源链接/文件路径（P4/P6）'' AFTER `content_hash`',
    'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @col_exists := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'kb_document' AND COLUMN_NAME = 'effective_from');
SET @ddl := IF(@col_exists = 0,
    'ALTER TABLE `kb_document` ADD COLUMN `effective_from` DATETIME(3) NULL COMMENT ''生效开始时间（Asia/Shanghai）'' AFTER `source_url`',
    'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @col_exists := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'kb_document' AND COLUMN_NAME = 'effective_until');
SET @ddl := IF(@col_exists = 0,
    'ALTER TABLE `kb_document` ADD COLUMN `effective_until` DATETIME(3) NULL COMMENT ''生效结束时间（Asia/Shanghai）'' AFTER `effective_from`',
    'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @col_exists := (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'kb_document' AND COLUMN_NAME = 'visibility');
SET @ddl := IF(@col_exists = 0,
    'ALTER TABLE `kb_document` ADD COLUMN `visibility` VARCHAR(16) NOT NULL DEFAULT ''PUBLIC'' COMMENT ''可见范围（PUBLIC/内部，P6 预留）'' AFTER `effective_until`',
    'SELECT 1');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;
