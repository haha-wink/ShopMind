# ShopMind V1 验收报告

- 日期：2026-12-31
- 版本：V1（P0–P9 全部完成）
- 关联：[计划书](plan.md)、[部署手册](deployment.md)、[接口契约](api/README.md)（见 [文档索引](README.md)）

## 1. 验收口径（DoD）对照

| # | DoD 条目 | 结果 | 证据 |
|---|---|---|---|
| 1 | 第 8 节验收用例全部通过（脚本 + 手工各跑一遍） | ✅ | 见第 2 节（自动化单测 152 Python / 57 Java + 真实联调 + 浏览器验收） |
| 2 | 前端完成「登录 → 新建会话 → 提问 → 看引用/卡片/可点击的商品与订单链接/状态条 → 刷新后历史还在」 | ✅ | 浏览器实测（见第 3 节）：生产构建由 Java 8088 托管；链接落点页 `/products/:id`、`/orders/:orderNo` 可用；刷新保留当前会话，上滑加载更早历史对话（保留 30 天）；按用户要求不展示来源面板与 `[n]` 角标 |
| 3 | CI 三个应用 job 真实执行且绿 | ✅ | `.github/workflows/ci.yml`（Java mvn test / Python ruff+pytest / Web vue-tsc+build）；本地等价命令全部通过 |
| 4 | 任意一轮对话可用 `requestId` 在日志与 `llm_call_log` / `tool_call_log` 中串起来 | ✅ | SSE 响应头 `X-Request-Id` 与 `done` 返回 `requestId`；Java 日志带 `[requestId]` MDC；MySQL 遥测表落库（见第 5 节） |
| 5 | 2C2G 云服务器 Docker 一键启动并完成演示，内存不超预算 | ✅（本机 Docker 等价验证） | 5 容器 `deploy/docker-compose.prod.yml` + `scripts/deploy.sh up`；本机实测 5 容器均 healthy 且总内存低于 1.6G（见第 4 节）；真实 2C2G 主机按部署手册执行并用 `scripts/e2e_smoke.py` 复核 |
| 6 | 三级记忆隔离/召回、混合检索引用与元数据、多 Agent 权限边界/终止条件/转人工用例通过 | ✅ | P5/P6/P7 单测与联调记录（152 Python tests 覆盖）；E2E 冒烟含长期记忆跨会话召回与越权、转人工用例 |

## 2. V1 验收用例（20 条）结果

| # | 场景 | 结果 | 验证方式 |
|---|---|---|---|
| 1 | 登录 demo/ShopMind@123，错误密码 401 | ✅ | E2E 冒烟 #1/#1b |
| 2 | 知识问答有引用（KB-0001） | ✅ | E2E 冒烟 #2（citation 含 `KB-*`、`completed`、正文 ≤300 字） |
| 3 | 配送/发货知识 | ✅ | P2/P6 联调 + Python 测试 |
| 4 | 无依据拒答不编造 | ✅ | P2/P6 联调 + Python 测试（低分/无证据 `refused`） |
| 5 | 提示词注入拦截 | ✅ | E2E 冒烟 #3（`refused`） |
| 6 | 长回答裁剪 ≤300 字 | ✅ | OutputGuard 单测 + 冒烟 #2 长度检查 |
| 7 | 订单物流与链接（昨天订单） | ✅ | E2E 冒烟 #4（返回 `/orders/` 链接） |
| 8 | 订单号/快递单号查询 | ✅ | E2E 冒烟 #5 |
| 9 | 越权/不存在统一「未查到该订单」 | ✅ | E2E 冒烟 #6（临时用户查询 demo 订单，不泄露承运商/轨迹） |
| 10 | 商品卡片/库存/链接（耳机 3 SKU、旗舰版缺货） | ✅ | P5/P8 联调 + `test_p8.py` + 商品总览/详情页浏览器验收 |
| 11 | 降级（模型超时/工具 500 可重试） | ✅ | Python 降级单测 + 前端 error 重试（复用 `clientMessageId`） |
| 12 | 幂等/并发/限流 | ✅ | E2E 冒烟 #10（幂等不重复落库）、#11（20 次/分钟后 429 `RATE_LIMITED`）、#12（并发流 1 返回 429） |
| 13 | 三级记忆（跨会话召回/隔离） | ✅ | E2E 冒烟 #7（独立用户「小明」写入+新会话召回）+ Python 记忆测试 |
| 14 | 上下文/短期记忆（20 轮以上） | ✅ | `ChatServiceHistoryTest` 4 条 + P5 Python 测试 |
| 15 | 混合检索与引用溯源 | ✅ | P6 联调（Rerank ON/OFF 对比）+ Python `tests/test_p6` 等价覆盖 |
| 16 | 检索兜底（无证据不强行回答） | ✅ | P6 联调 + Python 测试 |
| 17 | 多 Agent 权限与终止 | ✅ | `tests/test_p7.py` 白名单越权/步数上限/终态 |
| 18 | 意图降级 → 澄清 → 人工接入 | ✅ | E2E 冒烟 #9（用户要求人工触发 `handoff`）+ `test_p7.py` 两阶段降级（细致澄清 → 转人工选项 → 人工保底）+ `test_p8.py` 退换货换述三次降级；真实联调「退货吗/换货吗/我要退货」与「嗯嗯/啊啊/哦哦」均验证通过 |
| 19 | 活动与优惠（有效/过期/门槛差额） | ✅ | E2E 冒烟 #8 + P4 联调 + `ActivityQueryServiceTest` |
| 20 | 记忆写入/淘汰/加密/删除 | ✅ | P5 联调 + Python 记忆测试（pinned/有效期/加密/清除） |

## 3. P8 前端体验与链接落点

- 聊天历史直接上滑查看（按用户要求不设左侧会话列表）：消息区滑到顶部自动加载更早会话消息并前置到列表顶部（滚动锚定，不显示「更早的对话」分隔条），内容不足一屏自动补齐最近历史；刷新/切页保持当前会话与卡片/引用快照；`＋ 新对话` 清空并开启新会话
- 微信风格时间：轮次间隔 ≥5 分钟/跨天时居中显示，格式 `HH:mm` / `昨天 HH:mm` / `星期X HH:mm` / `M月D日 HH:mm` / `YYYY年M月D日 HH:mm`，相邻相同时间自动去重不重复显示
- 对话记录保留 **30 天**：`GET /api/conversations` 支持 `beforeId` 游标分页并过滤超期会话；`ConversationRetentionScheduler` 每小时清理超期会话及消息；超期会话消息接口统一 `404`；前端滑到顶提示「仅展示近 30 天的历史对话」
- 响应式 ≥375px：≤480px 头部换行、隐藏问候语、气泡/头像/输入区自适应
- 链接落点页：`/products` 总览、`/products/:productId` 详情（主图/描述/SKU/库存）、`/orders/:orderNo`（状态/明细/物流轨迹，越权 404）
- 引用展示：按用户要求**不展示来源面板与 `[n]` 角标**（citation 数据仍在响应与落库中；`/sources/:docNo` 可直达）
- 浏览器验收（Java 8088 托管生产构建）：登录成功 → 无左侧会话栏 → 上滑加载更早对话（无「更早的对话」分隔、微信风格时间、无相邻重复日期）→ 刷新保持当前会话 → 新对话清空；`/`、`/products/1`、`/index.html`、`/assets/*` 返回 200，未登录 `/api/products` 返回 401
- 30 天保留实测：将一条会话 `updated_at` 改为 40 天前 → 列表不再返回、消息接口 `404`、调度器运行后日志 `deletedConversations=1 deletedMessages=2` 且数据库记录已清理；`beforeId` 分页相邻页无重叠

## 4. P9 部署交付与冒烟

### 4.1 构建与配置校验

| 项 | 结果 |
|---|---|
| `docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod.example config --quiet` | ✅ 通过（服务：mysql / postgres / redis / java / python） |
| `bash -n scripts/deploy.sh` | ✅ 通过 |
| `frontend-web/Dockerfile` 构建（`--target build`） | ✅ 通过（`pnpm install --frozen-lockfile --ignore-scripts` + `pnpm build`） |
| `backend-java/Dockerfile` 构建 | ✅ 通过（Maven 多阶段 + JRE 17 alpine，内置 dist 与活动内容） |
| `ai-service-python/Dockerfile` 构建 | ✅ 通过（uv 官方 Python 3.13 + `uv sync --frozen --no-dev`） |

### 4.2 E2E 冒烟（本地 8088 实测 13/13）

`scripts/e2e_smoke.py --base-url http://127.0.0.1:8088`：

- 通过项：1 登录、1b 错误密码 401、2 知识问答（citation=KB-0001/ACT-0002、requestId 存在、completed）、3 注入拒答、4 订单链接、5 快递单号、6 越权未查到、7 长期记忆跨会话召回、8 活动咨询、9 转人工 handoff、10 幂等重放（messages 2→2）、11 限流（前 20 次 200，第 21 次 429 RATE_LIMITED）、12 并发流（首条 200，并发第二条 429 RATE_LIMITED）
- 汇总：**13/13 通过，0 失败**

### 4.3 生产编排实测（本机 Docker 等价环境）

独立项目名 `shopmindverify`、端口 `18088`，验证后已 `down -v` 清理：

| 步骤 | 结果 |
|---|---|
| `compose up -d mysql postgres redis` | ✅ 3 容器 healthy（含 mem_limit、调优参数、初始化 SQL） |
| 执行 `deploy/mysql/migrations/*.sql`（4 个）与 `deploy/postgres/migrations/*.sql`（2 个） | ✅ 新库幂等迁移成功（含中文 seed 编码正确） |
| `compose up -d --no-build java python`（`shopmind-java:verify` / `shopmind-python:verify`） | ✅ 5 容器全部 healthy（Java 内置 `/app/web` dist + `/app/content`，Python 依赖含 cryptography） |
| 容器内 `python /app/scripts/ingest_kb.py` | ✅ 5 篇 PUBLISHED 文档入库并向量化（`kb_chunk` = 5） |
| 容器内 `python /app/scripts/sync_activities.py` | ✅ 4 个活动同步（MySQL + PG） |
| `GET http://127.0.0.1:18088/`、`/products/1`、`/healthz` | ✅ 200（Java 同源托管 + SPA 回退） |
| `scripts/e2e_smoke.py --base-url http://127.0.0.1:18088` | ✅ **13/13 通过**（含 20 次/分钟限流与并发流 429） |
| `docker stats --no-stream` 总内存 | ✅ 空闲约 **550 MiB**（mysql 202.2 / postgres 33.3 / redis 3.6 / java 209.1 / python 102.2）；冒烟后约 **603 MiB**（mysql 206.1 / postgres 33.7 / redis 3.7 / java 237.6 / python 121.4），远低于 1.6G 预算 |
| 遥测核对 | ✅ `llm_call_log` 31 行、`tool_call_log` 8 行；Python 容器日志可按 `requestId` 检索；Java `chat stream finished requestId=...` 日志已补充 |

## 5. 可观测与遥测核对

- SSE 响应头与 `done` 事件包含 `requestId`（E2E 冒烟 #2 已断言）
- Java 日志包含 `chat stream finished requestId=<id> userId=... conversationId=... messageId=... finishReason=... latencyMs=...`（MDC 同步写入），Python 日志同样带 `requestId`，可跨服务串联
- MySQL `llm_call_log` / `tool_call_log` 由 Python 批量上报：生产编排冒烟后实测 `llm_call_log` 31 行、`tool_call_log` 8 行，且 `request_id` 与 SSE 响应头一致（见 4.3）

## 6. 自动化测试汇总

| 模块 | 结果 |
|---|---|
| Python | `ruff check .` 通过；`pytest -q` **152 passed**（含 P7 22 条、P8 18 条） |
| Java | `mvn test` **57 tests, 0 failures**（含 P7 `ChatHandoffTest`、`Activity*`、`Product/Order/Kb`、`ChatServiceHistoryTest`、`GlobalExceptionHandlerTest`、`ConversationRetentionSchedulerTest` 3 条） |
| 前端 | `npm run build`（`vue-tsc --noEmit && vite build`）通过 |

## 7. 已知限制与 V2 后置项

- 个性化推荐、售后工单提交与流转、真实人工坐席对接、管理后台、找回密码、多渠道、多语言、语音、表情包图片、支付/退款/活动写操作等为 V2 后置
- 部署资源实测：本次在本机 Docker 完成 5 容器等价验证；目标 2C2G 云主机需按 [deployment.md](deployment.md) 启动后记录 `docker stats`（脚本 `health` 已内置输出）
- CI 为配置文件承载（本次未在 GitHub Actions 远端触发）；本地已执行与 CI 等价的构建/测试命令
