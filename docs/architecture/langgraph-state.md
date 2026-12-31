# LangGraph State 设计（AI 服务）

> 版本：v1.10（v1.10 两阶段降级：澄清→转人工选项→人工保底；售后换述按主题判定重复、首次回答细致政策说明；v1.9 多 Agent 契约/工具权限/三层降级与 `handoff` 事件；v1.9 推荐检索显式商品词优先 + 场景多目标映射 + 卡片延后到正文后发送）
> 代码落位：`ai-service-python/app/graph/state.py`、`ai-service-python/app/agents/contracts.py`、`ai-service-python/app/agents/guard.py`
> 链路：`START → InputGuard → MemoryLoad（加载短期/判断召回长期/显式记住|忘掉|清除）→ Supervisor（意图识别 + 置信度/规则兜底/转人工预检）→（Knowledge 前先 RetrievalDecision）→ (Knowledge | Order | Product | Activity | Recommend | AfterSale) → Composer → OutputGuard → END`；`Supervisor → Clarify | Handoff → OutputGuard → END`；`AfterSale → Handoff`（无政策依据/需人工时）
> 回答结束后的记忆写入（短期摘要/槽位、长期重要信息抽取）由 `AgentService` 在 `done` 之后异步执行，不阻塞 SSE。

## 1. 图拓扑

```mermaid
flowchart TD
    START([START]) --> InputGuard
    InputGuard -->|allowed| Supervisor
    InputGuard -->|blocked / 越界| EndRefused([END · finishReason=refused])
    Supervisor -->|knowledge| RetrievalDecision
    RetrievalDecision -->|需要检索| Knowledge
    RetrievalDecision -->|不需要检索（直接生成）| Composer
    Supervisor -->|order| Order
    Supervisor -->|recommend| Recommend
    Supervisor -->|after_sale| AfterSale
    Supervisor -->|chitchat| Composer
    Supervisor -->|abort| EndRefused
    Supervisor -->|clarify（低置信度且规则无解）| Clarify
    Supervisor -->|handoff（用户要求/高风险/连续失败）| Handoff
    Clarify --> OutputGuard
    Handoff --> OutputGuard
    Knowledge --> Composer
    Order --> Composer
    Recommend --> Composer
    AfterSale -->|有政策依据| Composer
    AfterSale -->|无依据/需人工| Handoff
    Composer --> OutputGuard
    OutputGuard -->|passed| END([END · finishReason=completed])
    OutputGuard -->|rewritten / 无依据| END2([END · finishReason=refused])
    Knowledge -.->|检索为空/超时| Composer
    Order -.->|工具失败| Composer
```

- V1 只启用 `Knowledge`、`Order`；`Recommend`、`AfterSale` 节点保留路由与降级占位，P2 接入
- 单轮最多 `AGENT_MAX_STEPS=8` 次节点跳转，超限直接进 Composer 降级
- 节点内异常统一 `try/except` 捕获并写入 `degrade_reasons`，不中断流（除非模型调用本身不可用 → 发 `error`）

## 2. State 定义

`AgentState`（`TypedDict`，运行时由 Pydantic v2 模型校验/序列化）。所有字段必须可 JSON 序列化（checkpoint 需要）。

### 2.1 输入区（只读）

| 字段 | 类型 | 说明 |
|---|---|---|
| `request_id` | `str` | 全链路 requestId |
| `conversation_id` | `str` | 同时作为 checkpoint `thread_id` |
| `user_id` | `str` | 透传给工具调用 |
| `user_message` | `str` | 本轮原始输入（已由 Java 脱敏） |
| `history` | `list[Turn]` | 最近 N 条历史，`Turn = {role, content}` |
| `options` | `AgentOptions` | `reply_max_chars` / `max_steps` / `degrade_on_tool_error` |

### 2.2 过程区（节点写入）

| 字段 | 类型 | Reducer | 写入节点 |
|---|---|---|---|
| `input_guard` | `GuardResult` | replace | InputGuard |
| `short_memory` | `ShortMemory` | replace | MemoryLoad（读取 PG `conversation_memory`，7 天 TTL） |
| `memory_decision` | `MemoryDecision` | replace | MemoryLoad（是否召回长期记忆、查询词） |
| `long_memories` | `list[LongMemory]` | replace | MemoryLoad（按 `user_id` 过滤的 top-k 召回） |
| `memory_command` | `MemoryCommand \| None` | replace | MemoryLoad（`remember`/`forget`/`clear`/`recall` 显式记忆指令） |
| `intent` | `Intent` | replace | Supervisor（P7 增加 `source`：`llm`/`rule_fallback`/`clarify`/`handoff`，`confidence` < `HANDOFF_CONFIDENCE_THRESHOLD=0.6` 时走规则兜底） |
| `clarify` | `ClarifyState \| None` | replace | Clarify（低置信度澄清追问，`{need, question, count, reason}`；同一话题最多 1 次，记入短期记忆 `taskState.clarifyPending/clarifyCount`） |
| `handoff` | `HandoffPayload \| None` | replace | Supervisor/AfterSale（转人工载荷 `{reasonCode, reason, message, contact}`） |
| `after_sale_result` | `AfterSaleResult` | replace | AfterSale（`{status, issueType, orderNo?, order_facts, afterSaleUrl?, missingOrderNo}`） |
| `sub_agent` | `SubAgentTrace` | replace | 各子 Agent（`{name, status, steps, deniedTools}`，用于测试权限与终止条件） |
| `retrieval_decision` | `RetrievalDecision` | replace | RetrievalDecision（`{need: bool, query: str, reason: str}`；不需要检索时跳过 Knowledge，用上下文/短期记忆 + 系统提示直接生成，不产生 citation） |
| `retrieval` | `RetrievalResult` | replace | Knowledge |
| `tool_calls` | `list[ToolCallRecord]` | `append` | Order / Recommend / AfterSale |
| `product_cards` | `list[ProductCard]` | 去重合并（按 `skuId`，上限 5） | Recommend / Order |
| `degraded` | `bool` | `operator.or_` | 任意节点 |
| `degrade_reasons` | `list[str]` | `append` | 任意节点 |

### 2.3 输出区

| 字段 | 类型 | Reducer | 说明 |
|---|---|---|---|
| `draft_answer` | `str` | replace | 模型原始草稿 |
| `final_answer` | `str` | replace | OutputGuard 后、≤300 字的终稿 |
| `citations` | `list[Citation]` | 去重合并（按 `doc_id + chunk_id`） | 引用来源，`index` 从 1 递增分配 |
| `output_guard` | `GuardResult` | replace | 输出校验结果（裁剪 / 拒答判定） |
| `finish_reason` | `FinishReason` | replace | `completed` / `refused` / `degraded` / `handoff`（P7）/ `error` |
| `usage` | `Usage` | 累加 | `prompt_tokens` / `completion_tokens` / `total_tokens` |
| `error` | `AgentError \| None` | replace | 仅最外层兜底用 |

### 2.4 子模型

```text
GuardResult   { passed: bool, action: "allow"|"block"|"rewrite"|"answer", reason: str|None, text: str|None }
ShortMemory   { summary: str, slots: dict, taskState: dict, toolSummary: str, turnCount: int, expiresAt: str|None }
MemoryDecision { needLongTerm: bool, query: str, reason: str }
LongMemory    { memoryId: str, memoryType: str, memoryKey: str, content: str, confidence: float,
                createdAt: str, sourceConversationId: str|None, pinned: bool, retention: str }
MemoryCommand { action: "remember"|"forget"|"clear"|"recall", target: str, content: str, reply: str }
Intent        { route: "knowledge"|"order"|"recommend"|"after_sale"|"chitchat"|"abort",
                confidence: float, rewritten_query: str, slots: {orderNo?: str, productKeyword?: str} }
RetrievalResult { query: str, strategy: "hybrid", rerank_enabled: bool, rerank_applied: bool,
                  candidates: list[Chunk], reranked: list[Chunk], hit_count: int, top_score: float, error: str|None }
Chunk         { chunk_id: str, doc_id: str, doc_no: str, title: str, content: str, score: float,
                source: "vector"|"bm25"|"hybrid"|"rerank", vector_score: float, bm25_score: float,
                fusion_score: float, source_url: str, version: int, effective_at: str|None }
Citation      { index: int, doc_id: str, doc_no: str, title: str, snippet: str, score: float,
                sourceUrl: str, version: int, effectiveAt: str|None }
ToolCallRecord { name: str, args: dict, status: "SUCCESS"|"FAILED", error_code: str|None, latency_ms: int, summary: str }
ProductCard   { product_id: str, name: str, category?: str, brand?: str, minPrice?: str, maxPrice?: str,
                imageUrl?: str, productUrl?: str, inStock?: bool,
                skus: [{skuId, skuName, price, stockStatus}] }   # P5/P7 按商品聚合
Usage         { prompt_tokens: int, completion_tokens: int, total_tokens: int }
ClarifyState  { need: bool, question: str, count: int, reason: str }
HandoffPayload{ reasonCode: "user_request"|"high_risk_after_sale"|"repeated_failure"|"low_confidence"|"tool_failure",
                reason: str, message: str,
                contact: { label: str, channel: str, hours: str } }
AfterSaleResult { status: "completed"|"handoff"|"unavailable", issueType: str, orderNo?: str,
                  order_facts: str, afterSaleUrl?: str, missingOrderNo: bool }
SubAgentTrace { name: str, status: str, steps: int, deniedTools: list[str] }
```

### 2.5 多 Agent 契约与工具权限白名单（P7，`app/agents/contracts.py`）

每个子 Agent 独立 Pydantic 输入/输出 schema（继承 `SubAgentBaseInput/Output`）与最大步数，工具客户端按白名单强校验（`ScopedToolClient` 在方法调用前检查，越权直接抛 `ToolPermissionDenied`，不发出真实请求）：

| 子 Agent | 输入 schema | 输出 schema | 工具白名单 | 最大步数 | 终止条件 |
|---|---|---|---|---|---|
| 导购 `shopping` | `ShoppingAgentInput`（query/productKeyword/preferences） | `ShoppingAgentOutput`（status/facts/product_cards/citations/catalog_url） | `products.search`、`products.categories`、`kb.search` | 6 | 返回卡片+回答 / `no_match` 如实告知 / 工具失败 `unavailable` 降级 |
| 订单 `order` | `OrderAgentInput`（userId/orderNo/trackingNo/timeRef） | `OrderAgentOutput`（status/order_result/order_url） | `orders.list`、`orders.detail`、`orders.logistics` | 4 | 查到并回复 / 统一「未查到该订单」 / 工具失败 `unavailable` 降级 |
| 售后 `after_sale` | `AfterSaleAgentInput`（userId/orderNo/issueType） | `AfterSaleAgentOutput`（status/issueType/policy_citations/order_facts/after_sale_url/handoff） | `orders.detail`、`orders.logistics`、`kb.search`、`handoff` | 4 | 政策引用 + 订单指引完成 / 无政策依据 → `handoff(low_confidence)` / 工具失败降级 |
| 活动 `activity` | `ActivityAgentInput`（userId/productKeyword/amount） | `ActivityAgentOutput`（status/activity_result） | `activities.active`、`activities.quote`、`products.search`（仅关键词解析 productId）、`kb.search` | 4 | 返回当前有效活动/优惠 / 过期活动说明已结束 / 工具失败 `unavailable` 降级 |
| 通用知识 `knowledge` | `KnowledgeAgentInput`（query/rewrittenQuery） | `KnowledgeAgentOutput`（status/citations/hit_count） | `kb.search` | 2 | 有引用回答 / 无依据 `refused` / 低分转澄清或人工 |
| 澄清 `clarify` | `ClarifyAgentInput`（reason/question） | `ClarifyAgentOutput`（question/clarify_count） | 无 | 1 | 输出澄清问题（`finishReason=completed`）：首次细致澄清（不推转人工）→ 再次模糊抛出具体说明与转人工选项（`reason=handoff_offer`，仍不直接转接） |
| 人工 `handoff` | `HandoffAgentInput`（reasonCode/reason） | `HandoffAgentOutput`（payload） | 无 | 1 | 发 `handoff` 事件 + 提示文案，`finish_reason=handoff` |

Supervisor 意图识别与三层降级链：

1. **第一层（正常流程）**：LLM 路由成功且 `confidence ≥ HANDOFF_CONFIDENCE_THRESHOLD`（默认 0.6）且输入非乱码 → 进入对应子 Agent（`intent.source=llm`）；解析失败/低置信度/乱码 → 规则兜底（订单号/快递单号/订单/售后/活动/商品/推荐/政策/寒暄，`intent.source=rule_fallback`），再进入子 Agent
2. **第二层（追问确认 / 一次降级）**：
   - 首次模糊/乱码且规则无解 → `clarify` 细致通用澄清（`CLARIFY_REPLY`，列出商品/订单物流/售后/活动示例，**首次不推转人工**；`taskState.clarifyPending=true`、`clarifyCount=1`）
   - 再次模糊/乱码（`clarifyPending` 或 `clarifyCount≥1`）→ `clarify(reason=handoff_offer)` 输出 `HANDOFF_OFFER_REPLY`：具体说明可怎样继续描述，并给出「回复「转人工」接入人工客服」选项供用户选择；不直接发 `handoff` 事件
   - **画像频繁更替**：24h 窗口内称呼/偏好再次冲突（`profile_change_audit` 出现 `CONFLICT_PENDING`，由 `MemoryLoad.profile_conflict` 注入）且本轮涉及画像/称呼/偏好查询或推荐 → `clarify(profile_confirm)` 询问「你是希望我以后都叫你 X 吗 / 是否按最新偏好更新」，用户回复「是/不是/叫我X吧」在 `MemoryLoad` 中确认或拒绝并更新/保持画像
   - **同一问题反复提问**：`taskState.recentQuestions`（最近 6 条用户问题签名、语义路由与主题 `topic`，相似度 ≥0.72）第二次重复（含换述）→ `clarify(repeated_question)`：按路由/主题输出**具体细致的说明**（如售后类列出 7 天无理由条件、15 天质量问题退换/免费维修、办理流程与退款时效）并抛出「回复「转人工」」选项；售后/退换货类换述（如“可以退货吗/能帮我换货吗/我要退货”，未带订单号）按 `topic=after_sale` 判定为同一主题
   - **售后首次询问（正常回答，不推转人工）**：按 KB 参考资料分点给出条件/时效/例外/流程/退款时长，并追问具体诉求与订单号；修复 `FABRICATED_ACTION_RE` 误伤政策原文中的「免费维修」「提交售后申请」等正常表述，仅拦截「已为您登记/提交技术团队/免费更换」等代客承诺
3. **第三层（人工兜底 / 再降级保底）**：
   - 两次澄清后仍不清晰/乱码（`clarifyCount≥2`）→ `handoff(low_confidence)`
   - 画像冲突升级为 `UNSTABLE`（待确认期间再次冲突/超过上限）后仍涉及画像 → `handoff(profile_churn)`
   - 同一问题累计出现 ≥3 次仍继续重复 → `handoff(repeated_question)`
   - 用户明确要求人工（包括在转人工选项阶段回复「转人工」）→ `handoff(user_request)`；高风险投诉/安全类售后 → `handoff(high_risk_after_sale)`；连续多轮 `degraded`（`taskState.consecutiveFailures ≥ 2`）→ `handoff(repeated_failure)`
4. 模型/工具故障 → `degraded` 兜底或 `error` 可重试，不编造
5. `product/recommend/order/after_sale` 为缓存路由：Composer 生成后先做接地与越权校验（价格/型号必须来自商品工具结果、禁止「已为您登记/提交给技术团队/承诺为您免费更换」等代客承诺；政策原文中的「免费维修」「在订单中提交售后申请」属正常指引不拦截），通过后再发送 `token`，避免编造内容已流式发出无法撤回；商品卡片事件延后到正文与系统链接输出之后发送
6. **推荐检索相关性（v1.9）**：不做向量/关系图检索，仍以规则映射 + MySQL `LIKE`（name/category/brand/description）为准；`_recommend_keywords` 优先级为 ① 显式商品词（LLM/消息别名命中，如“耳机/双肩包”，命中后不再混入历史偏好）→ ② 当前消息场景线索（`PREFERENCE_INTENT_KEYWORDS` 多目标映射：游戏/电竞→机械键盘+耳机，听歌/音乐/耳机→耳机，户外运动→运动户外等，不再把“打游戏”笼统映射为整个“数码配件”）→ ③ 历史正向偏好（跳过 dislike 与否定从句）；多个检索词聚合结果按 `productId` 去重直至 5 个卡片

## 3. 各节点职责与写字段

| 节点 | 输入 | 输出（写入 State） | 失败处理 |
|---|---|---|---|
| `InputGuard` | `user_message`, `history` | `input_guard` | 规则 + 轻量模型判定：注入/越界/敏感 → `blocked`，`finish_reason=refused`，不走模型生成；PII 命中 → `rewrite` 脱敏后继续 |
| `MemoryLoad` | `user_id`, `conversation_id`, `user_message`, `history` | `short_memory`, `memory_decision`, `long_memories`, `memory_command` | 读 PG 失败仅记录日志并降级为无记忆；显式「记住/忘掉/清除记忆」、记忆查询（我叫什么/我之前问过什么等）在本节点确定性处理并直接收敛，不调用模型；查询严格基于已存记忆与历史，无记忆如实回复不记得 |
| `Supervisor` | `user_message`, `history`, `input_guard`, `short_memory.taskState` | `intent`（P7 可写 `handoff`） | P7 降级链见 §2.5：LLM 高置信度 → 子 Agent；低置信度/解析失败/超时 → 规则兜底；规则仍无解 → `clarify`（首次细致澄清；再次模糊 → `clarify(handoff_offer)` 抛转人工选项；两次后仍模糊 → `handoff(low_confidence)`）；重复提问第二次 → `clarify(repeated_question)` 细致说明+转人工选项，第三次 → `handoff(repeated_question)`；用户要求人工/高风险投诉/连续降级 → `handoff`；模型不可用时 Composer 统一降级 |
| `RetrievalDecision` | `intent`, `user_message`, `short_memory` | `retrieval_decision` | route=knowledge 且 query 非纯寒暄 → 需要检索；否则直连 Composer，不调用检索、不产生引用 |
| `Knowledge` | `intent.rewritten_query`, `user_message` | `retrieval`, `citations`（候选） | 按改写 query（保留原文作为无命中兜底）→ 向量 + BM25（轻量中文分词，PG 候选集打分）→ RRF 融合去重 → 权限/生效时间过滤（`status=PUBLISHED`、`visibility=PUBLIC`、`effectiveFrom/Until` 按服务器时间）→ Rerank（`RERANK_ENABLED` 默认开启，`RERANK_TOP_K=5`）→ `SCORE_THRESHOLD=0.3` 过滤；全空/低分 → 不强行回答，Composer 走无依据兜底（澄清/转人工提示） |
| `Order` | `user_id`, `intent.slots` | `tool_calls`, `product_cards`（可选） | 调内部工具 `orders` / `logistics`；`404` → 回答“未查到该订单”；工具超时/5xx → 按 `degrade_on_tool_error` 降级并标记 `degraded=true` |
| `Recommend` | `intent.slots.productKeyword` | `product_cards`, `tool_calls` | V1 占位：调商品搜索并返回卡片，不做个性化推荐 |
| `AfterSale` | `user_id`, `intent.slots.orderNo`, `intent.rewritten_query`, `user_message` | `after_sale_result`, `tool_calls`, `retrieval`, `citations`（P7 实现） | 工具限 `orders.detail`/`orders.logistics`/`kb.search`/`handoff`（只读，不做工单写操作）：有订单号则查本人订单（404 → 「未查到该订单」），再检索售后政策；政策命中 → 交给 Composer 生成「政策引用 + 订单事实 + 订单链接」；无政策依据 → 写 `handoff(low_confidence)` 由 Handoff 节点收敛；订单工具失败 → 仍基于政策回答并标 `degraded` |
| `Clarify` | `short_memory.taskState.clarifyCount` | `clarify`, `final_answer`, `finish_reason=completed` | 输出澄清追问（≤300 字）并记 `clarifyCount`；不使用任何业务工具；首次不推转人工 → 第二次改为 `handoff_offer` 细致说明+转人工选项 → 第三次仍模糊/重复 → `handoff(low_confidence/repeated_question)` |
| `Handoff` | `handoff`（payload） | `final_answer`, `finish_reason=handoff` | 发 `handoff` 事件（含 `reasonCode/reason/message/contact`）并输出提示文案；不调用业务工具；`done.finishReason=handoff` |
| `Composer` | 全部过程字段 + `short_memory` + `long_memories` | `draft_answer`, `citations`（最终 `index` 分配） | 用 `prompt_config` 的 `chat.compose` 模板 + 过程摘要 + 短期摘要/槽位 + 召回的长期记忆（带来源时间）生成；模型失败 → 模板化降级文案，`finish_reason=degraded` |
| `MemoryWrite`（异步） | 终态 State + `user_id`/`conversation_id` | PG 短期/长期记忆 | `done` 之后后台执行：短期摘要滚动更新（超出 20 轮的早期信息保留）；长期重要信息规则抽取（可选 LLM 置信度）→ 去重更新 → 条数/TTL 淘汰（`pinned`/`retention=explicit` 不参与普通淘汰）；失败只记日志不影响回答 |
| `OutputGuard` | `draft_answer`, `citations`, `finish_reason` | `final_answer`, `output_guard`, `finish_reason` | 三查：①长度裁剪至 `REPLY_MAX_CHARS=300`（按字符，不截断句子尽量）②有依据性：涉及退换货/保修等政策断言必须有 `citations`，否则改写为拒答/提示咨询人工 ③敏感/泄露检查；不通过 → `finish_reason=refused` 或输出兜底文案 |

## 4. 流式事件与节点对应

| 节点 | 发出事件 |
|---|---|
| `InputGuard` | 无（阻断时直接 `done{finishReason:refused}`） |
| `Knowledge` | `tool_status{tool:knowledge_search}` → 成功后 `citation` |
| `Order` | `tool_status{tool:order_query\|logistics_query}` |
| `Recommend` | `tool_status{tool:product_search}` → `product_card` |
| `Composer` | 逐段 `token`（内部可整段生成后按句切分/或直接流式，输出契约不变） |
| `Clarify` | `token`（澄清问题） |
| `Handoff` | `handoff`（结构化载荷）→ `token`（提示文案），随后 `done{finishReason:handoff}` |
| 任意节点 | 不可恢复错误 → `error` |

事件与 [chat-sse.md](../api/chat-sse.md) §3 完全一致；`seq` 由 Python 生成，Java 透传（可按需重排）。

## 5. Checkpoint 与状态恢复

- `thread_id = conversation_id`，`checkpoint_ns = "shopmind"`，由 LangGraph `AsyncPostgresSaver` 自动建表（`langgraph` schema/库内默认表），落 `POSTGRES_DB=shopmind_vector`
- 每轮请求以 `history`（Java 裁剪的最近 10 条）+ 本轮 `user_message` 作为输入；**不依赖 checkpoint 重建上下文**，checkpoint 只用于：单轮中断恢复（如超时）、调试回放、后续多轮 CodeAct 扩展
- State 必须在每轮结束时收敛：`final_answer`、`finish_reason`、`usage` 已写定；不存在挂起的 `interrupt`
- 序列化约束：只存纯数据（str/int/float/bool/list/dict/None），不存 ORM 对象、HTTP 客户端、向量数组

## 6. 不变量（测试必须覆盖）

1. `final_answer` 字符数 ≤ `REPLY_MAX_CHARS`（300）
2. 除 `chitchat` 外，政策类断言必须伴随 ≥1 条 `citations`，否则 `finish_reason ≠ completed`
3. `citations` 的 `index` 连续从 1 开始且与正文角标一一对应
4. `product_cards` 的 `sku_id` 必须来自 Java 工具返回值，不得由模型自由生成
5. 单轮节点跳转 ≤ `AGENT_MAX_STEPS`
6. 只有 `done` 或 `error` 之一作为终止事件，且 `error` 之后无 `done`
7. `userId` 只来自 Java 注入，State/日志中不出现明文手机号、地址全文
8. 长期记忆读写必须按 `user_id` 过滤，A 用户记忆对 B 用户不可见；删除/清除后不再召回
9. 无记忆时（历史与长期记忆均无）记忆查询如实回复「不记得」，不得编造
10. 每个子 Agent 只能调用其白名单内工具；越权调用被 `ScopedToolClient` 拒绝并记入 `sub_agent.deniedTools`
11. `finish_reason=handoff` 的轮次必须在 `done` 之前且仅发送一次 `handoff` 事件；`clarify` 为两阶段降级（首次细致澄清不推转人工 → 第二次 `handoff_offer` 细致说明并抛出转人工选项 → 第三次仍模糊/重复才升级为 `handoff`）
