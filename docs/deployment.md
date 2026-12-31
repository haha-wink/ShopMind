# ShopMind 部署手册（2C2G 单机 Docker Compose）

> 适用版本：V1（P9 交付）。目标环境：2 核 2G 云服务器（Ubuntu 22.04/24.04，Docker 24+ / Compose v2）。
> 生产/演示只运行 **5 个容器**：`java`（后端 + 前端静态资源）、`python`（AI Agent 服务）、`mysql`、`postgres`、`redis`。

## 1. 部署架构与资源预算

```text
云服务器 2C2G（仅暴露 Java 端口，默认 8088；不单独部署 Nginx）
├─ shopmind-java      :8088   后端 API + 前端 dist（/app/web）+ 活动 Markdown（挂载 ../content）
├─ shopmind-python    :8002   AI Agent 服务（uvicorn 单 worker，仅内网可达）
├─ shopmind-mysql     :3306   业务库（内部网络）
├─ shopmind-postgres  :5432   向量 + 记忆 + checkpoint（内部网络）
└─ shopmind-redis     :6379   限流 / 幂等 / 并发锁（内部网络，无持久化）
```

| 容器 | mem_limit | 关键调优（已写入 `deploy/docker-compose.prod.yml`） |
|---|---|---|
| mysql | 480m | `innodb-buffer-pool-size=128M`、`performance-schema=OFF`、`skip-log-bin`、`max-connections=50` |
| postgres | 256m | `shared_buffers=64MB`、`max_connections=30`、`work_mem=4MB` |
| redis | 96m | `maxmemory 64mb`、`allkeys-lru`、`appendonly no` |
| java | 512m | `-Xms128m -Xmx256m -XX:MaxMetaspaceSize=128m -XX:+UseSerialGC` |
| python | 320m | uvicorn `--workers 1`，不引入 torch 等重依赖 |

> 容器 `mem_limit` 合计约 1.66G；2G 机器需配合 1–2G swap（见 3.1）。若实测超预算，优先关闭商品图片/卡片美化增强，保留商品/订单链接与核心能力（P8 分档）。

## 2. 交付物

| 文件 | 说明 |
|---|---|
| `frontend-web/Dockerfile` | 前端静态资源构建（多阶段 node:22 + pnpm，仅产出 dist） |
| `backend-java/Dockerfile` | Java 多阶段构建（maven → JRE 17 alpine），内置 jar + dist + 活动内容 |
| `ai-service-python/Dockerfile` | AI 服务镜像（uv 官方 Python 3.13 基础镜像，含 `scripts/` 便于容器内入库/同步） |
| `deploy/docker-compose.prod.yml` | 5 容器编排：内存限制、调优参数、健康检查、MySQL/PG 迁移目录挂载 |
| `.env.prod.example` | 生产环境变量模板（复制为 `.env.prod` 后修改密钥/域名） |
| `scripts/deploy.sh` | 一键脚本：`build / save / load / up / migrate / seed / health / status / logs / down` |
| `scripts/e2e_smoke.py` | E2E 冒烟脚本（登录 → 知识问答 → 拒答 → 订单 → 快递单号 → 越权 → 记忆 → 活动 → 转人工 → 幂等 → 限流 → 并发流） |

## 3. 服务器初始化（一次性）

### 3.1 安装 Docker 与配置 swap

```bash
# Ubuntu 示例：安装 Docker Engine + Compose 插件（已装可跳过）
curl -fsSL https://get.docker.com | sh
sudo systemctl enable --now docker

# 2G 内存建议增加 1–2G swap（避免构建/峰值时 OOM）
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

### 3.2 开放端口与防火墙

仅需放行对外端口 `JAVA_PORT`（默认 `8088`，如需 80 可改为 `80` 并在安全组放行；Linux 下映射 80 需 root 或设置 `net.ipv4.ip_unprivileged_port_start=80`）：

```bash
sudo ufw allow 8088/tcp   # 按云厂商安全组同步放行
```

## 4. 构建镜像（本地或 CI，4G+ 内存机器执行，**不要在 2G 服务器上构建**）

仓库根目录执行：

```bash
bash scripts/deploy.sh build
# 等价步骤：
# 1) 构建前端 dist（node:22 + pnpm build）
# 2) docker build -f backend-java/Dockerfile -t shopmind-java:latest .
# 3) docker build -f ai-service-python/Dockerfile -t shopmind-python:latest .
```

镜像标签默认 `latest`，可用环境变量 `IMAGE_TAG=v1.0.0` 指定（会同步写入 `.env.prod` 或导出时使用）。

### 4.1 方式 A：导出 tar 上传到服务器（无镜像仓库时推荐）

```bash
bash scripts/deploy.sh save
# 产物：deploy/images/shopmind-java_latest.tar、deploy/images/shopmind-python_latest.tar
scp -r deploy/images scripts/deploy.sh deploy/docker-compose.prod.yml deploy/mysql deploy/postgres content .env.prod user@SERVER:/opt/shopmind/
```

服务器上（`/opt/shopmind` 目录结构需保留 `deploy/`、`scripts/`、`content/`、`.env.prod`）：

```bash
cd /opt/shopmind
docker load -i deploy/images/shopmind-java_latest.tar
docker load -i deploy/images/shopmind-python_latest.tar
# 中间件基础镜像可提前拉取或首次启动自动拉取：
docker pull mysql:8.4 && docker pull pgvector/pgvector:pg16 && docker pull redis:7-alpine
```

也可直接执行 `bash scripts/deploy.sh load` 自动导入 `deploy/images/*.tar`（`up` 会尝试自动 `load`）。

### 4.2 方式 B：推送到镜像仓库

```bash
docker tag shopmind-java:latest registry.example.com/shopmind-java:v1.0.0
docker tag shopmind-python:latest registry.example.com/shopmind-python:v1.0.0
docker push registry.example.com/shopmind-java:v1.0.0
docker push registry.example.com/shopmind-python:v1.0.0
```

服务器 `.env.prod` 设置：

```dotenv
IMAGE_TAG=v1.0.0
JAVA_IMAGE=registry.example.com/shopmind-java:v1.0.0
PYTHON_IMAGE=registry.example.com/shopmind-python:v1.0.0
```

然后 `docker login registry.example.com`，执行 `bash scripts/deploy.sh up`（`--no-build` 不会在服务器构建）。

## 5. 首次启动

```bash
cd /opt/shopmind
cp .env.prod.example .env.prod    # 首次；已有时跳过
vi .env.prod
```

**必须修改的配置项**：

| 配置 | 说明 |
|---|---|
| `WEB_BASE_URL` | 浏览器实际访问地址，如 `http://SERVER_IP:8088`（用于商品/订单/来源链接） |
| `JAVA_PORT` | 对外端口，默认 `8088` |
| `CONVERSATION_RETENTION_DAYS` | 对话记录保留天数，默认 `30`（超期会话列表不可见并由定时任务清理；`<=0` 关闭） |
| `MYSQL_PASSWORD` / `MYSQL_ROOT_PASSWORD` / `POSTGRES_PASSWORD` / `REDIS_PASSWORD` | 随机长密码 |
| `JWT_SECRET` / `INTERNAL_API_TOKEN` / `INTERNAL_HMAC_SECRET` / `MEMORY_ENCRYPTION_KEY` | 随机长字符串（`JWT_SECRET` ≥32 字符） |
| `LLM_API_KEY`（`EMBEDDING_API_KEY` / `RERANK_API_KEY` 留空则共用 LLM Key） | DashScope API Key |

启动（自动完成：中间件健康检查 → 幂等 SQL 迁移 → 启动应用 → 健康检查 → 知识库入库 + 活动同步）：

```bash
bash scripts/deploy.sh up
```

脚本步骤说明：

1. `docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod up -d mysql postgres redis` 并等待健康；
2. 在容器内执行 `deploy/mysql/migrations/*.sql` 与 `deploy/postgres/migrations/*.sql`（全部幂等，可重复执行）；
3. `up -d --no-build java python` 并等待健康（`/healthz`）；
4. 容器内执行 `python /app/scripts/ingest_kb.py`（知识库切片向量化，未变更文档跳过）与 `python /app/scripts/sync_activities.py`（活动 Markdown → MySQL/PG）；
5. 输出容器健康状态与 `docker stats`，并校验 `http://127.0.0.1:${JAVA_PORT}/healthz`。

跳过首次入库可设置 `SKIP_SEED=1`；跳过 SQL 迁移设置 `SKIP_MIGRATE=1`。

启动后访问 `http://SERVER_IP:8088`，使用演示账号 `demo / ShopMind@123` 登录，即可看到聊天页与当前会话；消息区向上滑动会自动加载更早的历史对话（仅保留近 30 天，超期由后台定时任务清理）。

## 6. 验收与冒烟

### 6.1 E2E 冒烟脚本

在任意可访问服务器的机器（或服务器本机）执行：

```bash
python3 scripts/e2e_smoke.py --base-url http://SERVER_IP:8088
```

覆盖 13 项：登录/错误密码、知识问答（引用 + `requestId`）、注入拒答、订单物流链接、快递单号、越权查他人订单、长期记忆跨会话语义召回、活动咨询、转人工 `handoff`、幂等重放不重复落库、每用户每分钟 20 次限流（第 21 次 `429`）、同用户并发流 1（`429`）。

> 冒烟会注册临时测试用户（`smoke*`）并在 `demo` 下产生测试会话；如需清理可手动删除对应记录。

### 6.2 可观测核对（requestId 串联）

1. 任意一轮对话响应头 / SSE `done` 中取 `requestId`；
2. 查应用日志：`bash scripts/deploy.sh logs java 200 | grep <requestId>`（Java 会输出 `chat stream finished requestId=... conversationId=... finishReason=... latencyMs=...`）；
3. 查调用日志（MySQL）：

```bash
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod exec mysql \
  sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" -e "SELECT request_id, model, prompt_tokens, completion_tokens, latency_ms, created_at FROM llm_call_log ORDER BY id DESC LIMIT 5; SELECT request_id, tool_name, status, latency_ms, created_at FROM tool_call_log ORDER BY id DESC LIMIT 5;"'
```

或查看 Java 日志（同一 `requestId` 可串联 Java → Python 调用与落库）：`bash scripts/deploy.sh logs java 200 | grep <requestId>`。

### 6.3 Rerank 基线与开关对比

默认 `RERANK_ENABLED=true`（P6 起）。切换对比：

```bash
sed -i 's/^RERANK_ENABLED=.*/RERANK_ENABLED=false/' .env.prod
docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod up -d --no-build python
# 重复问「退货政策是什么 / 我这个东西不想要了，怎么退？」对比 citation 命中与相关性
```

对比完成后恢复 `RERANK_ENABLED=true` 并 `up -d --no-build python`。

### 6.4 资源检查

```bash
bash scripts/deploy.sh health
# 或
docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}'
```

验收标准：5 容器均 `healthy`，`docker stats` 总内存 ≤ 1.6G。若超出预算：

- 确认宿主机已启用 swap；
- 降低 MySQL buffer pool / JVM 堆（`JAVA_OPTS` 内置于 Dockerfile，可改 `-Xmx` 后重建镜像）；
- 或按 P8 分档关闭增强项（图片/美化），核心链接与信息保持可用。

## 7. 日常运维

| 操作 | 命令 |
|---|---|
| 查看状态 | `bash scripts/deploy.sh status` / `bash scripts/deploy.sh health` |
| 查看日志 | `bash scripts/deploy.sh logs java 200`（可换 `python / mysql / postgres / redis`） |
| 重启单个服务 | `docker compose -f deploy/docker-compose.prod.yml --env-file .env.prod restart java` |
| 停止 | `bash scripts/deploy.sh down`（保留数据卷；`down -v` 会清空数据） |
| 更新活动 Markdown | 修改 `content/activities/*.md` → `bash scripts/deploy.sh seed`（Java 侧 30s 缓存） |
| 修改知识库文档 | 通过 `deploy/mysql/migrations` 增量 SQL 或手工 SQL 更新 `kb_document` 后执行 `bash scripts/deploy.sh seed` |
| 备份 MySQL | `docker compose ... exec -T mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction "$MYSQL_DATABASE"' > backup_shopmind_$(date +%F).sql` |
| 备份 PostgreSQL | `docker compose ... exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > backup_pg_$(date +%F).sql` |

### 升级与回滚

1. 新版本在本地/CI 构建镜像（`IMAGE_TAG=v1.1.0 bash scripts/deploy.sh build && bash scripts/deploy.sh save`）；
2. 服务器 `docker load -i deploy/images/*.tar`，`.env.prod` 修改 `IMAGE_TAG=v1.1.0`；
3. `bash scripts/deploy.sh up`（自动执行幂等迁移与入库）；
4. 回滚：`.env.prod` 改回旧 `IMAGE_TAG` → `docker compose ... up -d --no-build java python`。数据库迁移均为幂等增量（新增列/新增表），旧版本可兼容继续运行；如涉及破坏性变更需先备份数据。

## 8. 常见问题

| 现象 | 处理 |
|---|---|
| `scripts/deploy.sh` 报 `.env.prod` 不存在 | `cp .env.prod.example .env.prod` 并填写密钥 |
| `docker compose` 提示变量 required | `.env.prod` 缺少带 `:?` 的必填变量（参考 `.env.prod.example`） |
| Java 容器无法访问 MySQL/Redis | 确认使用 `deploy/docker-compose.prod.yml`（服务名 `mysql`/`redis`，不要使用宿主机 localhost）；检查密码一致 |
| 页面能打开但接口 401/500 | 查看 `logs java`；确认 `.env.prod` 的 `JWT_SECRET` 等已设置，浏览器清除旧 token 后重新登录 |
| 知识问答回复「暂时没有查到相关的可靠资料」 | 首次 `ingest_kb.py` 未成功（检查 `LLM_API_KEY`/`EMBEDDING_API_KEY` 与网络）；执行 `bash scripts/deploy.sh seed` 重试 |
| 商品/订单链接打不开或指向 localhost | `WEB_BASE_URL` 未改为服务器公网地址；修改 `.env.prod` 后重启 `python`（活动/链接拼接在 AI 服务侧） |
| 2G 服务器 OOM / 容器被杀 | 启用 swap；`docker stats` 观察峰值；按 6.4 调优或关闭前端增强项 |
| 首次启动 MySQL 初始化较慢 | `start_period=40s`，首次建库+seed 约 30–60s，等待健康检查完成即可 |
| pnpm/Docker 构建报 `ERR_PNPM_IGNORED_BUILDS` | 已在 `frontend-web/Dockerfile` 使用 `pnpm install --frozen-lockfile --ignore-scripts`，请勿删除该参数 |
| Python 导入 `cryptography` 失败 | `uv.lock` 已包含 cryptography/cffi/pycparser；如修改 `pyproject.toml` 请重新 `uv lock` 并重建镜像（不要手工只装进本地 venv） |

## 9. 实测验证记录（2026-12-31，本机 Docker 等价环境）

使用独立项目名 `shopmindverify`、端口 `18088` 启动完整 5 容器编排：

- 5 容器全部 healthy；新库幂等迁移（MySQL 4 个 + PG 2 个）成功；`ingest_kb.py` 5 文档入库、`sync_activities.py` 4 活动同步成功
- `scripts/e2e_smoke.py --base-url http://127.0.0.1:18088` **13/13 通过**（含限流 20 次/分钟与并发流 1）
- `docker stats` 总内存：空闲约 **550 MiB**，冒烟后约 **603 MiB**（mysql 206 / postgres 34 / redis 4 / java 238 / python 121），低于 1.6G 预算；真实 2C2G 主机请在 `bash scripts/deploy.sh up` 后复核 `docker stats`
- 遥测：`llm_call_log` 31 行、`tool_call_log` 8 行，`requestId` 可跨 Java/Python 日志与 MySQL 遥测串联
- 验证完成后已 `docker compose ... down -v` 清理，不影响正式环境
