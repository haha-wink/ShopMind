#!/usr/bin/env bash
# ShopMind 生产/演示环境一键部署脚本（2C2G，5 容器）
# 用法：
#   bash scripts/deploy.sh build          # 本地/CI：构建前端 dist + Java/Python 镜像（需要 4G+ 内存）
#   bash scripts/deploy.sh save           # 导出应用镜像到 deploy/images/*.tar
#   bash scripts/deploy.sh load           # 在服务器导入 deploy/images/*.tar
#   bash scripts/deploy.sh up             # 启动中间件 → 迁移 SQL → 启动应用 → 健康检查 → 首次入库（幂等）
#   bash scripts/deploy.sh migrate        # 仅执行 MySQL/PostgreSQL 幂等迁移
#   bash scripts/deploy.sh seed           # 仅执行知识库入库 + 活动同步
#   bash scripts/deploy.sh health         # 健康检查 + docker stats
#   bash scripts/deploy.sh status|logs|down
# 环境变量：
#   ENV_FILE=.env.prod（默认仓库根目录 .env.prod）
#   SKIP_SEED=1 跳过首次入库；SKIP_MIGRATE=1 跳过 SQL 迁移

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/deploy/docker-compose.prod.yml"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/.env.prod}"
IMAGES_DIR="$ROOT_DIR/deploy/images"
SERVICES=(mysql postgres redis java python)
APP_SERVICES=(java python)

if [ ! -f "$ENV_FILE" ]; then
  echo "[deploy] 未找到 $ENV_FILE，请先执行：cp .env.prod.example .env.prod 并修改其中的密钥/地址" >&2
  exit 1
fi
ENV_FILE="$(cd "$(dirname "$ENV_FILE")" && pwd)/$(basename "$ENV_FILE")"

IMAGE_TAG="${IMAGE_TAG:-$(grep -E '^IMAGE_TAG=' "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '\r"' || true)}"
IMAGE_TAG="${IMAGE_TAG:-latest}"
export JAVA_IMAGE="${JAVA_IMAGE:-shopmind-java:$IMAGE_TAG}"
export PYTHON_IMAGE="${PYTHON_IMAGE:-shopmind-python:$IMAGE_TAG}"

compose() {
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
}

wait_healthy() {
  local timeout="${1:-180}"
  shift
  local targets=("$@")
  local start=$SECONDS
  local pending=()
  for name in "${targets[@]}"; do
    local container
    container="$(compose ps -q "$name" 2>/dev/null || true)"
    if [ -z "$container" ]; then
      echo "[deploy] 服务 $name 未创建" >&2
      return 1
    fi
    pending+=("$name")
  done
  while [ "${#pending[@]}" -gt 0 ]; do
    local next=()
    for name in "${pending[@]}"; do
      local container status
      container="$(compose ps -q "$name" | head -n1)"
      status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container" 2>/dev/null || echo unknown)"
      if [ "$status" = "healthy" ]; then
        echo "[deploy] $name healthy"
      elif [ "$status" = "exited" ] || [ "$status" = "dead" ]; then
        echo "[deploy] $name 异常退出：$status" >&2
        docker logs --tail 40 "$container" >&2 || true
        return 1
      else
        next+=("$name")
      fi
    done
    pending=()
    if [ "${#next[@]}" -gt 0 ]; then
      pending=("${next[@]}")
    fi
    if [ "${#pending[@]}" -eq 0 ]; then
      break
    fi
    if [ $((SECONDS - start)) -ge "$timeout" ]; then
      echo "[deploy] 等待健康检查超时（${timeout}s）：${pending[*]}" >&2
      return 1
    fi
    sleep 3
  done
}

cmd_build() {
  echo "[deploy] 1/3 构建前端静态资源 dist ..."
  docker build -f "$ROOT_DIR/frontend-web/Dockerfile" --target build \
    -t "shopmind-web-build:$IMAGE_TAG" "$ROOT_DIR/frontend-web"
  docker rm -f shopmind-web-export >/dev/null 2>&1 || true
  docker create --name shopmind-web-export "shopmind-web-build:$IMAGE_TAG" >/dev/null
  rm -rf "$ROOT_DIR/frontend-web/dist"
  mkdir -p "$ROOT_DIR/frontend-web/dist"
  docker cp shopmind-web-export:/app/dist/. "$ROOT_DIR/frontend-web/dist/"
  docker rm shopmind-web-export >/dev/null
  echo "[deploy] 2/3 构建 Java 镜像 $JAVA_IMAGE ..."
  docker build -f "$ROOT_DIR/backend-java/Dockerfile" -t "$JAVA_IMAGE" "$ROOT_DIR"
  echo "[deploy] 3/3 构建 Python 镜像 $PYTHON_IMAGE ..."
  docker build -f "$ROOT_DIR/ai-service-python/Dockerfile" -t "$PYTHON_IMAGE" "$ROOT_DIR"
  echo "[deploy] 镜像构建完成：$JAVA_IMAGE / $PYTHON_IMAGE"
}

cmd_save() {
  mkdir -p "$IMAGES_DIR"
  echo "[deploy] 导出应用镜像到 $IMAGES_DIR ..."
  local java_name="${JAVA_IMAGE//\//_}"
  local python_name="${PYTHON_IMAGE//\//_}"
  docker save -o "$IMAGES_DIR/${java_name//:/_}.tar" "$JAVA_IMAGE"
  docker save -o "$IMAGES_DIR/${python_name//:/_}.tar" "$PYTHON_IMAGE"
  ls -lh "$IMAGES_DIR"
}

cmd_load() {
  if ! ls "$IMAGES_DIR"/*.tar >/dev/null 2>&1; then
    echo "[deploy] $IMAGES_DIR 下无 tar 镜像，跳过导入（使用镜像仓库拉取或本地已构建镜像）"
    return 0
  fi
  for tar in "$IMAGES_DIR"/*.tar; do
    echo "[deploy] docker load $tar"
    docker load -i "$tar"
  done
}

cmd_migrate() {
  echo "[deploy] 应用 MySQL 增量迁移（幂等）..."
  compose exec -T mysql sh -c '
    set -e
    for f in /migrations/*.sql; do
      echo "  [mysql] apply $(basename "$f")"
      MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot --default-character-set=utf8mb4 "$MYSQL_DATABASE" < "$f"
    done
  '
  echo "[deploy] 应用 PostgreSQL 增量迁移（幂等）..."
  compose exec -T postgres sh -c '
    set -e
    for f in /migrations/*.sql; do
      echo "  [postgres] apply $(basename "$f")"
      psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f "$f" >/dev/null
    done
  '
}

cmd_seed() {
  echo "[deploy] 知识库入库（幂等，未变更文档跳过）..."
  compose exec -T python python /app/scripts/ingest_kb.py
  echo "[deploy] 活动/政策同步（本地 Markdown → MySQL/PostgreSQL）..."
  compose exec -T python python /app/scripts/sync_activities.py
}

cmd_up() {
  echo "[deploy] 启动中间件（mysql/postgres/redis）..."
  compose up -d mysql postgres redis
  wait_healthy 120 mysql postgres redis
  if [ "${SKIP_MIGRATE:-0}" != "1" ]; then
    cmd_migrate
  fi
  echo "[deploy] 启动应用（java/python）..."
  compose up -d --no-build java python
  wait_healthy 180 java python
  if [ "${SKIP_SEED:-0}" != "1" ]; then
    cmd_seed
  fi
  cmd_health
}

cmd_health() {
  echo "[deploy] 容器健康状态："
  local failed=0
  for name in "${SERVICES[@]}"; do
    local container status
    container="$(compose ps -q "$name" 2>/dev/null | head -n1 || true)"
    if [ -z "$container" ]; then
      echo "  $name: 未创建"
      failed=1
      continue
    fi
    status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container" 2>/dev/null || echo unknown)"
    local mem
    mem="$(docker inspect --format '{{.State.Status}}' "$container" 2>/dev/null || echo unknown)"
    printf '  %-8s health=%-8s state=%s\n' "$name" "$status" "$mem"
    if [ "$status" != "healthy" ]; then
      failed=1
    fi
  done
  echo "[deploy] 资源占用（docker stats --no-stream）："
  compose stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}' || true
  return "$failed"
}

JAVA_PORT_VALUE="$(grep -E '^JAVA_PORT=' "$ENV_FILE" | tail -n1 | cut -d= -f2- | tr -d '\r"' || true)"
JAVA_PORT_VALUE="${JAVA_PORT_VALUE:-8088}"
health_check_http() {
  echo "[deploy] 验证 HTTP 健康检查 http://127.0.0.1:${JAVA_PORT_VALUE}/healthz ..."
  curl -fsS "http://127.0.0.1:${JAVA_PORT_VALUE}/healthz" && echo
}

case "${1:-up}" in
  build) cmd_build ;;
  save) cmd_save ;;
  load) cmd_load ;;
  migrate) cmd_migrate ;;
  seed) cmd_seed ;;
  up) cmd_up; health_check_http ;;
  health) cmd_health; health_check_http ;;
  status) compose ps ;;
  logs) compose logs --tail "${2:-100}" "${@:3}" ;;
  down) compose down ;;
  *)
    echo "用法：bash scripts/deploy.sh [build|save|load|up|migrate|seed|health|status|logs|down]" >&2
    exit 1
    ;;
esac
