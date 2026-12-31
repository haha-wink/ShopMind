package com.shopmind.internal.dto;

public record ToolCallItem(String requestId, String conversationId, String userId, String toolName, Object argsJson,
                           String resultSummary, String status, String errorCode, Integer latencyMs,
                           String createdAt) {
}
