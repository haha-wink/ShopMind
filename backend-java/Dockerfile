# syntax=docker/dockerfile:1
# Java 业务服务镜像（构建上下文：仓库根目录）
# 前置：已构建 frontend-web/dist（scripts/deploy.sh build 会自动完成）
#   docker build -f backend-java/Dockerfile -t shopmind-java:latest .
# 镜像内置：后端 jar + 前端静态资源（/app/web）+ 活动 Markdown（/app/content）

FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /build
COPY backend-java/pom.xml ./
RUN mvn -B -q dependency:go-offline
COPY backend-java/src ./src
RUN mvn -B -q -DskipTests package

FROM eclipse-temurin:17-jre-alpine
WORKDIR /app
RUN addgroup -S shopmind && adduser -S shopmind -G shopmind
COPY --from=build /build/target/shopmind-backend-0.1.0.jar /app/app.jar
COPY frontend-web/dist /app/web
COPY content /app/content
USER shopmind
ENV WEB_DIST_DIR=/app/web \
    ACTIVITY_CONTENT_DIR=/app/content/activities
EXPOSE 8088
ENTRYPOINT ["java", "-Xms128m", "-Xmx256m", "-XX:MaxMetaspaceSize=128m", "-XX:+UseSerialGC", "-jar", "/app/app.jar"]
