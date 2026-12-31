# ShopMind 文档索引

P0 阶段先冻结契约，再落骨架与业务实现。

## 计划

| 文档 | 内容 |
|---|---|
| [plan.md](plan.md) | V1 计划书：范围、P1–P9 阶段计划、验收用例、风险、待确认事项 |
| [deployment.md](deployment.md) | 2C2G 单机 Docker Compose 部署手册（镜像构建/导入、首次启动、迁移与入库、冒烟、可观测核对、运维与回滚） |
| [v1-acceptance-report.md](v1-acceptance-report.md) | V1 验收报告：DoD 对照、20 条验收用例、P8 浏览器验收、P9 生产编排实测与冒烟结果 |

## 接口契约（docs/api）

| 文档 | 内容 |
|---|---|
| [common-conventions.md](api/common-conventions.md) | 响应信封、错误码表、requestId、幂等、认证头、限流 |
| [chat-sse.md](api/chat-sse.md) | 前端聊天 SSE：`POST /api/chat/stream` 与 `token` / `citation` / `product_card` / `tool_status` / `done` / `error` |
| [java-python-protocol.md](api/java-python-protocol.md) | Java → Python 内部流式协议与 HMAC 签名 |
| [internal-tool-api.md](api/internal-tool-api.md) | Python → Java 内部工具 API（商品 / 订单 / 物流 / 遥测 / 知识库文档） |
| [frontend-api.md](api/frontend-api.md) | 前端业务 API：登录、会话列表、会话消息、健康检查 |

## 架构设计（docs/architecture）

| 文档 | 内容 |
|---|---|
| [langgraph-state.md](architecture/langgraph-state.md) | LangGraph State 字段、Reducer、图拓扑、路由与降级 |
| [architecture.svg](assets/architecture.svg) | 系统架构图（浏览器 / Java / Python AI / 模型 / 存储分层与数据边界） |

## 成果预演截图（docs/assets/screenshots）

| 截图 | 内容 |
|---|---|
| [01-chat-guide.jpg](assets/screenshots/01-chat-guide.jpg) | 导购推荐：流式回答 + 商品卡片（价格 / 库存 / SKU） |
| [02-chat-after-sale.jpg](assets/screenshots/02-chat-after-sale.jpg) | 售后政策：首次细致分点回答（条件 / 时效 / 流程 / 追问） |
| [03-product-detail.jpg](assets/screenshots/03-product-detail.jpg) | 商品详情落点页：品牌 / 价格区间 / 有货状态 / 规格库存 |
| [04-order-detail.jpg](assets/screenshots/04-order-detail.jpg) | 订单详情落点页：订单明细 + 物流轨迹 |

## 架构决策记录（docs/adr）

| ADR | 决策 |
|---|---|
| [0001](adr/0001-modular-monolith-java-python-split.md) | 模块化单体 + Java/Python 双服务边界 |
| [0002](adr/0002-model-provider-dashscope.md) | 统一模型供应商 DashScope，模型可配置切换 |
| [0003](adr/0003-sse-event-contract-and-checkpoint.md) | 统一 SSE 事件契约；LangGraph checkpoint 落 PostgreSQL |

## 数据库

| 位置 | 内容 |
|---|---|
| `deploy/mysql/init/01_schema.sql` | 业务库 16 张表 DDL（MySQL 8.4） |
| `deploy/mysql/init/02_seed.sql` | 演示用户 / 商品 / 订单 / 物流 / 知识库 / Prompt / 模型配置 seed |
| `deploy/postgres/init/01_init.sql` | `vector` 扩展、`kb_chunk` 向量表、`langgraph` schema 说明 |
