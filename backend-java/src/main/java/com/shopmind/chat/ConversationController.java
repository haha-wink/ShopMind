package com.shopmind.chat;

import com.shopmind.chat.dto.ConversationMessagesView;
import com.shopmind.chat.dto.ConversationView;
import com.shopmind.common.ApiException;
import com.shopmind.common.ApiResponse;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.SecurityUtils;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/conversations")
public class ConversationController {

    private final ConversationQueryService conversationQueryService;

    public ConversationController(ConversationQueryService conversationQueryService) {
        this.conversationQueryService = conversationQueryService;
    }

    @GetMapping
    public ApiResponse<Map<String, List<ConversationView>>> list(
            @RequestParam(required = false) Integer limit,
            @RequestParam(required = false) String beforeId) {
        Long cursor = null;
        if (beforeId != null && !beforeId.isBlank()) {
            try {
                cursor = Long.parseLong(beforeId);
            } catch (NumberFormatException ex) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "beforeId 非法");
            }
        }
        return ApiResponse.ok(conversationQueryService.list(SecurityUtils.currentUser(), limit, cursor));
    }

    @GetMapping("/{conversationId}/messages")
    public ApiResponse<ConversationMessagesView> messages(@PathVariable String conversationId,
                                                          @RequestParam(required = false) Integer limit) {
        long id;
        try {
            id = Long.parseLong(conversationId);
        } catch (NumberFormatException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "conversationId 非法");
        }
        return ApiResponse.ok(conversationQueryService.messages(id, SecurityUtils.currentUser(), limit));
    }
}
