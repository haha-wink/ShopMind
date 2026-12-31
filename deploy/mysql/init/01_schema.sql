-- ============================================================
-- ShopMind 业务库 DDL（MySQL 8.4）
-- 约定：InnoDB / utf8mb4_0900_ai_ci / DATETIME(3) / BIGINT UNSIGNED 主键
-- 首次启动容器时由 /docker-entrypoint-initdb.d 自动执行（库已由 MYSQL_DATABASE 创建）
-- ============================================================

SET NAMES utf8mb4;

-- ------------------------------------------------------------
-- 1. 用户
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `user` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '用户ID',
    `username`      VARCHAR(64)     NOT NULL COMMENT '登录名',
    `password_hash` VARCHAR(128)    NOT NULL COMMENT '密码哈希（Spring DelegatingPasswordEncoder 格式，如 {bcrypt}...）',
    `nickname`      VARCHAR(64)     NOT NULL DEFAULT '' COMMENT '昵称',
    `phone`         VARCHAR(32)     DEFAULT NULL COMMENT '手机号',
    `email`         VARCHAR(128)    DEFAULT NULL COMMENT '邮箱',
    `status`        TINYINT         NOT NULL DEFAULT 1 COMMENT '1=正常 0=禁用',
    `created_at`    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_username` (`username`),
    UNIQUE KEY `uk_user_phone` (`phone`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '用户';

-- ------------------------------------------------------------
-- 2. 商品（SPU）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `product` (
    `id`             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '商品ID',
    `product_no`     VARCHAR(32)     NOT NULL COMMENT '商品编号',
    `name`           VARCHAR(128)    NOT NULL COMMENT '商品名称',
    `category`       VARCHAR(64)     NOT NULL DEFAULT '' COMMENT '类目',
    `brand`          VARCHAR(64)     NOT NULL DEFAULT '' COMMENT '品牌',
    `description`    TEXT            NULL COMMENT '商品描述',
    `main_image_url` VARCHAR(512)    NOT NULL DEFAULT '' COMMENT '主图地址',
    `status`         TINYINT         NOT NULL DEFAULT 1 COMMENT '1=在售 0=下架',
    `created_at`     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_product_no` (`product_no`),
    KEY `idx_product_category` (`category`),
    KEY `idx_product_name` (`name`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '商品';

-- ------------------------------------------------------------
-- 3. SKU
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `sku` (
    `id`             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT 'SKU ID',
    `product_id`     BIGINT UNSIGNED NOT NULL COMMENT '所属商品ID',
    `sku_no`         VARCHAR(64)     NOT NULL COMMENT 'SKU 编号',
    `name`           VARCHAR(128)    NOT NULL COMMENT '规格名（如 曜石黑）',
    `spec_json`      JSON            NULL COMMENT '规格明细，如 {"color":"曜石黑"}',
    `price`          DECIMAL(10, 2)  NOT NULL COMMENT '销售价',
    `original_price` DECIMAL(10, 2)  NULL COMMENT '划线价',
    `status`         TINYINT         NOT NULL DEFAULT 1 COMMENT '1=在售 0=下架',
    `created_at`     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_sku_no` (`sku_no`),
    KEY `idx_sku_product` (`product_id`),
    CONSTRAINT `fk_sku_product` FOREIGN KEY (`product_id`) REFERENCES `product` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = 'SKU';

-- ------------------------------------------------------------
-- 4. 库存
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `inventory` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '库存ID',
    `sku_id`          BIGINT UNSIGNED NOT NULL COMMENT 'SKU ID',
    `total_stock`     INT             NOT NULL DEFAULT 0 COMMENT '总库存',
    `available_stock` INT             NOT NULL DEFAULT 0 COMMENT '可售库存',
    `locked_stock`    INT             NOT NULL DEFAULT 0 COMMENT '锁定库存（下单未支付）',
    `updated_at`      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_inventory_sku` (`sku_id`),
    CONSTRAINT `fk_inventory_sku` FOREIGN KEY (`sku_id`) REFERENCES `sku` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '库存';

-- ------------------------------------------------------------
-- 5. 订单
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `orders` (
    `id`               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '订单ID',
    `order_no`         VARCHAR(32)     NOT NULL COMMENT '订单号',
    `user_id`          BIGINT UNSIGNED NOT NULL COMMENT '下单用户ID',
    `status`           VARCHAR(24)     NOT NULL COMMENT 'PENDING_PAYMENT/PAID/SHIPPED/DELIVERED/CANCELLED/CLOSED',
    `total_amount`     DECIMAL(10, 2)  NOT NULL DEFAULT 0.00 COMMENT '订单总额',
    `pay_amount`       DECIMAL(10, 2)  NOT NULL DEFAULT 0.00 COMMENT '实付金额',
    `receiver_name`    VARCHAR(64)     NOT NULL DEFAULT '' COMMENT '收货人',
    `receiver_phone`   VARCHAR(32)     NOT NULL DEFAULT '' COMMENT '收货电话',
    `receiver_address` VARCHAR(255)    NOT NULL DEFAULT '' COMMENT '收货地址',
    `carrier`          VARCHAR(64)     NULL COMMENT '承运商',
    `tracking_no`      VARCHAR(64)     NULL COMMENT '运单号',
    `paid_at`          DATETIME(3)     NULL COMMENT '支付时间',
    `shipped_at`       DATETIME(3)     NULL COMMENT '发货时间',
    `delivered_at`     DATETIME(3)     NULL COMMENT '签收时间',
    `created_at`       DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`       DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_orders_order_no` (`order_no`),
    KEY `idx_orders_user_created` (`user_id`, `created_at`),
    KEY `idx_orders_status_created` (`status`, `created_at`),
    CONSTRAINT `fk_orders_user` FOREIGN KEY (`user_id`) REFERENCES `user` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '订单';

-- ------------------------------------------------------------
-- 6. 订单明细
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `order_items` (
    `id`           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '明细ID',
    `order_id`     BIGINT UNSIGNED NOT NULL COMMENT '订单ID',
    `product_id`   BIGINT UNSIGNED NOT NULL COMMENT '商品ID（冗余）',
    `sku_id`       BIGINT UNSIGNED NOT NULL COMMENT 'SKU ID（冗余）',
    `product_name` VARCHAR(128)    NOT NULL COMMENT '商品名快照',
    `sku_name`     VARCHAR(128)    NOT NULL COMMENT '规格名快照',
    `unit_price`   DECIMAL(10, 2)  NOT NULL COMMENT '成交单价',
    `quantity`     INT             NOT NULL COMMENT '数量',
    `subtotal`     DECIMAL(10, 2)  NOT NULL COMMENT '小计',
    `created_at`   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_order_items_order` (`order_id`),
    KEY `idx_order_items_sku` (`sku_id`),
    CONSTRAINT `fk_order_items_order` FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '订单明细';

-- ------------------------------------------------------------
-- 7. 物流轨迹
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `logistics_trace` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '轨迹ID',
    `order_id`    BIGINT UNSIGNED NOT NULL COMMENT '订单ID',
    `order_no`    VARCHAR(32)     NOT NULL COMMENT '订单号（冗余）',
    `trace_time`  DATETIME(3)     NOT NULL COMMENT '轨迹时间',
    `status`      VARCHAR(32)     NOT NULL COMMENT 'CREATED/PICKED_UP/IN_TRANSIT/OUT_FOR_DELIVERY/SIGNED',
    `description` VARCHAR(255)    NOT NULL COMMENT '轨迹描述',
    `location`    VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '所在城市/网点',
    `created_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_logistics_order_time` (`order_no`, `trace_time`),
    KEY `idx_logistics_order_id` (`order_id`),
    CONSTRAINT `fk_logistics_order` FOREIGN KEY (`order_id`) REFERENCES `orders` (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '物流轨迹';

-- ------------------------------------------------------------
-- 8. 售后工单（V1 只建表，写操作后置）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `after_sale_ticket` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '工单ID',
    `ticket_no`   VARCHAR(32)     NOT NULL COMMENT '工单号',
    `user_id`     BIGINT UNSIGNED NOT NULL COMMENT '提交用户ID',
    `order_id`    BIGINT UNSIGNED NULL COMMENT '关联订单ID',
    `order_no`    VARCHAR(32)     NULL COMMENT '关联订单号',
    `type`        VARCHAR(24)     NOT NULL COMMENT 'REFUND/RETURN/EXCHANGE/COMPLAINT',
    `reason`      VARCHAR(255)    NOT NULL DEFAULT '' COMMENT '原因摘要',
    `description` TEXT            NULL COMMENT '详细描述',
    `status`      VARCHAR(24)     NOT NULL DEFAULT 'OPEN' COMMENT 'OPEN/PROCESSING/RESOLVED/REJECTED/CLOSED',
    `created_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_after_sale_ticket_no` (`ticket_no`),
    KEY `idx_after_sale_user_status` (`user_id`, `status`),
    KEY `idx_after_sale_order_no` (`order_no`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '售后工单';

-- ------------------------------------------------------------
-- 9. 会话
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `conversation` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '会话ID',
    `user_id`         BIGINT UNSIGNED NOT NULL COMMENT '用户ID',
    `title`           VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '会话标题（取首条消息摘要）',
    `status`          TINYINT         NOT NULL DEFAULT 1 COMMENT '1=正常 0=关闭',
    `handoff_status`  VARCHAR(16)     NOT NULL DEFAULT 'NONE' COMMENT '转人工状态：NONE/REQUESTED（P7）',
    `handoff_reason`  VARCHAR(255)    NULL COMMENT '最近一次转人工原因（reasonCode:reason，P7）',
    `handoff_at`      DATETIME(3)     NULL COMMENT '最近一次转人工时间（P7）',
    `last_message_at` DATETIME(3)     NULL COMMENT '最后消息时间',
    `created_at`      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_conversation_user_updated` (`user_id`, `updated_at`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '会话';

-- ------------------------------------------------------------
-- 10. 消息
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `message` (
    `id`                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '消息ID',
    `conversation_id`     BIGINT UNSIGNED NOT NULL COMMENT '会话ID',
    `user_id`             BIGINT UNSIGNED NOT NULL COMMENT '用户ID',
    `role`                VARCHAR(16)     NOT NULL COMMENT 'user/assistant/system',
    `content`             TEXT            NOT NULL COMMENT '消息内容',
    `client_message_id`   VARCHAR(64)     NULL COMMENT '客户端消息ID（幂等去重）',
    `request_id`          VARCHAR(64)     NULL COMMENT '本轮 requestId',
    `finish_reason`       VARCHAR(24)     NULL COMMENT 'assistant 消息：completed/refused/degraded/error',
    `citations_json`      JSON            NULL COMMENT '引用列表快照',
    `product_cards_json`  JSON            NULL COMMENT '商品卡片快照',
    `handoff_json`        JSON            NULL COMMENT '转人工事件快照（P7）',
    `prompt_tokens`       INT             NOT NULL DEFAULT 0,
    `completion_tokens`   INT             NOT NULL DEFAULT 0,
    `latency_ms`          INT             NOT NULL DEFAULT 0,
    `created_at`          DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_message_conv_client` (`conversation_id`, `client_message_id`),
    KEY `idx_message_conv_id` (`conversation_id`, `id`),
    KEY `idx_message_request_id` (`request_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '消息';

-- ------------------------------------------------------------
-- 11. 知识库文档（元数据；切片与向量在 PostgreSQL 的 kb_chunk）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `kb_document` (
    `id`           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '文档ID',
    `doc_no`       VARCHAR(32)     NOT NULL COMMENT '文档编号',
    `title`        VARCHAR(255)    NOT NULL COMMENT '标题',
    `source_type`  VARCHAR(24)     NOT NULL DEFAULT 'FAQ' COMMENT 'FAQ/POLICY/MANUAL',
    `category`     VARCHAR(64)     NOT NULL DEFAULT '' COMMENT '分类',
    `content`         LONGTEXT        NULL COMMENT '原文（向量化源）',
    `content_hash`    CHAR(64)        NOT NULL DEFAULT '' COMMENT '原文 SHA-256',
    `source_url`      VARCHAR(512)    NOT NULL DEFAULT '' COMMENT '来源链接/文件路径（P4/P6）',
    `effective_from`  DATETIME(3)     NULL COMMENT '生效开始时间（Asia/Shanghai）',
    `effective_until` DATETIME(3)     NULL COMMENT '生效结束时间（Asia/Shanghai）',
    `visibility`      VARCHAR(16)     NOT NULL DEFAULT 'PUBLIC' COMMENT '可见范围（PUBLIC/内部，P6 预留）',
    `chunk_count`     INT             NOT NULL DEFAULT 0 COMMENT '切片数',
    `version`         INT             NOT NULL DEFAULT 1 COMMENT '版本号',
    `status`          VARCHAR(16)     NOT NULL DEFAULT 'DRAFT' COMMENT 'DRAFT/PUBLISHED/ARCHIVED',
    `published_at`    DATETIME(3)     NULL COMMENT '发布时间',
    `created_at`   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_kb_document_no` (`doc_no`),
    KEY `idx_kb_document_status` (`status`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '知识库文档';

-- ------------------------------------------------------------
-- 12. Prompt 配置
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `prompt_config` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '配置ID',
    `prompt_key`    VARCHAR(64)     NOT NULL COMMENT 'Prompt 键，如 chat.compose',
    `name`          VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '中文名',
    `system_prompt` MEDIUMTEXT      NOT NULL COMMENT 'Prompt 正文',
    `version`       INT             NOT NULL DEFAULT 1 COMMENT '版本号',
    `status`        TINYINT         NOT NULL DEFAULT 1 COMMENT '1=启用 0=停用',
    `created_at`    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`    DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_prompt_config_key_version` (`prompt_key`, `version`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = 'Prompt 配置';

-- ------------------------------------------------------------
-- 13. 模型配置（api_key_ref 只存环境变量名，不存明文 Key）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `model_config` (
    `id`          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '配置ID',
    `config_key`  VARCHAR(64)     NOT NULL COMMENT '配置键，如 llm_default/embedding_default/rerank_default',
    `provider`    VARCHAR(32)     NOT NULL COMMENT '供应商，如 dashscope',
    `model`       VARCHAR(64)     NOT NULL COMMENT '模型名',
    `base_url`    VARCHAR(255)    NOT NULL COMMENT '接口地址',
    `api_key_ref` VARCHAR(128)    NOT NULL COMMENT 'API Key 所在环境变量名',
    `temperature` DECIMAL(3, 2)   NULL COMMENT '采样温度',
    `max_tokens`  INT             NULL COMMENT '最大输出 token',
    `dimension`   INT             NULL COMMENT '向量维度（embedding）',
    `enabled`     TINYINT         NOT NULL DEFAULT 1 COMMENT '1=启用 0=停用',
    `extra_json`  JSON            NULL COMMENT '扩展参数',
    `created_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`  DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_model_config_key` (`config_key`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '模型配置';

-- ------------------------------------------------------------
-- 14. LLM 调用日志
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `llm_call_log` (
    `id`                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '日志ID',
    `request_id`        VARCHAR(64)     NOT NULL COMMENT 'requestId',
    `conversation_id`   BIGINT UNSIGNED NULL COMMENT '会话ID',
    `user_id`           BIGINT UNSIGNED NULL COMMENT '用户ID',
    `call_type`         VARCHAR(24)     NOT NULL COMMENT 'chat/embedding/rerank',
    `provider`          VARCHAR(32)     NOT NULL COMMENT '供应商',
    `model`             VARCHAR(64)     NOT NULL COMMENT '模型',
    `prompt_tokens`     INT             NOT NULL DEFAULT 0,
    `completion_tokens` INT             NOT NULL DEFAULT 0,
    `total_tokens`      INT             NOT NULL DEFAULT 0,
    `latency_ms`        INT             NOT NULL DEFAULT 0,
    `status`            VARCHAR(16)     NOT NULL COMMENT 'SUCCESS/FAILED',
    `error_code`        VARCHAR(64)     NULL COMMENT '失败错误码',
    `created_at`        DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_llm_call_request` (`request_id`),
    KEY `idx_llm_call_created` (`created_at`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = 'LLM 调用日志';

-- ------------------------------------------------------------
-- 15. 工具调用日志
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `tool_call_log` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '日志ID',
    `request_id`      VARCHAR(64)     NOT NULL COMMENT 'requestId',
    `conversation_id` BIGINT UNSIGNED NULL COMMENT '会话ID',
    `user_id`         BIGINT UNSIGNED NULL COMMENT '用户ID',
    `tool_name`       VARCHAR(64)     NOT NULL COMMENT '工具名，如 order_query',
    `args_json`       JSON            NULL COMMENT '入参快照',
    `result_summary`  VARCHAR(512)    NOT NULL DEFAULT '' COMMENT '结果摘要（不存全量敏感数据）',
    `status`          VARCHAR(16)     NOT NULL COMMENT 'SUCCESS/FAILED',
    `error_code`      VARCHAR(64)     NULL COMMENT '失败错误码',
    `latency_ms`      INT             NOT NULL DEFAULT 0,
    `created_at`      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_tool_call_request` (`request_id`),
    KEY `idx_tool_call_name_created` (`tool_name`, `created_at`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = '工具调用日志';

-- ------------------------------------------------------------
-- 16. Outbox 事件
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `outbox_event` (
    `id`             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '事件ID',
    `event_type`     VARCHAR(64)     NOT NULL COMMENT '事件类型，如 chat.turn.completed',
    `aggregate_type` VARCHAR(64)     NOT NULL COMMENT '聚合类型，如 conversation',
    `aggregate_id`   VARCHAR(64)     NOT NULL COMMENT '聚合ID',
    `payload_json`   JSON            NOT NULL COMMENT '事件体',
    `status`         VARCHAR(16)     NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING/PROCESSING/SENT/FAILED',
    `retry_count`    INT             NOT NULL DEFAULT 0 COMMENT '重试次数',
    `available_at`   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '可投递时间',
    `created_at`     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    `updated_at`     DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    PRIMARY KEY (`id`),
    KEY `idx_outbox_status_available` (`status`, `available_at`),
    KEY `idx_outbox_aggregate` (`aggregate_type`, `aggregate_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = 'Outbox 事件';

-- ------------------------------------------------------------
-- 17. 活动主表（P4）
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
