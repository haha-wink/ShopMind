# 前端业务 API（Web → Java）

> 版本：v1（P1 增量补充）
> Base URL：`http://localhost:8088`（`VITE_API_BASE_URL`）
> 除 `POST /api/auth/login` 外均需 `Authorization: Bearer <JWT>`；响应统一信封见 [common-conventions.md](common-conventions.md) §2，错误码见 §3。

## 1. 登录

`POST /api/auth/login`

请求：

```json
{"username": "demo", "password": "ShopMind@123"}
```

成功：

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "token": "eyJhbGciOiJIUzI1NiJ9…",
    "tokenType": "Bearer",
    "expiresInSeconds": 7200,
    "user": {"id": "1", "username": "demo", "nickname": "演示用户"}
  }
}
```

失败：

| 场景 | HTTP | code |
|---|---|---|
| 用户名或密码为空 / 超长 | 400 | `VALIDATION_FAILED` |
| 用户不存在、密码错误、账号禁用 | 401 | `AUTH_UNAUTHORIZED`（统一文案「用户名或密码错误」，不区分） |

说明：密码校验使用 bcrypt（DB 中 `{bcrypt}` 前缀）；JWT 使用 HS256，`sub=userId`，有效期 `JWT_EXPIRE_MINUTES`。

## 2. 会话列表

`GET /api/conversations?limit=20&beforeId=1234`

| 参数 | 说明 |
|---|---|
| `limit` | 1–50，默认 20，按 `updated_at` 倒序，仅返回当前用户的会话 |
| `beforeId` | 可选，游标分页：只返回 `id < beforeId` 的更早会话（供前端上滑加载历史对话） |
| 保留期 | 仅返回最近 `CONVERSATION_RETENTION_DAYS`（默认 30）天内有更新的会话；超过保留期的会话由定时任务清理 |

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "items": [
      {"conversationId": "1001", "title": "我昨天下的订单到哪了？", "lastMessageAt": "2026-12-30T08:58:02+08:00", "createdAt": "2026-12-30T08:58:00+08:00"}
    ]
  }
}
```

## 3. 会话消息

`GET /api/conversations/{conversationId}/messages?limit=100`

- 仅允许查询本人会话；不存在、不属于当前用户或已超过保留期（默认 30 天）统一 `404 NOT_FOUND`
- 按 `id` 升序返回最近 `limit` 条（1–200，默认 100）

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "conversationId": "1001",
    "items": [
      {
        "messageId": "90001",
        "role": "user",
        "content": "我昨天下的订单到哪了？",
        "finishReason": null,
        "citations": null,
        "productCards": null,
        "promptTokens": 0,
        "completionTokens": 0,
        "latencyMs": 0,
        "createdAt": "2026-12-30T08:58:00+08:00"
      },
      {
        "messageId": "90002",
        "role": "assistant",
        "content": "您的订单 SM202612290002 已由中通快递揽收…",
        "finishReason": "completed",
        "citations": null,
        "productCards": null,
        "promptTokens": 700,
        "completionTokens": 46,
        "latencyMs": 1620,
        "createdAt": "2026-12-30T08:58:02+08:00"
      }
    ]
  }
}
```

`citations` / `productCards` 为落库快照反序列化（字段同 [chat-sse.md](chat-sse.md) §3.2 / §3.3），无则为 `null`。

## 4. 聊天发送

见 [chat-sse.md](chat-sse.md)：`POST /api/chat/stream`。

P1 阶段 Python 仅返回 `token` / `done` / `error`，但前端必须同时兼容 `citation` / `product_card` / `tool_status` 的解析与渲染占位。

## 5. 商品总览与详情

### 5.1 商品总览（P5 修复增量）

`GET /api/products`

- 需登录；返回 MySQL `product/sku/inventory` 中所有在售商品，按品类模块聚合，供 `/products` 总览页展示。
- 品类完全由 MySQL 数据驱动（当前 seed：数码配件、箱包、服饰鞋帽、运动户外、家居生活、美妆个护；新增品类通过 MySQL 迁移/运营数据生效，不在前端或 Prompt 硬编码商品清单）。

```json
{
  "code": "OK",
  "message": "success",
  "requestId": "…",
  "data": {
    "total": 13,
    "modules": [
      {
        "category": "数码配件",
        "products": [
          {
            "productId": "1001",
            "productNo": "P1001",
            "name": "无线蓝牙降噪耳机 X1",
            "category": "数码配件",
            "brand": "ShopMind",
            "description": "…",
            "minPrice": "299.00",
            "maxPrice": "349.00",
            "mainImageUrl": "/images/products/x1.png",
            "inStock": true,
            "skus": [
              {"skuId": "2001", "skuNo": "S1001-BK", "name": "曜石黑", "price": "299.00", "availableStock": 60, "stockStatus": "IN_STOCK"}
            ]
          }
        ]
      }
    ]
  }
}
```

### 5.2 商品详情

`GET /api/products/{productId}` — 返回单个在售商品（字段同 `modules[].products[]`）；非法 ID `VALIDATION_FAILED`，不存在/下架 `NOT_FOUND`。

### 5.3 引用来源页（P6 增量）

`GET /api/sources/{docNo}`

- 需登录；返回 `kb_document` 中 `status=PUBLISHED` 且 `visibility=PUBLIC` 的文档只读详情，供聊天引用面板的来源链接 `/sources/{docNo}` 展示；归档/非公开/不存在统一 `404 NOT_FOUND`。
- 响应 `data`：`docNo` / `title` / `sourceType` / `category` / `content` / `sourceUrl` / `version` / `effectiveFrom` / `effectiveUntil` / `updatedAt`。

## 6. 健康检查

`GET /healthz`（不鉴权）→ `200 {"status":"UP"}`，探活专用。
