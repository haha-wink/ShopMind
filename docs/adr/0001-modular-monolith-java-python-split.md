# ADR-0001：模块化单体 + Java/Python 双服务边界

- 状态：已接受（P0 冻结）
- 日期：2026-12-30

## 背景

ShopMind 需要同时承载电商业务（用户、商品、订单、物流、售后）与 AI Agent（RAG、LangGraph 编排、Prompt、模型调用）。团队规模小，V1 只做 Web 聊天 + 商品 RAG + 订单物流查询。

## 决策

1. **Java 17 + Spring Boot 3.x 作为业务服务**（`backend-java/`，端口 8088）：业务库 MySQL、Redis 的唯一访问者；负责用户鉴权、会话/消息落库、商品/订单/物流查询、SSE 对前端输出。
2. **Python 3.13 + FastAPI + LangGraph 作为 AI 服务**（`ai-service-python/`，端口 8002）：负责 InputGuard/Supervisor/RAG/Composer/OutputGuard、Prompt 与模型调用、LangGraph checkpoint（PostgreSQL + pgvector）。
3. **边界铁律**：
   - Python **不直连 MySQL**，所有业务数据通过 Java `/internal/v1/tools/**` 获取
   - Java **不写 Prompt、不做编排**，只做透传与落库
   - 内部接口仅 `/internal/**`，HMAC 签名 + 令牌，不对外暴露
4. 两个服务都是**模块化单体**（按域分包：user / product / order / chat / kb / integration），不拆微服务。

## 理由

- 语言匹配：电商业务生态（Spring、MyBatis、JWT）成熟；AI 生态（LangGraph、Pydantic、向量检索）以 Python 为主
- 数据边界清晰：Python 不碰业务库，避免双写与权限扩散；业务事实来源单一
- 运维成本低：V1 只需 2 个应用进程 + 3 个中间件
- 可演进：若后续 AI 服务需要独立扩缩容，已按服务边界拆分，迁移成本低

## 后果

- 正面：边界明确、可独立测试（Python 用契约 mock Java 工具）、Agent 换实现不影响业务
- 负面：一次对话多一跳 Java→Python 网络开销（内网可控）；需要维护两套构建/依赖
- 待办：P1 落地 Java 侧内部鉴权拦截器与 Python 侧签名校验共用工具，保证两边算法一致
