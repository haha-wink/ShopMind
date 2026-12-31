# Python → Java 内部工具 API

> 版本：v1（P0 冻结）
> Base URL：`http://localhost:8088/internal/v1`（无对外网关暴露，仅容器网络/本机可达）
> 调用方：Python AI 服务。均使用 [java-python-protocol.md](java-python-protocol.md) §1 的内部鉴权头（`X-Internal-Token` / `X-Timestamp` / `X-Signature` / `X-Request-Id`）。**不使用用户 JWT**。

## 1. 通用

- 响应统一信封：成功 `{"code":"OK","message":"success","data":{...},"requestId":"..."}`；失败见 [common-conventions.md](common-conventions.md) §2/§3
- `GET` 请求签名时 `rawBody` 取空字符串 `""`
- 所有 ID 以 string 传输；金额为两位小数字符串；时间为 ISO-8601（`+08:00`）
- 归属校验：`orders` / `logistics` 类接口必须带 `userId`，订单不属于该用户返回 `404 NOT_FOUND`（不暴露存在性）
- 超时：单次调用 ≤ 3s；Python 捕获超时/5xx 后按降级策略处理
- 操作幂等：所有接口均为只读查询或 `202` 异步上报，可安全重试（上报按 `requestId + callType + 序号` 去重）
- 链接约定（P3 增量）：接口本身不返回前端域名；Python Agent 层按环境变量 `WEB_BASE_URL` 拼接商品链接 `productUrl = {WEB_BASE_URL}/products/{productId}` 与订单链接 `orderUrl = {WEB_BASE_URL}/orders/{orderNo}`，并写入 `product_card` 与 Composer 工具结果

## 2. 商品工具

### 2.1 商品搜索

`GET /internal/v1/tools/products/search?keyword={keyword?}&category={category?}&limit=5`

| 参数 | 说明 |
|---|---|
| `keyword` | 可选，关键词（商品名/分类/品牌/描述），最长 50 字；空或省略时按其他条件列出在售商品（用于推荐兜底与类目探查） |
| `category` | 可选（P5 推荐修复增量），品类过滤（如 数码配件/箱包），最长 64 字 |
| `limit` | 1–10，默认 5 |

> P5 推荐修复增量：`keyword` 由必填改为可选，新增可选 `category`；`keyword` 与 `category` 同时提供时取交集。推荐/导购场景可用空 `keyword` 拉取在售商品，用于无匹配时如实告知在售类目，不得用向量知识库或模型编造商品。

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "items": [
      {
        "productId": "1001",
        "productNo": "P1001",
        "name": "无线蓝牙降噪耳机 X1",
        "category": "数码配件",
        "brand": "ShopMind",
        "minPrice": "299.00",
        "maxPrice": "349.00",
        "mainImageUrl": "https://cdn.example.com/p/x1.png",
        "inStock": true,
        "skus": [
          {"skuId": "2001", "skuNo": "S1001-BK", "name": "曜石黑", "price": "299.00", "availableStock": 120, "stockStatus": "IN_STOCK"}
        ]
      }
    ]
  }
}
```

### 2.1.1 商品类目列表（P5 修复增量）

`GET /internal/v1/tools/products/categories`

返回 MySQL 中所有在售商品去重后的品类列表（供推荐无匹配时完整告知在售类目，避免被商品条数截断）：

```json
{"items":["家居生活","数码配件","服饰鞋帽","箱包","美妆个护","运动户外"]}
```

### 2.2 商品详情

`GET /internal/v1/tools/products/{productId}`

返回单个商品完整信息（字段同上，`skus` 强制包含，`description` 额外返回，`stockStatus`: `IN_STOCK` / `LOW_STOCK`（≤10）/ `OUT_OF_STOCK`（0））。不存在返回 `404 NOT_FOUND`。

## 3. 订单与物流工具

### 3.1 查询用户订单

`GET /internal/v1/tools/orders?userId={userId}&orderNo={orderNo?}&trackingNo={trackingNo?}&limit=5`

| 参数 | 说明 |
|---|---|
| `userId` | 必填 |
| `orderNo` | 可选，精确匹配；提供时必须属于该用户，否则 `404` |
| `trackingNo` | 可选（P3 增量），快递单号精确匹配；提供时必须属于该用户，否则 `404`；与 `orderNo` 同时提供时取交集 |
| `limit` | 默认 5，最大 10，按 `created_at` 倒序 |

> 说明：`orderNo` / `trackingNo` 只要提供其一（或同时提供）且未查到归属该用户的订单，统一返回 `404 NOT_FOUND`（话术统一「未查到该订单」，不暴露订单是否存在）。两者都不传时返回该用户最近订单列表（空列表返回 `200`）。

```json
{
  "data": {
    "items": [
      {
        "orderId": "5001",
        "orderNo": "SM202612300001",
        "status": "SHIPPED",
        "totalAmount": "598.00",
        "payAmount": "578.00",
        "carrier": "顺丰速运",
        "trackingNo": "SF1234567890",
        "createdAt": "2026-12-29T10:21:00+08:00",
        "paidAt": "2026-12-29T10:22:11+08:00",
        "shippedAt": "2026-12-29T15:00:00+08:00",
        "items": [
          {"productName": "无线蓝牙降噪耳机 X1", "skuName": "曜石黑", "quantity": 1, "unitPrice": "299.00"}
        ]
      }
    ],
    "total": 3
  },
  "code": "OK",
  "message": "success",
  "requestId": "…"
}
```

> `total`（P3 修复增量）：当前筛选条件下（`userId` + 可选 `orderNo` / `trackingNo`）的订单总数，不受 `limit` 限制；Agent 回答「总共有几个订单 / 有哪些订单」时必须以 `total` 为准。

`status` 枚举：`PENDING_PAYMENT` / `PAID` / `SHIPPED` / `DELIVERED` / `CANCELLED` / `CLOSED`。

### 3.2 订单详情

`GET /internal/v1/tools/orders/{orderNo}?userId={userId}`

返回 `order`（字段同 3.1 单条） + `logisticsSummary`：`{"carrier","trackingNo","latestTrace":{"traceTime","status","description","location"},"latestStatus"}`。

### 3.3 物流轨迹

`GET /internal/v1/tools/orders/{orderNo}/logistics?userId={userId}`

```json
{
  "data": {
    "orderNo": "SM202612300001",
    "orderStatus": "SHIPPED",
    "carrier": "顺丰速运",
    "trackingNo": "SF1234567890",
    "traces": [
      {"traceTime": "2026-12-29T18:40:00+08:00", "status": "IN_TRANSIT", "description": "快件已到达【上海转运中心】", "location": "上海"}
    ]
  }
}
```

`traces` 按 `traceTime` 倒序（最新在前），最多 20 条。

## 4. 活动工具（P4 增量）

> 统一按**服务器当前时间（Asia/Shanghai）**过滤生效活动，不信任客户端时间；只返回 `status=ACTIVE` 且 `start_at <= now <= end_at` 的活动。缓存 TTL ≤ 60s（默认 30s），同步/过期时立即失效。

### 4.1 查询当前有效活动

`GET /internal/v1/tools/activities/active?productId={productId?}&includeEnded={true|false}`

| 参数 | 说明 |
|---|---|
| `productId` | 可选；指定后仅返回适用范围命中的活动（`scope=ALL`，或 `scope=PRODUCT` 且该商品在 `activity_product` 中） |
| `includeEnded` | 可选，默认 `false`；为 `true` 时额外返回 `recentEnded`（最近结束/下架的活动，用于回答「XX 活动已结束」）。`items` 始终只包含当前有效活动 |

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "serverTime": "2026-12-30T20:00:00+08:00",
    "items": [
      {
        "activityId": "1",
        "activityNo": "ACT-0001",
        "title": "冬季满减活动",
        "type": "FULL_REDUCTION",
        "scope": "ALL",
        "status": "ACTIVE",
        "startAt": "2026-12-01T00:00:00+08:00",
        "endAt": "2026-12-31T23:59:59+08:00",
        "version": 1,
        "source": "MARKDOWN",
        "sourceUrl": "content/activities/ACT-0001.md",
        "description": "冬季满减活动：全场购物单笔订单满 199 元立减 30 元。…",
        "productIds": [],
        "rule": {
          "ruleType": "FULL_REDUCTION",
          "thresholdAmount": "199.00",
          "discountAmount": "30.00",
          "discountRate": null,
          "discountPrice": null,
          "maxDiscount": null,
          "shippingFee": null,
          "category": null
        }
      }
    ],
    "recentEnded": []
  }
}
```

`type` 枚举：`FULL_REDUCTION`（满减）/ `FREE_SHIPPING`（满额包邮）/ `LIMITED_DISCOUNT`（限时折扣）。
`scope` 枚举：`ALL` / `PRODUCT`（分类范围字段 `rule.category` 预留，暂不参与计算）。
`status` 枚举：`ACTIVE` / `ENDED` / `DISABLED`。

### 4.2 预估优惠与门槛差额

`GET /internal/v1/tools/activities/quote?amount={amount}&productId={productId?}`

| 参数 | 说明 |
|---|---|
| `amount` | 必填，订单/商品金额，≥0，两位小数 |
| `productId` | 可选；未传时 `scope=PRODUCT` 的活动不参与计算；传入但不在活动范围内也不参与计算 |

计算口径（不叠加，单活动最优）：
- 满减：`amount >= thresholdAmount` 可享，优惠 = `min(discountAmount, amount)`；否则优惠 0，`gapToThreshold = thresholdAmount - amount`
- 满额包邮：`amount >= thresholdAmount` 可享，优惠 = 基础运费 `shippingFee`；否则优惠 0，`gapToThreshold = thresholdAmount - amount`
- 限时折扣：`discountRate` 时优惠 = `min(amount * (1 - discountRate), maxDiscount, amount)`；`discountPrice` 时 `amount > discountPrice` 可享，优惠 = `amount - discountPrice`；折扣类 `gapToThreshold = 0.00`
- `best`：可享优惠金额最高的活动（无则为 `null`）；`nearest`：未达门槛且差额最小的活动（无则为 `null`）

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "serverTime": "2026-12-30T20:00:00+08:00",
    "amount": "150.00",
    "productId": null,
    "best": {
      "activityNo": "ACT-0002",
      "title": "全场满额包邮",
      "type": "FREE_SHIPPING",
      "scope": "ALL",
      "eligible": true,
      "estimatedDiscount": "8.00",
      "gapToThreshold": "0.00",
      "thresholdAmount": "99.00",
      "endAt": "2026-12-31T23:59:59+08:00",
      "summary": "满 99 元包邮（基础运费 8 元）"
    },
    "nearest": {
      "activityNo": "ACT-0001",
      "title": "冬季满减活动",
      "type": "FULL_REDUCTION",
      "scope": "ALL",
      "eligible": false,
      "estimatedDiscount": "0.00",
      "gapToThreshold": "49.00",
      "thresholdAmount": "199.00",
      "endAt": "2026-12-31T23:59:59+08:00",
      "summary": "满 199 元减 30 元"
    },
    "items": ["…按 eligible 优先、优惠金额降序、未达门槛差额升序排列…"]
  }
}
```

### 4.3 活动同步与过期（内部管理端点，P4）

#### 触发本地 Markdown 同步

`POST /internal/v1/activities/sync`（空请求体）

- 读取本地 Markdown 目录（环境变量 `ACTIVITY_CONTENT_DIR`，默认 `content/activities`），解析 front matter 与正文
- 字段校验 + 内容 SHA-256 / 版本号对比：未变化跳过；变化则版本 +1、更新活动/规则/指定商品以及 `kb_document`（`doc_no=activityNo`、`source_type=ACTIVITY`、`category=活动`、`source_url`、`effective_from/effective_until`）
- 单文件格式错误/非法字段/商品不存在/目录不可达：保留该活动上一版本有效数据，失败原因写入 `activity_sync_log`，其它文件继续同步
- 活动已过 `endAt` 或 `status=DISABLED`：`activity.status` 置 `ENDED`/`DISABLED`，对应 `kb_document` 置 `ARCHIVED`
- 目录中已删除的 Markdown 活动：置 `DISABLED` 并归档文档
- 响应：

```json
{
  "data": {
    "scanned": 4,
    "created": 0,
    "updated": 1,
    "unchanged": 3,
    "failed": 0,
    "archived": 0,
    "docsChanged": ["ACT-0002"],
    "errors": [],
    "syncedAt": "2026-12-30T20:00:00+08:00"
  }
}
```

> Python 脚本 `scripts/sync_activities.py` 在调用本接口后，会自动重建/清理 PG `kb_chunk`（见 §5）。

#### 立即执行过期检查

`POST /internal/v1/activities/expire`（空请求体）

将 `status=ACTIVE` 且 `end_at < 服务器当前时间` 的活动置为 `ENDED`，对应 `kb_document` 置为 `ARCHIVED`，返回 `{"expired": 1, "serverTime": "…"}`。Java 进程内另有 60s 定时任务自动执行同一逻辑。

## 5. 遥测上报

### 5.1 LLM 调用日志

`POST /internal/v1/telemetry/llm-calls`

```json
{
  "items": [
    {
      "requestId": "5d2e…",
      "conversationId": "1001",
      "userId": "1",
      "callType": "chat",
      "provider": "dashscope",
      "model": "qwen-flash",
      "promptTokens": 820,
      "completionTokens": 96,
      "totalTokens": 916,
      "latencyMs": 1830,
      "status": "SUCCESS",
      "errorCode": null,
      "createdAt": "2026-12-30T12:00:00+08:00"
    }
  ]
}
```

响应 `202 Accepted`：`{"data":{"accepted":1}}`。`callType`：`chat` / `embedding` / `rerank`；`status`：`SUCCESS` / `FAILED`。

### 5.2 工具调用日志

`POST /internal/v1/telemetry/tool-calls`

```json
{
  "items": [
    {
      "requestId": "5d2e…",
      "conversationId": "1001",
      "userId": "1",
      "toolName": "order_query",
      "argsJson": {"orderNo": null},
      "resultSummary": "返回 2 条订单",
      "status": "SUCCESS",
      "errorCode": null,
      "latencyMs": 48,
      "createdAt": "2026-12-30T12:00:01+08:00"
    }
  ]
}
```

单批最多 50 条；上报失败由 Python 仅打日志，不重试、不影响用户响应。

## 6. 知识库文档（P1 增量，P4 元数据扩展）

### 6.1 拉取已发布文档

`GET /internal/v1/kb/documents?status=PUBLISHED&updatedSince={iso8601?}`

| 参数 | 说明 |
|---|---|
| `status` | 默认 `PUBLISHED`；可传 `DRAFT` / `ARCHIVED` / `ALL` |
| `updatedSince` | 可选，ISO-8601；仅返回 `updated_at >= updatedSince` 的文档，用于增量重算 |

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "items": [
      {
        "docId": "1",
        "docNo": "KB-0001",
        "title": "退换货政策",
        "sourceType": "POLICY",
        "category": "退换货",
        "content": "一、七天无理由退货\n自签收之日起 7 天内……",
        "contentHash": "",
        "sourceUrl": "",
        "effectiveFrom": null,
        "effectiveUntil": null,
        "visibility": "PUBLIC",
        "version": 1,
        "status": "PUBLISHED",
        "updatedAt": "2026-12-01T10:00:00+08:00"
      }
    ]
  }
}
```

按 `updatedAt` 升序，`content` 为原文（Python 侧负责切块与向量化）。
P4 增量字段：`sourceUrl`（来源链接/文件路径）、`effectiveFrom` / `effectiveUntil`（生效时间窗）、`visibility`（默认 `PUBLIC`），入库时写入 PG `kb_chunk.metadata`，检索时按服务器时间过滤过期切片。入库脚本使用 `status=ALL` 拉取，非 `PUBLISHED` 文档会清理其 PG 切片。

P6 增量：入库脚本同时把 `status`（`PUBLISHED`）、`updatedAt` 与 `effectiveAt`（优先 `effectiveFrom`，否则 `updatedAt`）写入 `kb_chunk.metadata`；检索前统一过滤 `status=PUBLISHED`、`visibility=PUBLIC`（V1 仅公共知识；字段预留后续权限范围）及生效时间窗。`citation` 事件从切片 metadata 透传 `sourceUrl` / `version` / `effectiveAt`。

### 6.2 回写切片索引结果

`POST /internal/v1/kb/documents/{docNo}/chunks-indexed`

```json
{"chunkCount": 5, "contentHash": "5f2a…"}
```

响应：`data: {"docNo":"KB-0001","chunkCount":5,"contentHash":"5f2a…"}`；文档不存在 `404 NOT_FOUND`。Java 更新 `kb_document.chunk_count` / `content_hash`。

## 7. 端点速查

| 方法 | 路径 | 用途 | 调用节点 |
|---|---|---|---|
| GET | `/internal/v1/tools/products/search` | 商品搜索 | Knowledge / Recommend |
| GET | `/internal/v1/tools/products/{productId}` | 商品详情 | Recommend |
| GET | `/internal/v1/tools/orders` | 用户订单列表 / 按订单号或快递单号查（P3 增量 `trackingNo`） | 订单子 Agent |
| GET | `/internal/v1/tools/orders/{orderNo}` | 订单详情 | Order |
| GET | `/internal/v1/tools/orders/{orderNo}/logistics` | 物流轨迹 | Order |
| GET | `/internal/v1/tools/activities/active` | 当前有效活动（P4） | 活动子 Agent |
| GET | `/internal/v1/tools/activities/quote` | 预估优惠与门槛差额（P4） | 活动子 Agent |
| POST | `/internal/v1/activities/sync` | 本地 Markdown 活动同步（P4） | 同步脚本 |
| POST | `/internal/v1/activities/expire` | 立即执行过期检查（P4） | 运维/验收 |
| POST | `/internal/v1/telemetry/llm-calls` | LLM 调用日志批量上报 | 流结束后异步 |
| POST | `/internal/v1/telemetry/tool-calls` | 工具调用日志批量上报 | 流结束后异步 |
| GET | `/internal/v1/kb/documents` | 已发布知识库文档（P1） | 知识入库脚本 |
| POST | `/internal/v1/kb/documents/{docNo}/chunks-indexed` | 回写切片数/哈希（P1） | 知识入库脚本 |
