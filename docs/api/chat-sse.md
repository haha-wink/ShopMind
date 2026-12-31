# 前端聊天 SSE 契约（Java → Web）

> 版本：v1.5（v1.5 明确两阶段降级：`clarify` 阶段抛出转人工选项仅通过 `token` 正文文本给出，不发送 `handoff` 事件；P0 冻结；P6 增量：`citation` 增加来源链接/版本/生效时间；P7 增量：新增 `handoff` 事件与 `done.finishReason=handoff`；v1.3 补充画像更替/重复提问转人工原因码与前端仅文本提示约定；v1.4 明确 `product_card` 在推荐正文 `token` 之后发送）
> 端点：`POST /api/chat/stream`（`VITE_SSE_PATH`）
> 协议：`text/event-stream`（SSE over POST；前端必须用 `fetch` + `ReadableStream`，不能用 `EventSource`）

## 1. 请求

### 1.1 头部

| Header | 必填 | 说明 |
|---|---|---|
| `Authorization` | 是 | `Bearer <JWT>` |
| `Content-Type` | 是 | `application/json` |
| `Accept` | 是 | `text/event-stream` |
| `X-Request-Id` | 否 | 前端生成的 UUID；缺失时由 Java 生成；响应头回填 |
| `Idempotency-Key` | 否 | 幂等键，默认取 `clientMessageId`；同一 Key 并发/重复提交按 [common-conventions.md](common-conventions.md) §4 处理 |

### 1.2 请求体

```json
{
  "conversationId": "1001",
  "clientMessageId": "8f1c2d34-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
  "message": "我昨天下的订单到哪了？"
}
```

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `conversationId` | string \| null | 否 | 为空表示新会话，由 Java 创建后通过响应头 `X-Conversation-Id` 与 `done` 事件下发 |
| `clientMessageId` | string(uuid) | 是 | 客户端生成，用于去重与幂等 |
| `message` | string | 是 | 去掉首尾空白后长度 1–2000 |

### 1.3 成功响应头

| Header | 说明 |
|---|---|
| `Content-Type` | `text/event-stream;charset=UTF-8` |
| `Cache-Control` | `no-cache` |
| `X-Accel-Buffering` | `no`（禁止 Nginx 缓冲） |
| `X-Request-Id` | 本次请求的 requestId |
| `X-Conversation-Id` | 会话 ID（新建会话时尤其重要） |
| `X-Message-Id` | 本轮用户消息落库后的 messageId |

### 1.4 建立流之前的错误

未鉴权、参数非法、限流、并发流超限、幂等冲突等发生在首字节之前的错误，返回普通 JSON（HTTP 4xx/5xx），结构见 [common-conventions.md](common-conventions.md) §2。

## 2. SSE 帧格式

每个事件帧采用标准 SSE 文本格式，`id` 为本轮内单调递增的 `seq`（从 1 开始）：

```text
id: 3
event: token
data: {"seq":3,"delta":"已为您查询"}

```

约定：

- 事件类型：`token` / `citation` / `product_card` / `tool_status` / `handoff`（P7）/ `done` / `error`
- `event:` / `data:` 冒号后的空格按 SSE 规范是可选的，服务端可能输出 `event:token`，客户端解析需兼容
- `data` 永远是**单行 JSON**，UTF-8，不使用多行 `data:`
- `seq` 在同一轮内严格递增，前端可用于去重与乱序丢弃
- 心跳：空闲超过 15 秒发送一行注释 `: keepalive`，前端忽略
- 一轮只允许一个终止事件：`done` 或 `error`；之后连接关闭
- 整轮超时 `SSE_TIMEOUT_SECONDS=120`；超时视为终止，发 `error`（`code=AI_SERVICE_TIMEOUT`）

## 3. 事件定义

### 3.1 `token` — 正文增量

```json
{"seq":3,"delta":"支持七天无理由退货"}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `seq` | int | 序号 |
| `delta` | string | 增量文本，前端按到达顺序拼接为回答正文 |

约束：最终正文总长度 ≤ `REPLY_MAX_CHARS=300` 字（含引用角标不计入）。

### 3.2 `citation` — 引用来源

RAG 命中且被回答引用时发送，**推荐在首个 `token` 之前发送**，保证角标先渲染。

```json
{
  "seq":1,
  "citations":[
    {
      "index":1,
      "docId":"2",
      "docNo":"KB-0002",
      "title":"退换货政策",
      "snippet":"签收后 7 天内可申请无理由退货……",
      "score":0.86,
      "sourceUrl":"http://localhost:5173/sources/KB-0002",
      "version":1,
      "effectiveAt":"2026-12-01T10:00:00+08:00"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `index` | int | 从 1 开始，对应正文中的角标 `[index]` |
| `docId` / `docNo` | string | `kb_document` 的主键 / 业务编号 |
| `title` | string | 文档标题 |
| `snippet` | string | 命中的片段，≤120 字，前端可做摘要展示 |
| `score` | number | Rerank 归一化分数（0–1）；Rerank 关闭时为混合检索归一化分数 |
| `sourceUrl` | string | 可点击来源页链接（P6 增量）：优先使用 `kb_chunk.metadata.sourceUrl`（若为 http/https），否则拼接 `{WEB_BASE_URL}/sources/{docNo}`；来源页 `GET /api/sources/{docNo}` 展示原始文档标题/正文/版本/生效时间/原始文件路径 |
| `version` | int | 文档版本号（P6 增量，来自 `kb_chunk.metadata.version`，默认 1） |
| `effectiveAt` | string \| null | 生效时间（P6 增量，优先 `effectiveFrom`，否则文档 `updatedAt`；无则为 `null`） |

同一轮只发一次（按 `index` 去重）。引用角标 `[n]` 与 `citations[].index` 必须一一对应；`citations` 顺序即参考资料编号顺序（已按阈值过滤与 Rerank 结果排序）。

### 3.3 `product_card` — 商品卡片

涉及商品推荐/商品咨询且 Java 校验了商品与库存后发送，**在终止事件之前**；v1.4 起在推荐/商品正文 `token`（及系统链接文本）输出完成后发送，保证用户先看到推荐回答，再看到正文下方的商品卡片与链接（幂等重放顺序同样先 `token` 后 `product_card`）。

```json
{
  "seq":5,
  "products":[
    {
      "productId":"1001",
      "name":"无线蓝牙降噪耳机 X1",
      "category":"数码配件",
      "brand":"ShopMind",
      "minPrice":"299.00",
      "maxPrice":"349.00",
      "imageUrl":"/images/products/x1.png",
      "productUrl":"http://localhost:5173/products/1001",
      "inStock":true,
      "skus":[
        {"skuId":"2001","skuName":"曜石黑","price":"299.00","stockStatus":"IN_STOCK"},
        {"skuId":"2002","skuName":"云朵白","price":"299.00","stockStatus":"IN_STOCK"},
        {"skuId":"2003","skuName":"旗舰版·曜石黑","price":"349.00","stockStatus":"OUT_OF_STOCK"}
      ]
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `productId` | string | 商品主键（同一商品只出现一张卡片） |
| `name` / `category` / `brand` | string | 商品名 / 品类（MySQL） / 品牌 |
| `minPrice` / `maxPrice` | string(decimal) | 该商品 SKU 价格区间，保留两位小数 |
| `imageUrl` | string | 主图（可选；资源缺失或无素材时前端隐藏） |
| `productUrl` | string | 商品详情链接 `{WEB_BASE_URL}/products/{productId}` |
| `inStock` | boolean | 是否存在可售 SKU |
| `skus` | array | SKU 规格列表：`skuId` / `skuName` / `price` / `stockStatus`（`IN_STOCK`/`LOW_STOCK`/`OUT_OF_STOCK`） |

同一轮最多 1 次事件、最多 5 个商品卡片；**同一商品（productId）合并为一张卡片，SKU 聚合在 `skus` 中**（P5 修复；前端同时兼容历史消息按 SKU 平铺的旧格式并自动合并）。推荐/导购回答中的“全部商品”链接统一指向商品总览页 `{WEB_BASE_URL}/products`（按 MySQL 品类模块分组）。

### 3.4 `tool_status` — 工具调用进度

```json
{"seq":2,"tool":"order_query","status":"running","label":"正在查询订单"}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `tool` | enum | `knowledge_search` / `order_query` / `logistics_query` / `product_search` / `activity_query`（P4） |
| `status` | enum | `running` / `success` / `failed` |
| `label` | string | 用户可读的状态文案（中文，≤16 字） |

前端展示为正文上方的轻量状态条，`done`/`error` 后隐藏。

### 3.5 `done` — 正常终止

```json
{
  "seq":8,
  "conversationId":"1001",
  "messageId":"90012",
  "finishReason":"completed",
  "usage":{"promptTokens":820,"completionTokens":96,"totalTokens":916},
  "latencyMs":2140
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `conversationId` | string | 会话 ID |
| `messageId` | string | 本轮 assistant 消息 ID（落库后） |
| `finishReason` | enum | `completed` 正常完成 / `refused` 拒答（越界问题、无依据、安全拦截）/ `degraded` 降级（模型或工具失败，给出兜底文案）/ `handoff` 转人工（P7，需先发送 `handoff` 事件） |
| `usage` | object | Token 用量，字段可能为 0 |
| `latencyMs` | int | 本轮服务端耗时 |

### 3.6 `error` — 异常终止

```json
{"seq":6,"code":"AI_SERVICE_TIMEOUT","message":"AI 服务响应超时，请稍后重试","requestId":"b0e1…","retryable":true}
```

- 字段与错误码见 [common-conventions.md](common-conventions.md) §3
- 可能出现于正文已输出部分 `token` 之后；已渲染的内容保留，前端追加错误提示与重试按钮
- `error` 之后不再有 `done`

### 3.7 `handoff` — 转人工（P7 增量）

意图识别最终降级为人工接入时发送（用户明确要求人工 / 连续失败 / 高风险投诉售后 / 低置信度连续无法澄清 / 工具连续失败）。**必须在 `done{finishReason:"handoff"}` 之前发送**，且同一轮只发送一次。

```json
{
  "seq":5,
  "reasonCode":"user_request",
  "reason":"用户明确要求转人工",
  "message":"好的，这就为你转接人工客服～ 你可以在「在线人工客服」入口联系我们（每日 9:00-21:00）😊",
  "contact":{
    "label":"在线人工客服",
    "channel":"App/网页「联系客服」入口",
    "hours":"每日 9:00-21:00"
  }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `seq` | int | 序号 |
| `reasonCode` | enum | `user_request` 用户要求 / `high_risk_after_sale` 高风险投诉售后 / `repeated_failure` 连续降级失败 / `low_confidence` 低置信度且无法澄清 / `tool_failure` 工具连续失败 / `profile_churn` 画像称呼短时间频繁更替第三层降级 / `repeated_question` 同一问题反复提问第三层降级 |
| `reason` | string | 内部/前端提示原因（中文，≤120 字） |
| `message` | string | 用户可读的转人工提示文案（≤300 字；通常同时作为 `token` 正文输出并落库，刷新后仍可展示） |
| `contact` | object | 人工入口信息：`label` 入口名称 / `channel` 入口位置 / `hours` 服务时间；不接真实坐席系统 |

约束：

- 转人工轮次的 `done.finishReason` 必须为 `handoff`；可同时输出普通 `token` 文案（`message` 与 `token` 正文一致，如「已为你转接人工客服，人工客服会尽快介入处理你的问题 😊」）
- **前端展示约定（v1.3 / v1.5）**：转人工仅在聊天气泡内以普通文本提示（如「已为你转接人工客服」），**不渲染独立卡片、标签或可点击入口**，避免误导用户点击；`contact` 字段仅作为契约预留（供后续真实坐席接入）
- **两阶段降级（v1.5）**：首次模糊/重复请求不发 `handoff` 事件，也不推转人工；再次模糊/重复时由 `clarify` 节点以普通 `token` 正文给出具体说明并提示「回复「转人工」接入人工客服」作为用户可选项（`done.finishReason=completed`）；用户回复「转人工」或第三次仍模糊/重复时才发送 `handoff` 事件并 `done.finishReason=handoff`（保底）
- Java 收到 `handoff` 事件后将会话标记为转人工（`conversation.handoff_status=REQUESTED`，记录原因与时间），并在 assistant 消息落库 `handoff_json` 快照，供历史加载；历史回显同样只展示正文文本

## 4. 前端处理顺序

1. 读响应头 `X-Conversation-Id` / `X-Message-Id` / `X-Request-Id`，初始化本轮气泡
2. `citation` → 渲染引用角标（`[1]`）
3. `tool_status` → 渲染/更新状态条
4. `token` → 按 `seq` 顺序拼接正文（流式渲染）
5. `product_card` → 在推荐/商品正文之后到达，渲染于正文下方的商品卡片（含商品详情链接）
6. `handoff` → 仅在聊天气泡中展示提示文本（正文由 `token` 输出，如「已为你转接人工客服」）；**不渲染独立卡片/可点击入口**（v1.3）；两阶段降级中的转人工选项仅为普通 `token` 文本（v1.5）
7. `done` / `error` → 结束本轮，隐藏状态条，落 `messageId`

## 5. 本轮示例

```text
id: 1
event: tool_status
data: {"seq":1,"tool":"knowledge_search","status":"running","label":"正在检索知识库"}

id: 2
event: citation
data: {"seq":2,"citations":[{"index":1,"docId":"2","docNo":"KB-0002","title":"退换货政策","snippet":"签收后 7 天内可申请无理由退货……","score":0.86,"sourceUrl":"http://localhost:5173/sources/KB-0002","version":1,"effectiveAt":"2026-12-01T10:00:00+08:00"}]}

id: 3
event: token
data: {"seq":3,"delta":"签收后 7 天内可申请无理由退货[1]，需保留吊牌与包装。"}

id: 4
event: done
data: {"seq":4,"conversationId":"1001","messageId":"90012","finishReason":"completed","usage":{"promptTokens":820,"completionTokens":32,"totalTokens":852},"latencyMs":2140}
```
