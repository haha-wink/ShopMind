package com.shopmind.chat.dto;

import java.util.List;

public record ConversationMessagesView(String conversationId, List<MessageView> items) {
}
