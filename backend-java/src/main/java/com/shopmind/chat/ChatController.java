package com.shopmind.chat;

import com.shopmind.auth.AuthUser;
import com.shopmind.chat.dto.ChatRequest;
import com.shopmind.common.SecurityUtils;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

@RestController
@RequestMapping("/api/chat")
public class ChatController {

    private final ChatService chatService;

    public ChatController(ChatService chatService) {
        this.chatService = chatService;
    }

    @PostMapping("/stream")
    public SseEmitter stream(@Valid @RequestBody ChatRequest request,
                             @RequestHeader(value = "Idempotency-Key", required = false) String idempotencyKey,
                             HttpServletResponse response) {
        AuthUser user = SecurityUtils.currentUser();
        return chatService.startStream(user, request, idempotencyKey, response);
    }
}
