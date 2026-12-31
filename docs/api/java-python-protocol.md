# Java → Python 协议（业务服务 → AI 服务）

> 版本：v1（P0 冻结）
> 端点：`POST http://localhost:8002/internal/v1/agent/stream`（容器内 `http://ai-service:8002`）
> 职责边界：Java 管业务数据、会话落库、用户鉴权；Python 管 Prompt、LangGraph 编排、RAG、模型调用。
> Python **不直连 MySQL**，需要业务数据时调用 [内部工具 API](internal-tool-api.md)。

## 1. 请求

### 1.1 头部

| Header | 必填 | 说明 |
|---|---|---|
| `Content-Type` | 是 | `application/json` |
| `Accept` | 是 | `text/event-stream` |
| `X-Internal-Token` | 是 | 等于 `INTERNAL_API_TOKEN`，常量时间比较 |
| `X-Request-Id` | 是 | 本轮 requestId，透传到工具调用与日志 |
| `X-Timestamp` | 是 | Unix 毫秒，防重放：与服务器时间偏差 ≤ 5 分钟 |
| `X-Signature` | 是 | 见 §1.3 |

### 1.2 请求体

```json
{
  "requestId": "5d2e0a6e-8f1b-4a3d-9c47-1f3e2b9a7c10",
  "conversationId": "1001",
  "userId": "1",
  "message": "我昨天下的订单到哪了？",
  "history": [
    {"role": "user", "content": "你好"},
    {"role": "assistant", "content": "你好，请问有什么可以帮您？"}
  ],
  "options": {
    "replyMaxChars": 300,
    "maxSteps": 8,
    "degradeOnToolError": true
  }
}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `requestId` | string | 是 | 本轮唯一 ID |
| `conversationId` | string | 是 | LangGraph checkpoint 的 `thread_id` |
| `userId` | string | 是 | 已鉴权的用户 ID，Python 调用 Java 工具时回传 |
| `message` | string | 是 | 本轮用户消息（已由 Java 校验/脱敏） |
| `history` | array | 否 | Java 裁剪后的最近 **20 轮**历史（user+assistant 共 ≤40 条；单条 ≤2000 字；按总 token 预算从最早轮次裁剪；仅 `user`/`assistant`） |
| `options.replyMaxChars` | int | 否 | 默认 `REPLY_MAX_CHARS` |
| `options.maxSteps` | int | 否 | 默认 `AGENT_MAX_STEPS` |
| `options.degradeOnToolError` | bool | 否 | 工具失败是否降级继续（默认 true） |

约定：所有 ID 用 string；Python 不信任 `history` 之外的客户端内容。

### 1.2.1 三级记忆存储约定（P5 增量）

| 层级 | 载体 | 归属 | 说明 |
|---|---|---|---|
| 上下文记忆 | 本请求 `history` | Java | 最近 20 轮（≤40 条），`HISTORY_MAX_TURNS=20`、`HISTORY_MAX_CHARS=2000`、`HISTORY_TOKEN_BUDGET=6000`（字符近似估算，超预算丢弃最早轮次） |
| 短期记忆 | PG `conversation_memory` | Python | 主键 `(conversation_id, user_id)`；`summary` 滚动摘要、`slots` 已确认槽位、`task_state` 任务状态、`tool_summary` 最近工具结果摘要；默认 7 天 TTL（`MEMORY_SHORT_TTL_DAYS`） |
| 长期记忆 | PG `user_long_term_memory` | Python | 按 `user_id` 严格隔离；`memory_type`/`memory_key`（去重键）/`content`/`embedding`/`pinned`/`retention`/`valid_from`/`valid_until`/`status`；默认每用户 ≤50 条（`MEMORY_LONG_MAX_ITEMS`）、TTL 180 天（`MEMORY_LONG_TTL_DAYS`） |

- 记忆读写由 Python 直连 PG 完成（业务库 MySQL 仍只由 Java 访问），`userId` 只使用 Java 注入值。
- 显式「记住 / 忘掉 / 清除记忆」由 Python 在记忆节点优先识别处理，不新增 HTTP 接口。
- 敏感字段（手机号/身份证/银行卡/地址等）最小化后使用 AES-GCM 加密存储（`MEMORY_ENCRYPTION_KEY` 环境变量），删除时软删并清空向量与密文。

### 1.3 签名算法

```text
signature = hex( HMAC_SHA256( INTERNAL_HMAC_SECRET,
               timestamp + "\n" + requestId + "\n" + rawBody ) )
```

- `timestamp` 为 `X-Timestamp` 原字符串
- `rawBody` 为请求体原始 UTF-8 字节，**签名后再做任何解析**
- 校验失败返回 JSON `401 AUTH_UNAUTHORIZED`，不进入流

## 2. 响应

成功：`200 text/event-stream`，事件集合与前端契约**同构**（`token` / `citation` / `product_card` / `tool_status` / `done` / `error`），字段定义见 [chat-sse.md](chat-sse.md) §3，差异仅两点：

1. Python 的 `done` 不含 `conversationId` / `messageId`（由 Java 落库后补齐）；其余 `seq` / `finishReason` / `usage` / `latencyMs` 一致
2. Python 的 `error` 不含 `requestId`（Java 用当前 requestId 补齐）

建流前失败（签名错、参数错、AI 内部不可用）：返回普通 JSON 错误信封（HTTP 4xx/5xx），结构见 [common-conventions.md](common-conventions.md) §2。建流后失败：发 `error` 事件后关闭。

## 3. 流式与超时

| 项 | 值 | 说明 |
|---|---|---|
| 建连超时 | 2s | 超时 Java 返回 `AI_SERVICE_UNAVAILABLE`（503） |
| 首事件超时 | 15s | 超时按 `AI_SERVICE_TIMEOUT` 处理 |
| 空闲超时 | 60s | 超过则 Java 中止上游并向前端发 `error` |
| 整轮超时 | 120s | `SSE_TIMEOUT_SECONDS` |
| 重试 | 最多 1 次 | **仅在尚未向前端发送任何字节**且为建连失败时重试；已开始输出后不重试 |

Java 收到 Python 事件后做三件事：补全 ID 与 `requestId` → 按 `seq` 重新编号（保持原顺序）→ 转发前端。业务校验（商品/订单归属、库存）以 Java 侧工具返回为准。

## 4. 流结束后的副作用

`done` 之后 Java 负责：落 assistant `message`（含 `citations_json` / `product_cards_json` / `finish_reason` / token 用量 / 延迟）→ 更新 `conversation.last_message_at` → 写 `outbox_event`（如需要）。

Python 负责：调用 [内部工具 API](internal-tool-api.md) 的记录由 Python 批量上报 `llm_call_log` / `tool_call_log`（`POST /internal/v1/telemetry/*`），Java 只做接收落库，不阻塞主链路。

## 5. 健康检查

`GET http://localhost:8002/healthz` → `200 {"status":"UP","degraded":false}`（不鉴权，探活专用）。
`GET http://localhost:8002/readyz` → 校验 PG 连接、模型配置加载状态，失败返回 503。

## 6. Python 侧错误码映射

| 场景 | 前端/上游 code | HTTP（建流前） |
|---|---|---|
| 内部签名/Token 错 | `AUTH_UNAUTHORIZED` | 401 |
| 请求体校验失败 | `VALIDATION_FAILED` | 400 |
| 模型配额/限流 | `LLM_QUOTA_EXCEEDED` | 429 / 流内 `error` |
| 模型超时/5xx | `LLM_UPSTREAM_ERROR` | 502 / 流内 `error` |
| 工具调用失败且不可降级 | `TOOL_EXECUTION_FAILED` | 502 / 流内 `error` |
| Python 内部异常 | `INTERNAL_ERROR` | 500 / 流内 `error` |
