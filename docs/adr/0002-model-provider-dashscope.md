# ADR-0002：统一模型供应商 DashScope，模型可配置切换

- 状态：已接受（P0 冻结），含 2026-12-30 实测修订
- 日期：2026-12-30

## 背景

V1 需要 LLM 对话、Embedding、Rerank 三类能力。分别接三家供应商会带来 3 个 Key、3 套错误处理与配额管理。

## 决策

1. **默认供应商：通义百炼 DashScope**，一个 Key 覆盖：
   - LLM：OpenAI 兼容模式 `https://dashscope.aliyuncs.com/compatible-mode/v1`
   - Embedding：同兼容模式 `/embeddings`，`text-embedding-v3`，`dimension=1024`
   - Rerank：原生接口 `https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank`，`gte-rerank-v2`
2. **模型名不硬编码**：统一从 `.env` / `model_config` 读取（`LLM_MODEL`、`EMBEDDING_MODEL`、`RERANK_MODEL`），换模型只改配置
3. **实测修订（2026-12-30）**：Key 可用，但 `qwen-plus` 免费额度耗尽（`403 insufficient_quota`），切换为 `qwen-flash`（实测非流式与 SSE 流式均 200）。`qwen-turbo`/`qwen3-max` 返回 `404 model_not_found`，不可选
4. **Rerank 默认关闭**（`RERANK_ENABLED=false`）：接口实测可用，但 V1 先跑纯向量 + BM25 混合召回，确认基线后再开启
5. **降级**：模型调用失败时按错误码区分 `LLM_QUOTA_EXCEEDED` / `LLM_UPSTREAM_ERROR`，回复走模板兜底，`finish_reason=degraded`
6. 备选：DeepSeek 仅提供对话模型（无 Embedding/Rerank），若切换需保留百炼或另接 Embedding 供应商，故不改变统一供应商的默认结构

## 后果

- 正面：一套 Key、一套计费、一套错误码；多模型对比只需改 `LLM_MODEL`
- 负面：耦合单一供应商；`qwen-flash` 质量低于 `qwen-plus`，如充值后可直接切回 `qwen-plus`
- 监测：`model_config.api_key_ref` 只存环境变量名，不存明文 Key；`llm_call_log` 按模型记录用量便于评估切换成本
