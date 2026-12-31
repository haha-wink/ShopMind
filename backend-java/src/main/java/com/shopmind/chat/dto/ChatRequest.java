package com.shopmind.chat.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

public record ChatRequest(
        String conversationId,
        @NotBlank(message = "clientMessageId 不能为空") @Size(max = 64, message = "clientMessageId 过长") String clientMessageId,
        @NotBlank(message = "message 不能为空") String message) {
}
