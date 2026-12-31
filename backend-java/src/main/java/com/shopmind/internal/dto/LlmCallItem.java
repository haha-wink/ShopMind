package com.shopmind.internal.dto;

public record LlmCallItem(String requestId, String conversationId, String userId, String callType, String provider,
                          String model, Integer promptTokens, Integer completionTokens, Integer totalTokens,
                          Integer latencyMs, String status, String errorCode, String createdAt) {
}
