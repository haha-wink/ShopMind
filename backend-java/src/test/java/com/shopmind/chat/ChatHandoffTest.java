package com.shopmind.chat;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

class ChatHandoffTest {

    private final ObjectMapper objectMapper = new ObjectMapper();

    @Test
    void parsesHandoffReasonCodeAndReason() {
        String json = "{\"seq\":2,\"reasonCode\":\"user_request\",\"reason\":\"用户明确要求转人工\","
                + "\"message\":\"转人工\",\"contact\":{\"label\":\"在线人工客服\"}}";
        ChatService.HandoffMeta meta = ChatService.parseHandoffMeta(json, objectMapper);
        assertEquals("user_request", meta.reasonCode());
        assertEquals("用户明确要求转人工", meta.reason());
    }

    @Test
    void fallsBackWhenHandoffPayloadMissingOrBroken() {
        ChatService.HandoffMeta blank = ChatService.parseHandoffMeta("", objectMapper);
        assertEquals("unknown", blank.reasonCode());
        assertEquals("转人工", blank.reason());

        ChatService.HandoffMeta broken = ChatService.parseHandoffMeta("{not-json", objectMapper);
        assertEquals("unknown", broken.reasonCode());

        ChatService.HandoffMeta partial = ChatService.parseHandoffMeta("{\"message\":\"人工\"}", objectMapper);
        assertEquals("unknown", partial.reasonCode());
        assertEquals("转人工", partial.reason());
    }

    @Test
    void recordRoundTripKeepsHandoffSnapshot() throws Exception {
        IdempotencyService.IdemRecord record = new IdempotencyService.IdemRecord("fp", "DONE", "1001", "90002",
                "转人工提示", "handoff", 1, 2, 100, null, null,
                "{\"reasonCode\":\"low_confidence\",\"reason\":\"澄清后仍无法明确用户需求\"}");
        String json = objectMapper.writeValueAsString(record);
        IdempotencyService.IdemRecord parsed = objectMapper.readValue(json, IdempotencyService.IdemRecord.class);
        assertEquals("handoff", parsed.finishReason());
        assertEquals("low_confidence",
                ChatService.parseHandoffMeta(parsed.handoffJson(), objectMapper).reasonCode());
    }

    @Test
    void conversationHandoffFieldsDefaultToNullBeforeMarked() {
        com.shopmind.domain.entity.Conversation conversation = new com.shopmind.domain.entity.Conversation();
        assertNull(conversation.getHandoffStatus());
        assertNull(conversation.getHandoffReason());
        assertNull(conversation.getHandoffAt());
    }
}
