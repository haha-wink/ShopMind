package com.shopmind.chat;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ChatServiceHistoryTest {

    private static List<Map<String, String>> turns(int count) {
        List<Map<String, String>> history = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            history.add(Map.of("role", "user", "content", "问题" + i));
            history.add(Map.of("role", "assistant", "content", "回答" + i));
        }
        return history;
    }

    @Test
    void keepsLastTwentyTurns() {
        List<Map<String, String>> trimmed = ChatService.trimHistory(turns(25), 20, 10000, 2000);
        assertEquals(40, trimmed.size());
        assertEquals("user", trimmed.get(0).get("role"));
        assertEquals("问题5", trimmed.get(0).get("content"));
        assertEquals("assistant", trimmed.get(trimmed.size() - 1).get("role"));
        assertEquals("回答24", trimmed.get(trimmed.size() - 1).get("content"));
    }

    @Test
    void truncatesSingleMessageToMaxChars() {
        String longText = "长".repeat(3000);
        List<Map<String, String>> trimmed = ChatService.trimHistory(
                List.of(Map.of("role", "user", "content", longText)), 20, 10000, 2000);
        assertEquals(1, trimmed.size());
        assertEquals(2000, trimmed.get(0).get("content").length());
    }

    @Test
    void dropsEarliestTurnsWhenTokenBudgetExceeded() {
        List<Map<String, String>> trimmed = ChatService.trimHistory(turns(25), 20, 30, 2000);
        assertTrue(trimmed.size() < 40);
        assertEquals("assistant", trimmed.get(trimmed.size() - 1).get("role"));
        assertEquals("回答24", trimmed.get(trimmed.size() - 1).get("content"));
        assertEquals("user", trimmed.get(0).get("role"));
        assertTrue(trimmed.size() >= 2);
    }

    @Test
    void ignoresInvalidRolesAndBlankContent() {
        List<Map<String, String>> input = new ArrayList<>();
        input.add(Map.of("role", "system", "content", "忽略"));
        input.add(Map.of("role", "user", "content", "  "));
        Map<String, String> assistant = new LinkedHashMap<>();
        assistant.put("role", "assistant");
        assistant.put("content", "你好");
        input.add(assistant);
        List<Map<String, String>> trimmed = ChatService.trimHistory(input, 20, 6000, 2000);
        assertEquals(1, trimmed.size());
        assertEquals("assistant", trimmed.get(0).get("role"));
    }
}
