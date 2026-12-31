<div align="center">

# ShopMind · 电商智能客服

**能查 · 有据 · 会记 · 懂降级 · 可溯源**

面向电商消费场景的 **多 Agent 智能客服** 开源演示项目：Vue 3 流式对话 + Spring Boot 业务后端 + FastAPI / LangGraph AI 服务，覆盖知识库 RAG、订单物流查询、售后政策、活动优惠、三级记忆与人工接入降级。

[![Java](https://img.shields.io/badge/Java-17-ED8B00?logo=openjdk&logoColor=white)](backend-java)
[![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.x-6DB33F?logo=springboot&logoColor=white)](backend-java)
[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](ai-service-python)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](ai-service-python)
[![LangGraph](https://img.shields.io/badge/LangGraph-Multi--Agent-7C3AED)](ai-service-python)
[![Vue](https://img.shields.io/badge/Vue-3-4FC08D?logo=vue.js&logoColor=white)](frontend-web)
[![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)](frontend-web)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white)](deploy/docker-compose.prod.yml)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](deploy/docker-compose.prod.yml)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

</div>

---

## ✨ 项目特色

### 🔎 可溯源 RAG：不编造，答不了就拒答
- **混合检索链路**：pgvector 向量召回 + 轻量中文分词 BM25 → RRF 融合 → Rerank 精排 → 权限/生效期过滤 → 阈值拦截。
- **引用可追溯**：检索结果带 `docNo / version / effectiveAt / sourceUrl`，政策结论标注引用；无可靠依据时拒绝编造并走降级提示。
- **动态知识**：活动/政策支持本地 Markdown 同步、结构化写入 MySQL、过期自动失效。
- **量化验证**：提供 81 篇隔离评测语料 + 225 条自然口语问题、Top K=5 的离线评测脚本与独立复核脚本；默认在线链路 Recall@5 97.4%、Hit@5 99.0%，详见 [RAG 检索量化评测报告](docs/eval/rag-v2-report.md)。

### 🧭 多 Agent 工作流：LangGraph 编排 + 工具权限白名单
- `InputGuard → 记忆/意图路由 → 子 Agent / 检索 → 组装生成 → OutputGuard → 记忆写入`
- 五个业务子 Agent：**导购推荐 / 订单物流 / 售后处理 / 活动咨询 / 通用知识**，各自独立输入输出契约与最大步数。
- `ScopedToolClient` 在客户端层按白名单强校验工具调用（越权直接拦截并记录），业务事实（价格、库存、订单、物流）只来自 Java 工具。

### 🧠 三级记忆体系：跨轮、跨会话、有边界
- **上下文记忆**：最近 20 轮对话由 Java 注入；短期记忆（会话摘要/槽位/任务状态）与长期记忆（用户偏好/称呼/重要事实）持久化于 PostgreSQL。
- **严格隔离**：所有读写按 `userId / conversationId` 过滤；敏感记忆字段 AES-GCM 加密。
- **画像治理**：称呼/偏好 24h 频繁冲突时触发 `profile_change_audit` 审计与降级（确认 → 抑制不可靠画像 → 人工兜底）。

### 🛟 售后与模糊提问：有温度的两级降级
- **首次售后**：先分点细致回答政策（条件、时效、例外、办理流程、退款时长），并追问具体诉求与订单号，**不急着抛转人工**。
- **一次降级**：重复请求（含换述，如“可以退货吗 / 能帮我换货吗 / 我要退货”）或意图仍然模糊时，给出具体梳理/指引，并抛出「回复「转人工」」选项供用户选择。
- **二次保底**：第三次仍重复/模糊，自动发送 `handoff` 接入人工客服；明确要求人工、高风险投诉、连续工具失败直接转人工。
- 安全护栏：禁止“已为您登记/提交工单/承诺赔付”等越权承诺；回复长度 ≤300 字；拒绝注入与越界请求。

### 💬 流式对话体验与链接落点
- SSE 事件：`token / citation / product_card / tool_status / handoff / done / error`，支持状态条、错误重试与幂等重放。
- 商品推荐展示统一商品卡片（同商品聚合 SKU）；商品、订单链接分别落到轻量页面 `/products/:id`、`/orders/:orderNo`。
- 聊天记录采用 **消息区直接上滑加载历史对话**（无侧栏），微信风格时间显示，对话记录保留 **30 天**并自动清理。

### 🏗️ 工程化交付：为 2 核 2G 小机器而设计
- 模块化单体 Java 业务层 + 独立 Python AI 服务，职责与数据边界清晰；Redis 负责限流（20 次/分钟/用户）、并发流（1 路）与幂等。
- `requestId` 贯穿 Java / Python 日志与 `llm_call_log` / `tool_call_log`，支持全链路串联。
- 生产态仅 5 个容器（java / python / mysql / postgres / redis），前端由 Java 同源托管；配套 Dockerfile、生产 Compose、`.env.prod.example`、一键部署脚本与 E2E 冒烟脚本。

---

## 🎬 成果预演

> 以下截图来自项目本地真实运行效果（演示数据均为合成数据）。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/assets/screenshots/01-chat-guide.jpg" alt="导购推荐与商品卡片" width="100%"/>
      <br/><b>导购推荐 · 流式回答 + 商品卡片</b>
    </td>
    <td width="50%" align="center">
      <img src="docs/assets/screenshots/02-chat-after-sale.jpg" alt="售后政策细致回答" width="100%"/>
      <br/><b>售后政策 · 首次细致分点回答</b>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/assets/screenshots/03-product-detail.jpg" alt="商品详情页" width="100%"/>
      <br/><b>商品落点页 · 规格 / 价格 / 库存</b>
    </td>
    <td width="50%" align="center">
      <img src="docs/assets/screenshots/04-order-detail.jpg" alt="订单详情页" width="100%"/>
      <br/><b>订单落点页 · 状态 / 明细 / 物流轨迹</b>
    </td>
  </tr>
</table>

---

## 🧭 系统架构

![ShopMind 系统架构](docs/assets/architecture.svg)

**核心边界**：

- **Java 后端**：业务事实唯一来源（用户/会话/商品/订单/活动/知识文档），负责 JWT 鉴权、SSE 透传与落库、限流/幂等/并发控制、静态资源托管与遥测。
- **Python AI 服务**：只做 Agent 推理；不碰 MySQL，业务数据与工具统一经 Java `/internal/v1/**`（SSE + HMAC 内部鉴权），`userId` 只信 Java 注入。
- **数据存储**：MySQL 存业务与遥测；Redis 做限流/幂等/并发控制；PostgreSQL + pgvector 承载知识切片向量、三级记忆与 LangGraph checkpoint。
- **外部模型**：DashScope 通义百炼单 Key，LLM `qwen-flash` / Embedding `text-embedding-v3`（1024 维）/ Rerank `gte-rerank-v2`（可开关）。

<details>
<summary><b>展开：对话降级与生成链路</b></summary>

```mermaid
flowchart LR
    A["浏览器 Vue 3"] -->|"POST /api/chat/stream (SSE)"| B["Java 业务层"]
    B -->|"幂等 / 限流 / 并发校验"| C["Python AI 服务"]
    C --> D["InputGuard"]
    D --> E["Supervisor 意图路由"]
    E -->|"高置信度"| F["导购 / 订单 / 售后 / 活动 / 知识 子 Agent"]
    E -->|"低置信度"| G["规则兜底"]
    G -->|"仍无解"| H["Clarify 澄清"]
    H -->|"再次模糊"| I["细致说明 + 转人工选项"]
    I -->|"三次仍未解决"| J["Handoff 人工兜底"]
    F --> K["Composer + OutputGuard"]
    K --> L["按序输出 token / citation / product_card / handoff"]
    L --> B
    B --> M["消息落库 + requestId 遥测"]
```

</details>

---

## 🧩 功能清单

| 模块 | 能力 | 状态 |
|---|---|---|
| 对话与流式 | 登录、SSE 流式回答、状态条、错误重试、幂等重放、历史恢复 | ✅ |
| 知识问答 | 混合检索（向量 + BM25 + Rerank）、引用元数据、来源页、无依据拒答、输入/输出护栏 | ✅ |
| 导购与商品 | 商品/规格/价格/库存查询、场景多目标推荐、商品卡片与详情页落点 | ✅ |
| 订单与物流 | 订单号 / 快递单号查询本人订单与物流轨迹，越权统一 404，订单链接落点 | ✅ |
| 活动与政策 | 满减 / 满额包邮 / 限时折扣查询与试算、Markdown 同步、过期自动失效 | ✅ |
| 售后处理 | 政策检索 + 订单事实 + 办理指引；首次细致回答、两级降级、人工保底 | ✅ |
| 三级记忆 | 上下文 20 轮、短期摘要/槽位、长期画像与向量召回、冲突审计、加密存储 | ✅ |
| 多 Agent | 子 Agent 契约、工具白名单、步数上限、超时/失败降级 | ✅ |
| 可观测与安全 | JWT、限流、并发流、`requestId` 全链路、LLM/工具调用日志 | ✅ |
| 部署交付 | 5 容器 Docker Compose、2C2G 调优、一键脚本、E2E 冒烟、验收报告 | ✅ |

**V1 范围外（V2 规划）**：个性化推荐策略、售后工单提交与流转、真实人工坐席对接、管理后台、找回密码、多渠道（微信/淘宝/小程序）、多语言、语音/表情包图片、支付/退款/优惠券核销。

---

## 🛠️ 技术栈

| 层 | 技术选型 |
|---|---|
| 前端 | Vue 3 · TypeScript · Vite · Pinia · Element Plus · Vue Router |
| Java 后端 | Java 17 · Spring Boot 3 · Spring Security + JWT · MyBatis-Plus · Maven |
| AI 服务 | Python 3.13 · FastAPI · LangGraph · Pydantic v2 · uv · PostgreSQL Async Checkpointer |
| 模型 | DashScope：`qwen-flash` / `text-embedding-v3` / `gte-rerank-v2` |
| 存储 | MySQL 8.4（业务库）· Redis 7（限流/幂等/并发）· PostgreSQL 16 + pgvector（向量/记忆/checkpoint） |
| 交付 | Docker Compose · Bash · pytest · JUnit · ruff · vue-tsc · GitHub Actions CI |

---

## 🚀 快速开始

### 1. 准备环境变量

```bash
cp .env.example .env
# 编辑 .env：至少填写 LLM_API_KEY（Embedding / Rerank 可共用同一 Key）
```

> `.env` 已被 `.gitignore` 忽略，**请勿提交到版本库**。所有示例值均为开发占位符，生产必须替换为随机长密钥。

### 2. 本地开发启动

前置：Docker（中间件）、Python 3.13 + `uv`、Java 17 + Maven、Node 22 + `pnpm`。

```bash
# ① 启动中间件（首次启动自动建表与 seed 演示数据）
docker compose up -d mysql postgres redis

# ② 加载环境变量并启动 Python AI 服务（端口 8002）
set -a; source .env; set +a
cd ai-service-python && uv sync
uv run uvicorn app.main:app --host 0.0.0.0 --port 8002

# ③ 启动 Java 后端（端口 8088，需提前加载 .env）
cd backend-java && mvn spring-boot:run

# ④ 启动前端（端口 5173，直连 Java 8088）
cd frontend-web && pnpm install && pnpm dev
```

访问 `http://localhost:5173`，演示账号：`demo / ShopMind@123`（仅用于本地演示，seed 数据均为合成数据）。

首次初始化知识库与活动（中间件启动后）：

```bash
cd ai-service-python
uv run python ../scripts/ingest_kb.py
uv run python ../scripts/sync_activities.py
```

### 3. 2C2G 单机 Docker 一键部署

镜像请在本地或 CI（4G+ 内存）构建，2G 服务器只拉取运行：

```bash
# 本地/CI：构建前端 dist + Java/Python 镜像并导出 tar
cp .env.prod.example .env.prod
bash scripts/deploy.sh build
bash scripts/deploy.sh save
```

将 `deploy/images/*.tar`、`deploy/docker-compose.prod.yml`、`deploy/mysql`、`deploy/postgres`、`scripts/`、`content/`、`.env.prod.example` 按目录结构上传到服务器 `/opt/shopmind` 后：

```bash
cd /opt/shopmind
cp .env.prod.example .env.prod
vi .env.prod                 # 替换所有 CHANGE_ME：数据库/Redis 密码、JWT/HMAC 密钥、MEMORY_ENCRYPTION_KEY、LLM_API_KEY、WEB_BASE_URL
bash scripts/deploy.sh load
bash scripts/deploy.sh up    # 中间件 → 幂等迁移 → 应用健康检查 → 知识库入库 + 活动同步
bash scripts/deploy.sh health
```

资源预算：5 容器 `mem_limit` 合计约 1.66G，实测总内存约 550–603 MiB；完整步骤、备份、升级回滚与故障排查见 **[部署手册](docs/deployment.md)**。

---

## 📁 项目结构

```text
ShopMind/
├─ frontend-web/                 # Vue 3 + TypeScript 前端（聊天、商品/订单落点页）
├─ backend-java/                 # Spring Boot 3 业务后端（API / SSE / 鉴权 / 限流 / 消息落库）
├─ ai-service-python/            # FastAPI + LangGraph AI 服务（RAG / 多 Agent / 三级记忆）
│  ├─ app/agents/                # 子 Agent 契约与工具权限守卫
│  ├─ app/graph/                 # LangGraph 节点与编排
│  ├─ app/memory/                # 短期/长期记忆与画像审计
│  └─ tests/                     # pytest 单元测试（152 条）
├─ deploy/                       # Docker Compose、数据库初始化/迁移脚本
├─ content/                      # 活动/政策 Markdown 内容源
├─ scripts/                      # 一键部署、E2E 冒烟、知识入库、活动同步、RAG 评测
│  └─ eval/                      # 独立评测语料/问题集、建库与结果复核脚本
├─ docs/                         # 计划书、接口契约、架构设计、ADRs、部署手册、验收与评测报告
├─ docker-compose.yml            # 本地开发中间件编排
├─ .env.example                  # 本地开发环境变量模板（无真实密钥）
├─ .env.prod.example             # 生产环境变量模板（占位符）
└─ README.md
```

---

## 🧪 测试与质量

| 检查项 | 命令 | 当前结果 |
|---|---|---|
| Python 单测 | `cd ai-service-python && uv run pytest -q` | **152 passed** |
| Python Lint | `cd ai-service-python && uv run ruff check .` | 通过 |
| Java 单测 | `mvn -B -f backend-java/pom.xml test` | **57 passed** |
| 前端类型检查 + 构建 | `cd frontend-web && pnpm build` | 通过 |
| E2E 冒烟（13 项） | `python3 scripts/e2e_smoke.py --base-url http://127.0.0.1:8088` | 13/13 通过（本地与 Docker 等价环境） |
| Docker 生产编排验证 | 5 容器 healthy、幂等迁移与 seed、内存核对 | 通过（空闲 ≈550 MiB，冒烟后 ≈603 MiB） |
| RAG 检索离线评测 | `ai-service-python/.venv/Scripts/python.exe scripts/eval_rag.py` | Recall@5 97.4% / Hit@5 99.0%（225 条，Top K=5） |

CI（[.github/workflows/ci.yml](.github/workflows/ci.yml)）包含 4 个 job：Java build & test、Python lint & test、Frontend typecheck & build、Compose config validation。

---

## 📊 RAG 检索量化评测

评测**只测检索层**（召回 → RRF 融合 → 阈值 → Rerank → Top K），不调用生成 LLM，避免把生成质量混入召回指标。

- **评测语料**：81 篇 / 81 个切片，存放在隔离 PostgreSQL 库 `shopmind_vector_eval`（不改动业务库）；包含同类政策/商品干扰文档，以及 4 篇已过期活动文档（用于检验生效期过滤与拒答）。
- **评测问题**：225 条自然口语问题（可回答 192 条、应拒答 33 条），覆盖口语、短句、长场景、错别字与多意图；标签在评测前按业务文档固定，不由检索模型反推；语料与问题 SHA-256 指纹随结果保存。
- **统一口径**：所有配置均使用生产 **Top K = 5**（小于语料文档数 81），并附带阈值敏感性分析；结果由独立脚本从逐题原始结果重算校验。
- **已知局限**：语料与问题为合成构造（非线上真实流量日志），目前每篇 1 个切片、仅评估文档级检索，不代表最终回答正确率，也未基于本评测集调参。

### 总体结果（默认在线链路与消融）

| 配置 | Recall@1 | Recall@3 | Recall@5 | Hit@1 | Hit@3 | Hit@5 | MRR@5 | 负样本空召回率 | 平均延迟 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 混合检索 + Rerank（默认在线） | 82.5% | 93.8% | 97.4% | 90.6% | 95.8% | 99.0% | 0.937 | 12.1% | 336.7ms |
| 混合检索（关闭 Rerank） | 83.1% | 93.5% | 95.6% | 91.7% | 96.4% | 97.4% | 0.941 | 0.0% | 34.8ms* |
| 仅向量召回 | 80.7% | 93.8% | 95.8% | 89.1% | 96.4% | 97.4% | 0.928 | 0.0% | 34.5ms* |
| 仅 BM25 召回 | 75.5% | 88.5% | 91.9% | 81.8% | 91.1% | 93.8% | 0.870 | 39.4% | 35.4ms* |

\* 离线消融模式复用查询向量缓存，延迟不代表线上链路；默认在线链路端到端实测 P50 325.7ms / P95 417.7ms。

**主要发现**：Rerank 主要提升 Top5 覆盖率（Recall@5 95.6% → 97.4%），但本评测中多意图（Recall@1 43.3%、Recall@5 83.3%）与负样本/过期活动拒答仍是短板（在线负样本空召回率仅 12.1%，过期活动 0%）；将 Rerank 阈值从 0.08 提高到 0.14~0.16 可显著提升拒答但会牺牲少量召回，属于明确的线上调参方向，当前未默认改动。

### 复现方式

```bash
cd ai-service-python
# 1) 把评测语料写入隔离库 shopmind_vector_eval（需要 .env 中的 PostgreSQL 与 DashScope 配置）
uv run python ../scripts/eval/build_eval_corpus.py
# 2) 运行检索评测，生成 docs/eval/rag-v2-report.md 与 rag-v2-results.json
uv run python ../scripts/eval_rag.py
# 3) 独立复核指标、标签完整性、指纹与 Top K 约束
uv run python ../scripts/eval/verify_rag_eval.py
```

评测文件：[报告](docs/eval/rag-v2-report.md) · [原始结果](docs/eval/rag-v2-results.json) · [评测语料](scripts/eval/rag_eval_corpus.json) · [评测问题](scripts/eval/rag_eval_queries.json) · [建库脚本](scripts/eval/build_eval_corpus.py) · [复核脚本](scripts/eval/verify_rag_eval.py) · [评测脚本](scripts/eval_rag.py)

---

## 📚 文档索引

| 文档 | 内容 |
|---|---|
| [项目计划书](docs/plan.md) | 目标范围、需求边界、阶段计划与完成记录 |
| [接口契约 · Chat SSE](docs/api/chat-sse.md) | SSE 事件字段、顺序与降级约定 |
| [接口契约 · 通用约定](docs/api/common-conventions.md) | 响应信封、错误码、幂等、HMAC、限流 |
| [接口契约 · Java-Python 协议](docs/api/java-python-protocol.md) | 内部调用请求体、签名、超时与重试 |
| [接口契约 · 内部工具 API](docs/api/internal-tool-api.md) | 商品/订单/物流/活动/遥测/知识库内部接口 |
| [接口契约 · 前端 API](docs/api/frontend-api.md) | 会话、消息、商品、订单、来源页接口 |
| [架构设计 · LangGraph State](docs/architecture/langgraph-state.md) | State 字段、节点职责、工具白名单、三级记忆与不变量 |
| [ADR](docs/adr/0001-modular-monolith-java-python-split.md) | 架构决策：模块化单体拆分、模型选型、SSE 契约与 Checkpoint |
| [部署手册](docs/deployment.md) | 2C2G 单机部署、配置、验收、运维与常见问题 |
| [V1 验收报告](docs/v1-acceptance-report.md) | 验收口径、测试与联调实测记录 |
| [RAG 检索量化评测报告](docs/eval/rag-v2-report.md) | v2 独立评测集、Top-K 召回率、消融对比、阈值敏感性与失败样本 |
| [文档索引](docs/README.md) | 全部文档导航 |

---

## 🔐 安全与隐私说明

- **密钥不落库**：仅通过环境变量注入；仓库只包含 `.env.example` / `.env.prod.example` 占位模板，`.env`、`.env.prod`、密钥文件、日志与部署产物均被 `.gitignore` 忽略。
- **数据边界**：Python 不直连 MySQL，不自行信任 `userId`；内部接口使用 HMAC 鉴权；工具按子 Agent 白名单隔离。
- **隐私保护**：长期记忆敏感字段使用 AES-GCM 加密；日志/遥测记录 `requestId`、token 用量与延迟，不记录密钥与完整敏感信息；对话记录默认保留 30 天后自动清理。
- **演示数据**：seed 商品、订单、用户、手机号、地址、账号密码均为合成演示数据，不包含任何真实个人信息。
- **开源使用**：克隆后请使用自己的模型 API Key 与随机密钥，不要复用任何示例值，也不要把本地 `.env` 推到远端。

---
