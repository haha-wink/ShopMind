# syntax=docker/dockerfile:1
# 前端静态资源构建镜像（构建上下文：frontend-web/）
# 仅产出 dist（生产由 Java 同源静态托管，不单独运行 Nginx 容器）：
#   docker build -f frontend-web/Dockerfile --target build -t shopmind-web-build:latest frontend-web
#   docker create --name web-export shopmind-web-build:latest && docker cp web-export:/app/dist/. frontend-web/dist/
# 或使用 scripts/deploy.sh build 自动完成上述步骤。

FROM node:22-alpine AS build
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@12.3.4 --activate
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
# --ignore-scripts：跳过 esbuild/vue-demi 的安装期构建脚本（linux-x64 二进制由可选依赖提供，已验证构建通过）
RUN pnpm install --frozen-lockfile --ignore-scripts
COPY . .
RUN pnpm build

# 仅包含 dist 的最小阶段（便于 docker cp / --output 导出）
FROM scratch AS dist
COPY --from=build /app/dist /
