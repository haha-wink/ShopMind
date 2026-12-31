# ADR-0003：统一 SSE 事件契约；LangGraph checkpoint 落 PostgreSQL

- 状态：已接受（P0 冻结）
- 日期：2026-12-30

## 背景

聊天是流式输出，需要同时表达正文增量、引用、商品卡片、工具进度、正常结束与异常。Java 与 Python 之间也要流式传递。

## 决策

### 1. SSE 事件契约

- 传输：`POST /api/chat/stream`，`text/event-stream`（前端用 `fetch` + `ReadableStream`，不使用 GET `EventSource`）
- 六种事件：`token` / `citation` / `product_card` / `tool_status` / `done` / `error`
- 每帧带 `id`（单调递增 `seq`）与单行 JSON `data`
- 一轮只有一个终止事件（`done` 或 `error`）；`error` 后不再有 `done`
- Java → Python 采用**同构事件集**，Java 负责补全 ID 与转发；前端不感知两层结构
- Blocking 错误的「建流前用 JSON 错误信封、建流后用 `error` 事件」边界明确

详细字段见 `docs/api/chat-sse.md`、`docs/api/java-python-protocol.md`。

### 2. LangGraph checkpoint 落 PostgreSQL

- 使用 `pgvector/pgvector:pg16` 同一实例的 `shopmind_vector` 库，与向量检索共库
- `AsyncPostgresSaver`，`thread_id = conversation_id`
- 多轮上下文仍由 Java 裁剪 `history` 传入，checkpoint 只做单轮恢复/回放/调试，避免对 checkpoint 数据结构的强依赖

## 理由

- 事件集最小且覆盖 V1 全部展示需求（正文、引用角标、商品卡片、状态条、结束/失败）
- 统一事件模型减少一层「协议翻译」，Java 几乎透传，排障简单
- PG 已有 pgvector，复用作 checkpoint 不引入新中间件（不引入 SQLite 文件/额外 Redis 结构）

## 后果

- 正面：前后端、服务间契约一致；`seq` 支持重连后的去重；`error` 语义明确
- 负面：SSE over POST 需要前端手动解析流；Nginx 需 `X-Accel-Buffering: no`
- 风险：`AsyncPostgresSaver` 首次启动会建表，需要 PG 用户有 DDL 权限（`shopmind` 为库 owner，满足）
