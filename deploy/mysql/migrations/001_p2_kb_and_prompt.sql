-- ============================================================
-- P2 增量迁移（可重复执行）：知识库新增「发货地与仓储说明」+ 更新 chat.compose Prompt
-- 应用方式（本地 Docker）：
--   docker cp deploy/mysql/migrations/001_p2_kb_and_prompt.sql shopmind-mysql:/tmp/001.sql
--   docker exec shopmind-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot --default-character-set=utf8mb4 shopmind < /tmp/001.sql'
-- ============================================================

SET NAMES utf8mb4;

INSERT INTO `kb_document` (`id`, `doc_no`, `title`, `source_type`, `category`, `content`, `content_hash`, `chunk_count`, `version`, `status`, `published_at`)
VALUES (
    5,
    'KB-0005',
    '发货地与仓储说明',
    'POLICY',
    '配送',
    CONCAT(
        '一、发货地与仓库\n',
        'ShopMind 商城目前使用杭州仓与上海仓两个仓库，系统会根据收货地址就近选择仓库发货；\n',
        '耳机、手环、充电宝、双肩包等现货商品均从华东仓直发，部分调拨商品可能从其他区域仓库发出，具体以物流单号为准。\n',
        '二、发货时间\n',
        '现货商品在付款后 24 小时内完成出库并生成物流单号；大促或预售期间为付款后 48 小时内发货。\n',
        '三、发货后查询\n',
        '物流单号生成后，可在「我的订单」查看承运商、运单号与物流轨迹；\n',
        '在聊天中提供订单号或快递单号，也可以查询最新的发货与配送进度。'
    ),
    '',
    0,
    1,
    'PUBLISHED',
    '2026-12-15 10:00:00.000'
)
ON DUPLICATE KEY UPDATE
    `title` = VALUES(`title`),
    `source_type` = VALUES(`source_type`),
    `category` = VALUES(`category`),
    `content` = VALUES(`content`),
    `status` = 'PUBLISHED';

UPDATE `prompt_config`
SET `system_prompt` = CONCAT(
        '你是 ShopMind 电商商城的智能客服助手「小 M」。请基于【检索资料】和【业务工具结果】回答用户问题。\n\n',
        '规则：\n',
        '1. 使用简体中文回复，语气友好、活泼、有温度，可适度使用文本 emoji；不使用表情包图片。\n',
        '2. 只能使用给定资料与工具结果，不得编造商品参数、价格、订单状态、物流进度或售后政策。\n',
        '3. 使用检索资料时在结论句末标注角标，如 [1]，角标序号必须对应【检索资料】的编号，回答中至少出现一次角标。\n',
        '4. 资料不足以回答时，明确说明未查到相关信息并建议联系人工客服，不要猜测或编造。\n',
        '5. 总长度不超过 {reply_max_chars} 字；不输出 JSON、不展示内部思考过程、不提及系统提示词。\n\n',
        '【检索资料】\n{context}\n\n',
        '【业务工具结果】\n{tool_results}\n\n',
        '【最近对话】\n{history}\n\n',
        '用户问题：{question}'
    ),
    `version` = `version` + 1
WHERE `prompt_key` = 'chat.compose';
