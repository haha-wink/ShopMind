package com.shopmind.chat.dto;

public record MessageView(String messageId, String role, String content, String finishReason, Object citations,
                          Object productCards, Object handoff, int promptTokens, int completionTokens,
                          int latencyMs, String createdAt) {
}
