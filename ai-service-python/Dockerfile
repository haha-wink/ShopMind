# syntax=docker/dockerfile:1
# AI 服务镜像（构建上下文：仓库根目录，复用 scripts/ 便于容器内执行 KB 入库与活动同步）
#   docker build -f ai-service-python/Dockerfile -t shopmind-python:latest .

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS runtime
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY ai-service-python/pyproject.toml ai-service-python/uv.lock ./ai-service-python/
RUN cd ai-service-python && uv sync --frozen --no-dev --no-install-project
COPY ai-service-python/app ./ai-service-python/app
COPY scripts ./scripts
ENV PATH="/app/ai-service-python/.venv/bin:$PATH"
WORKDIR /app/ai-service-python
EXPOSE 8002
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8002", "--workers", "1"]
