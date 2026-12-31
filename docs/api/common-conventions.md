# 通用约定：错误码 / requestId / 幂等 / 信封

> 适用范围：前端 ↔ Java 全部 HTTP API；Java ↔ Python；Python ↔ Java 内部工具 API。

## 1. 通用格式约定

| 项 | 约定 |
|---|---|
| 字段命名 | JSON `camelCase`；数据库 `snake_case` |
| ID | 一律 string（避免 JS 精度丢失） |
| 金额 | 两位小数字符串，如 `"299.00"` |
| 时间 | ISO-8601 带时区，如 `2026-12-30T12:00:00.000+08:00` |
| 编码 | UTF-8 |
| 枚举 | 大写下划线，如 `IN_TRANSIT`、`OUT_OF_STOCK` |
| 空值 | 缺省字段允许省略；显式空用 `null`，列表空用 `[]` |

## 2. 响应信封

### 2.1 成功（普通 JSON）

```json
{
  "code": "OK",
  "message": "success",
  "data": {},
  "requestId": "c4b2f0e1-…"
}
```

### 2.2 失败

```json
{
  "code": "VALIDATION_FAILED",
  "message": "message 不能为空",
  "requestId": "c4b2f0e1-…",
  "retryable": false,
  "details": [
    {"field": "message", "reason": "must not be blank"}
  ]
}
```

- HTTP 状态码与 `code` 一一对应（见 §3）
- `message` 为面向用户的中文可读文案；`details` 仅排障/表单用，可为空
- 生产环境不得返回堆栈、SQL、内部地址

## 3. 错误码表

| code | HTTP | retryable | 场景 |
|---|---|---|---|
| `OK` | 200 | — | 成功 |
| `VALIDATION_FAILED` | 400 | false | 参数/请求体校验失败 |
| `AUTH_UNAUTHORIZED` | 401 | false | 未登录、Token 无效、内部签名错误 |
| `AUTH_TOKEN_EXPIRED` | 401 | false | JWT 过期 |
| `AUTH_FORBIDDEN` | 403 | false | 无权限访问资源 |
| `NOT_FOUND` | 404 | false | 资源不存在（含越权隐藏） |
| `METHOD_NOT_ALLOWED` | 405 | false | 方法不允许 |
| `CONFLICT` | 409 | false | 状态冲突（重复提交、会话已关闭） |
| `IDEMPOTENCY_IN_PROGRESS` | 409 | true | 相同幂等键请求仍在处理中 |
| `IDEMPOTENCY_CONFLICT` | 409 | false | 相同幂等键但请求体不同 |
| `PAYLOAD_TOO_LARGE` | 413 | false | 请求体/消息超长 |
| `RATE_LIMITED` | 429 | true | 触发限流（`RATE_LIMIT_PER_USER_PER_MINUTE` / 并发流 `MAX_CONCURRENT_STREAMS_PER_USER`） |
| `LLM_QUOTA_EXCEEDED` | 429 | false | 模型配额耗尽（如百炼免费额度用尽） |
| `INTERNAL_ERROR` | 500 | true | 未预期服务端异常 |
| `LLM_UPSTREAM_ERROR` | 502 | true | 模型上游超时/5xx/返回格式异常 |
| `TOOL_EXECUTION_FAILED` | 502 | true | 内部工具调用失败且不可降级 |
| `AI_SERVICE_UNAVAILABLE` | 503 | true | Python AI 服务不可用/建连失败 |
| `AI_SERVICE_TIMEOUT` | 504 | true | Python AI 服务首事件/整轮超时 |

SSE 建流后的 `error` 事件使用同一套 `code`（见 [chat-sse.md](chat-sse.md) §3.6），但 HTTP 状态仍为 200。

## 4. requestId

- 来源：前端可传 `X-Request-Id`（建议 UUID v4）；缺失由 Java 生成
- 响应头回填 `X-Request-Id`；JSON 响应体与 SSE 的 `error` / `done` 也携带
- 全链路透传：Java → Python（`X-Request-Id`）→ 内部工具 API（`X-Request-Id`）→ `llm_call_log.request_id` / `tool_call_log.request_id` / `outbox_event` / 日志 MDC
- 日志格式统一带 `requestId`，便于一条命令串联一轮对话

## 5. 幂等

### 5.1 适用范围

所有非只读接口，尤其是：

- `POST /api/chat/stream`（聊天发送）
- 后续的订单操作、售后工单提交

### 5.2 协议

1. 客户端在请求头带 `Idempotency-Key: <uuid>`（聊天场景可复用 `clientMessageId`；未带时服务端取 `clientMessageId`，仍缺失则拒绝 `VALIDATION_FAILED`）
2. 服务端以 Redis 键 `idem:{userId}:{Idempotency-Key}` 加锁，TTL 24h，值为请求体指纹（SHA-256）+ 状态
3. 三种命中结果：
   - **处理中**：返回 `409 IDEMPOTENCY_IN_PROGRESS`（`retryable=true`），客户端指数退避重试
   - **已完成且指纹一致**：重放首次结果（SSE 场景直接补发已落库的完整结果：`token` 合并 + `citation` + `product_card` + `done`，不再调用模型）
   - **指纹不同**：返回 `409 IDEMPOTENCY_CONFLICT`
4. 失败（5xx/超时）清理锁，允许同 Key 重试

### 5.3 数据库兜底

`message` 表 `(conversation_id, client_message_id)` 唯一索引兜底：即使 Redis 丢失，重复的用户消息不会重复落库。

## 6. 认证与安全头

| 通道 | 认证方式 |
|---|---|
| 前端 → Java | `Authorization: Bearer <JWT>`（`JWT_SECRET` 签发，有效期 `JWT_EXPIRE_MINUTES`） |
| Java → Python | `X-Internal-Token` + `X-Timestamp` + `X-Signature`（HMAC-SHA256） |
| Python → Java 内部 API | 同上 |

内部接口路径统一 `/internal/**`，网关/外网不可暴露。

## 7. 限流

- 每用户每分钟请求数：`RATE_LIMIT_PER_USER_PER_MINUTE=20`（Redis 滑动窗口），超限 `429 RATE_LIMITED`
- 每用户并发 SSE 流：`MAX_CONCURRENT_STREAMS_PER_USER=1`，超限 `429 RATE_LIMITED`，`details.reason="CONCURRENT_STREAM_LIMIT"`
- 限流响应带 `Retry-After`（秒）
