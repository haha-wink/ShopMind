package com.shopmind.common;

/**
 * 统一错误码（对应 docs/api/common-conventions.md §3）。
 */
public enum ErrorCode {

    VALIDATION_FAILED(400, false, "请求参数不合法"),
    AUTH_UNAUTHORIZED(401, false, "未登录或登录已失效"),
    AUTH_TOKEN_EXPIRED(401, false, "登录已过期，请重新登录"),
    AUTH_FORBIDDEN(403, false, "无权访问该资源"),
    NOT_FOUND(404, false, "资源不存在"),
    METHOD_NOT_ALLOWED(405, false, "请求方法不支持"),
    CONFLICT(409, false, "请求冲突"),
    IDEMPOTENCY_IN_PROGRESS(409, true, "请求正在处理中，请稍后重试"),
    IDEMPOTENCY_CONFLICT(409, false, "相同的幂等键对应了不同的请求内容"),
    PAYLOAD_TOO_LARGE(413, false, "请求内容过大"),
    RATE_LIMITED(429, true, "请求过于频繁，请稍后重试"),
    LLM_QUOTA_EXCEEDED(429, false, "模型配额已用尽，请联系管理员"),
    INTERNAL_ERROR(500, true, "服务内部异常，请稍后重试"),
    LLM_UPSTREAM_ERROR(502, true, "模型服务暂时不可用，请稍后重试"),
    TOOL_EXECUTION_FAILED(502, true, "查询服务暂时不可用，请稍后重试"),
    AI_SERVICE_UNAVAILABLE(503, true, "AI 服务暂时不可用，请稍后重试"),
    AI_SERVICE_TIMEOUT(504, true, "AI 服务响应超时，请稍后重试");

    private final int httpStatus;
    private final boolean retryable;
    private final String defaultMessage;

    ErrorCode(int httpStatus, boolean retryable, String defaultMessage) {
        this.httpStatus = httpStatus;
        this.retryable = retryable;
        this.defaultMessage = defaultMessage;
    }

    public int httpStatus() {
        return httpStatus;
    }

    public boolean retryable() {
        return retryable;
    }

    public String defaultMessage() {
        return defaultMessage;
    }
}
