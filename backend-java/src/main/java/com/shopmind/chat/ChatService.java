package com.shopmind.chat;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.shopmind.auth.AuthUser;
import com.shopmind.chat.dto.ChatRequest;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.RequestIdFilter;
import com.shopmind.config.ShopMindProperties;
import com.shopmind.domain.entity.Conversation;
import com.shopmind.domain.entity.Message;
import com.shopmind.domain.mapper.ConversationMapper;
import com.shopmind.domain.mapper.MessageMapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

@Service
public class ChatService {

    private static final Logger log = LoggerFactory.getLogger(ChatService.class);
    private static final int MAX_MESSAGE_CHARS = 2000;

    private final ConversationMapper conversationMapper;
    private final MessageMapper messageMapper;
    private final IdempotencyService idempotencyService;
    private final AiServiceClient aiServiceClient;
    private final StringRedisTemplate redisTemplate;
    private final Executor sseExecutor;
    private final ShopMindProperties properties;
    private final ObjectMapper objectMapper;

    public ChatService(ConversationMapper conversationMapper, MessageMapper messageMapper,
                       IdempotencyService idempotencyService, AiServiceClient aiServiceClient,
                       StringRedisTemplate redisTemplate, @Qualifier("sseExecutor") Executor sseExecutor,
                       ShopMindProperties properties, ObjectMapper objectMapper) {
        this.conversationMapper = conversationMapper;
        this.messageMapper = messageMapper;
        this.idempotencyService = idempotencyService;
        this.aiServiceClient = aiServiceClient;
        this.redisTemplate = redisTemplate;
        this.sseExecutor = sseExecutor;
        this.properties = properties;
        this.objectMapper = objectMapper;
    }

    public SseEmitter startStream(AuthUser user, ChatRequest request, String idempotencyKey,
                                  HttpServletResponse response) {
        String requestId = RequestIdFilter.current();
        String message = request.message() == null ? "" : request.message().trim();
        if (message.isEmpty() || message.length() > MAX_MESSAGE_CHARS) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "message 长度需在 1-2000 之间");
        }
        String clientMessageId = request.clientMessageId().trim();
        String idemKey = StringUtils.hasText(idempotencyKey) ? idempotencyKey.trim() : clientMessageId;
        if (idemKey.length() > 64) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "Idempotency-Key 过长");
        }

        checkRateLimit(user.id(), requestId);
        acquireStreamSlot(user.id(), requestId);
        boolean slotReleased = false;
        try {
            String fingerprint = idempotencyService.fingerprint(user.id(), request.conversationId(), clientMessageId,
                    message);
            IdempotencyService.Reservation reservation = idempotencyService.reserve(user.id(), idemKey, fingerprint);
            switch (reservation.kind()) {
                case CONFLICT -> throw new ApiException(ErrorCode.IDEMPOTENCY_CONFLICT);
                case IN_PROGRESS -> throw new ApiException(ErrorCode.IDEMPOTENCY_IN_PROGRESS);
                case REPLAY -> {
                    IdempotencyService.IdemRecord record = reservation.record();
                    SseEmitter emitter = new SseEmitter(properties.getSseTimeoutSeconds() * 1000);
                    response.setHeader("X-Conversation-Id", record.conversationId());
                    response.setHeader("X-Message-Id", record.messageId());
                    releaseStreamSlot(user.id());
                    slotReleased = true;
                    replay(emitter, record);
                    return emitter;
                }
                case NEW -> {
                    // 继续处理
                }
            }

            Long conversationId;
            Message userMessage;
            try {
                conversationId = resolveConversation(user.id(), request.conversationId(), message);
                userMessage = persistUserMessage(conversationId, user.id(), message, clientMessageId, requestId);
            } catch (RuntimeException ex) {
                idempotencyService.release(user.id(), idemKey);
                throw ex;
            }

            List<Map<String, String>> history = loadHistory(conversationId, userMessage.getId());
            response.setHeader("X-Conversation-Id", String.valueOf(conversationId));
            response.setHeader("X-Message-Id", String.valueOf(userMessage.getId()));

            SseEmitter emitter = new SseEmitter(properties.getSseTimeoutSeconds() * 1000);
            final Long cid = conversationId;
            final String streamFingerprint = fingerprint;
            sseExecutor.execute(() -> runStream(emitter, requestId, user.id(), cid, message, history, idemKey,
                    streamFingerprint));
            return emitter;
        } catch (RuntimeException ex) {
            if (!slotReleased) {
                releaseStreamSlot(user.id());
            }
            throw ex;
        }
    }

    private void runStream(SseEmitter emitter, String requestId, Long userId, Long conversationId,
                           String userMessage, List<Map<String, String>> history, String idemKey,
                           String fingerprint) {
        long start = System.currentTimeMillis();
        StringBuilder content = new StringBuilder();
        AtomicInteger lastSeq = new AtomicInteger(0);
        AtomicReference<String> terminal = new AtomicReference<>();
        AtomicReference<String> finishReason = new AtomicReference<>("error");
        AtomicReference<String> doneData = new AtomicReference<>();
        AtomicReference<String> citationsJson = new AtomicReference<>();
        AtomicReference<String> productCardsJson = new AtomicReference<>();
        AtomicReference<String> handoffJson = new AtomicReference<>();
        AtomicReference<Integer> promptTokens = new AtomicReference<>(0);
        AtomicReference<Integer> completionTokens = new AtomicReference<>(0);

        try {
            aiServiceClient.streamChat(requestId, String.valueOf(conversationId), userId, userMessage, history,
                    event -> handleAiEvent(emitter, event, content, lastSeq, terminal, finishReason, doneData,
                            citationsJson, productCardsJson, handoffJson, promptTokens, completionTokens));
            if (terminal.get() == null) {
                terminal.set("error");
                sendError(emitter, lastSeq.get() + 1, ErrorCode.AI_SERVICE_UNAVAILABLE,
                        "AI 服务未返回终止事件", requestId);
            }
        } catch (AiStreamException ex) {
            log.warn("ai stream failed requestId={} code={} message={}", requestId, ex.errorCode(), ex.getMessage());
            if (terminal.get() == null) {
                terminal.set("error");
                sendError(emitter, lastSeq.get() + 1, ex.errorCode(), ex.getMessage(), requestId);
            }
        } catch (Exception ex) {
            log.error("unexpected stream error requestId={}", requestId, ex);
            if (terminal.get() == null) {
                terminal.set("error");
                sendError(emitter, lastSeq.get() + 1, ErrorCode.INTERNAL_ERROR,
                        ErrorCode.INTERNAL_ERROR.defaultMessage(), requestId);
            }
        }

        int latencyMs = (int) Math.max(0, System.currentTimeMillis() - start);
        String finalReason = finishReason.get();
        try {
            Message assistant = persistAssistantMessage(conversationId, userId, content.toString(), requestId,
                    finalReason, citationsJson.get(), productCardsJson.get(), handoffJson.get(), promptTokens.get(),
                    completionTokens.get(), latencyMs);
            touchConversation(conversationId);
            if ("handoff".equals(finalReason)) {
                markConversationHandoff(conversationId, requestId, handoffJson.get());
            }

            if ("done".equals(terminal.get())) {
                ObjectNode done = (ObjectNode) objectMapper.readTree(doneData.get());
                done.put("conversationId", String.valueOf(conversationId));
                done.put("messageId", String.valueOf(assistant.getId()));
                done.put("finishReason", finalReason);
                done.put("latencyMs", latencyMs);
                String doneJson = objectMapper.writeValueAsString(done);
                int seq = done.has("seq") ? done.get("seq").asInt() : lastSeq.get() + 1;
                send(emitter, new AiEvent(String.valueOf(seq), "done", doneJson));
                idempotencyService.complete(userId, idemKey,
                        new IdempotencyService.IdemRecord(fingerprint, "DONE", String.valueOf(conversationId),
                                String.valueOf(assistant.getId()), content.toString(), finalReason, promptTokens.get(),
                                completionTokens.get(), latencyMs, citationsJson.get(), productCardsJson.get(),
                                handoffJson.get()));
            } else {
                idempotencyService.release(userId, idemKey);
            }
            emitter.complete();
            log.info("chat stream finished requestId={} userId={} conversationId={} messageId={} finishReason={} "
                    + "latencyMs={}", requestId, userId, conversationId, assistant.getId(), finalReason, latencyMs);
        } catch (Exception ex) {
            log.error("finish stream failed requestId={}", requestId, ex);
            try {
                idempotencyService.release(userId, idemKey);
            } catch (Exception releaseEx) {
                log.warn("release idempotency failed requestId={}", requestId, releaseEx);
            }
            sendError(emitter, lastSeq.get() + 1, ErrorCode.INTERNAL_ERROR,
                    ErrorCode.INTERNAL_ERROR.defaultMessage(), requestId);
            try {
                emitter.complete();
            } catch (Exception ignored) {
                // 连接可能已断开
            }
        } finally {
            releaseStreamSlot(userId);
        }
    }

    private void handleAiEvent(SseEmitter emitter, AiEvent event, StringBuilder content, AtomicInteger lastSeq,
                               AtomicReference<String> terminal, AtomicReference<String> finishReason,
                               AtomicReference<String> doneData, AtomicReference<String> citationsJson,
                               AtomicReference<String> productCardsJson, AtomicReference<String> handoffJson,
                               AtomicReference<Integer> promptTokens, AtomicReference<Integer> completionTokens) {
        try {
            JsonNode node = objectMapper.readTree(event.data());
            int seq = node.path("seq").asInt(0);
            if (seq > lastSeq.get()) {
                lastSeq.set(seq);
            }
            switch (event.event()) {
                case "token" -> {
                    content.append(node.path("delta").asText(""));
                    send(emitter, event);
                }
                case "citation" -> {
                    if (node.has("citations")) {
                        citationsJson.set(objectMapper.writeValueAsString(node.get("citations")));
                    }
                    send(emitter, event);
                }
                case "product_card" -> {
                    if (node.has("products")) {
                        productCardsJson.set(objectMapper.writeValueAsString(node.get("products")));
                    }
                    send(emitter, event);
                }
                case "tool_status" -> send(emitter, event);
                case "handoff" -> {
                    handoffJson.set(objectMapper.writeValueAsString(node));
                    send(emitter, event);
                }
                case "done" -> {
                    terminal.set("done");
                    JsonNode usage = node.path("usage");
                    promptTokens.set(usage.path("promptTokens").asInt(0));
                    completionTokens.set(usage.path("completionTokens").asInt(0));
                    finishReason.set(node.path("finishReason").asText("completed"));
                    doneData.set(event.data());
                }
                case "error" -> {
                    terminal.set("error");
                    finishReason.set("error");
                    send(emitter, event);
                }
                default -> log.debug("ignore unknown ai event: {}", event.event());
            }
        } catch (Exception ex) {
            log.warn("failed to handle ai event {}: {}", event.event(), ex.getMessage());
        }
    }

    private void replay(SseEmitter emitter, IdempotencyService.IdemRecord record) {
        int seq = 1;
        try {
            if (StringUtils.hasText(record.citationsJson())) {
                ObjectNode node = objectMapper.createObjectNode();
                node.put("seq", seq++);
                node.set("citations", objectMapper.readTree(record.citationsJson()));
                send(emitter, new AiEvent(String.valueOf(seq - 1), "citation", node.toString()));
            }
            if (StringUtils.hasText(record.handoffJson())) {
                JsonNode handoff = objectMapper.readTree(record.handoffJson());
                ObjectNode node = (handoff instanceof ObjectNode objectNode) ? objectNode.deepCopy()
                        : objectMapper.createObjectNode();
                node.put("seq", seq++);
                send(emitter, new AiEvent(String.valueOf(seq - 1), "handoff", node.toString()));
            }
            if (StringUtils.hasText(record.content())) {
                ObjectNode node = objectMapper.createObjectNode();
                node.put("seq", seq++);
                node.put("delta", record.content());
                send(emitter, new AiEvent(String.valueOf(seq - 1), "token", node.toString()));
            }
            if (StringUtils.hasText(record.productCardsJson())) {
                ObjectNode node = objectMapper.createObjectNode();
                node.put("seq", seq++);
                node.set("products", objectMapper.readTree(record.productCardsJson()));
                send(emitter, new AiEvent(String.valueOf(seq - 1), "product_card", node.toString()));
            }
            ObjectNode done = objectMapper.createObjectNode();
            done.put("seq", seq);
            done.put("conversationId", record.conversationId());
            done.put("messageId", record.messageId());
            done.put("finishReason", StringUtils.hasText(record.finishReason()) ? record.finishReason() : "completed");
            ObjectNode usage = done.putObject("usage");
            usage.put("promptTokens", record.promptTokens() == null ? 0 : record.promptTokens());
            usage.put("completionTokens", record.completionTokens() == null ? 0 : record.completionTokens());
            usage.put("totalTokens", (record.promptTokens() == null ? 0 : record.promptTokens())
                    + (record.completionTokens() == null ? 0 : record.completionTokens()));
            done.put("latencyMs", record.latencyMs() == null ? 0 : record.latencyMs());
            send(emitter, new AiEvent(String.valueOf(seq), "done", done.toString()));
            emitter.complete();
        } catch (Exception ex) {
            log.warn("replay failed: {}", ex.getMessage());
            try {
                emitter.complete();
            } catch (Exception ignored) {
                // 忽略
            }
        }
    }

    private void send(SseEmitter emitter, AiEvent event) {
        try {
            SseEmitter.SseEventBuilder builder = SseEmitter.event().name(event.event()).data(event.data());
            if (event.id() != null) {
                try {
                    builder.id(event.id());
                } catch (Exception ignored) {
                    // id 仅用于 SSE 重连去重
                }
            }
            emitter.send(builder);
        } catch (IOException | IllegalStateException ex) {
            log.debug("sse send failed (client may be closed): {}", ex.getMessage());
        }
    }

    private void sendError(SseEmitter emitter, int seq, ErrorCode code, String message, String requestId) {
        ObjectNode node = objectMapper.createObjectNode();
        node.put("seq", seq);
        node.put("code", code.name());
        node.put("message", StringUtils.hasText(message) ? message : code.defaultMessage());
        node.put("requestId", requestId);
        node.put("retryable", code.retryable());
        send(emitter, new AiEvent(String.valueOf(seq), "error", node.toString()));
    }

    private Long resolveConversation(Long userId, String conversationIdParam, String message) {
        if (StringUtils.hasText(conversationIdParam)) {
            long conversationId;
            try {
                conversationId = Long.parseLong(conversationIdParam.trim());
            } catch (NumberFormatException ex) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "conversationId 非法");
            }
            Conversation conversation = conversationMapper.selectOne(new LambdaQueryWrapper<Conversation>()
                    .eq(Conversation::getId, conversationId)
                    .eq(Conversation::getUserId, userId)
                    .eq(Conversation::getStatus, 1));
            if (conversation == null) {
                throw new ApiException(ErrorCode.NOT_FOUND, "会话不存在");
            }
            return conversation.getId();
        }
        Conversation conversation = new Conversation();
        conversation.setUserId(userId);
        conversation.setTitle(message.length() > 30 ? message.substring(0, 30) : message);
        conversation.setStatus(1);
        LocalDateTime now = LocalDateTime.now();
        conversation.setLastMessageAt(now);
        conversation.setCreatedAt(now);
        conversation.setUpdatedAt(now);
        conversationMapper.insert(conversation);
        return conversation.getId();
    }

    private Message persistUserMessage(Long conversationId, Long userId, String message, String clientMessageId,
                                       String requestId) {
        Message existing = messageMapper.selectOne(new LambdaQueryWrapper<Message>()
                .eq(Message::getConversationId, conversationId)
                .eq(Message::getClientMessageId, clientMessageId)
                .last("LIMIT 1"));
        if (existing != null) {
            return existing;
        }
        Message messageEntity = new Message();
        messageEntity.setConversationId(conversationId);
        messageEntity.setUserId(userId);
        messageEntity.setRole("user");
        messageEntity.setContent(message);
        messageEntity.setClientMessageId(clientMessageId);
        messageEntity.setRequestId(requestId);
        messageEntity.setCreatedAt(LocalDateTime.now());
        try {
            messageMapper.insert(messageEntity);
            return messageEntity;
        } catch (DuplicateKeyException ex) {
            Message raced = messageMapper.selectOne(new LambdaQueryWrapper<Message>()
                    .eq(Message::getConversationId, conversationId)
                    .eq(Message::getClientMessageId, clientMessageId)
                    .last("LIMIT 1"));
            if (raced != null) {
                return raced;
            }
            throw ex;
        }
    }

    private List<Map<String, String>> loadHistory(Long conversationId, Long beforeMessageId) {
        int maxTurns = Math.max(1, properties.getHistoryMaxTurns());
        int fetchLimit = maxTurns * 4;
        List<Message> messages = new ArrayList<>(messageMapper.selectList(new LambdaQueryWrapper<Message>()
                .eq(Message::getConversationId, conversationId)
                .lt(Message::getId, beforeMessageId)
                .in(Message::getRole, List.of("user", "assistant"))
                .ne(Message::getContent, "")
                .orderByDesc(Message::getId)
                .last("LIMIT " + fetchLimit)));
        Collections.reverse(messages);
        List<Map<String, String>> history = new ArrayList<>();
        for (Message message : messages) {
            if (message.getContent() == null || message.getContent().isBlank()) {
                continue;
            }
            // 失败轮次（空回复/error）不作为上下文，避免污染后续对话与重试
            if ("error".equals(message.getFinishReason())) {
                continue;
            }
            history.add(Map.of("role", message.getRole(), "content", message.getContent()));
        }
        return trimHistory(history, maxTurns, properties.getHistoryTokenBudget(),
                properties.getHistoryMaxCharsPerMessage());
    }

    /**
     * P5 上下文记忆裁剪：按轮分组（user 开头），保留最近 maxTurns 轮，单条限长，
     * 并按字符近似 token 预算从最早轮次丢弃（至少保留最新一轮）。
     */
    static List<Map<String, String>> trimHistory(List<Map<String, String>> history, int maxTurns,
                                                 int tokenBudget, int maxCharsPerMessage) {
        List<Map<String, String>> cleaned = new ArrayList<>();
        int itemLimit = Math.max(1, maxCharsPerMessage);
        for (Map<String, String> turn : history) {
            if (turn == null) {
                continue;
            }
            String role = turn.get("role");
            String content = turn.get("content");
            if ((!"user".equals(role) && !"assistant".equals(role)) || content == null || content.isBlank()) {
                continue;
            }
            String limited = content.length() > itemLimit ? content.substring(0, itemLimit) : content;
            Map<String, String> item = new LinkedHashMap<>();
            item.put("role", role);
            item.put("content", limited);
            cleaned.add(item);
        }
        List<List<Map<String, String>>> turns = new ArrayList<>();
        for (Map<String, String> item : cleaned) {
            if ("user".equals(item.get("role")) || turns.isEmpty()) {
                turns.add(new ArrayList<>(List.of(item)));
            } else {
                turns.get(turns.size() - 1).add(item);
            }
        }
        int keepTurns = Math.max(1, maxTurns);
        if (turns.size() > keepTurns) {
            turns = new ArrayList<>(turns.subList(turns.size() - keepTurns, turns.size()));
        }
        List<List<Map<String, String>>> kept = new ArrayList<>();
        int used = 0;
        for (int i = turns.size() - 1; i >= 0; i--) {
            List<Map<String, String>> turn = turns.get(i);
            int cost = 0;
            for (Map<String, String> item : turn) {
                cost += Math.max(1, item.get("content").length());
            }
            if (!kept.isEmpty() && tokenBudget > 0 && used + cost > tokenBudget) {
                break;
            }
            kept.add(turn);
            used += cost;
        }
        Collections.reverse(kept);
        List<Map<String, String>> result = new ArrayList<>();
        for (List<Map<String, String>> turn : kept) {
            result.addAll(turn);
        }
        return result;
    }

    private Message persistAssistantMessage(Long conversationId, Long userId, String content, String requestId,
                                            String finishReason, String citationsJson, String productCardsJson,
                                            String handoffJson, int promptTokens, int completionTokens, int latencyMs) {
        Message assistant = new Message();
        assistant.setConversationId(conversationId);
        assistant.setUserId(userId);
        assistant.setRole("assistant");
        assistant.setContent(content == null ? "" : content);
        assistant.setRequestId(requestId);
        assistant.setFinishReason(finishReason);
        assistant.setCitationsJson(citationsJson);
        assistant.setProductCardsJson(productCardsJson);
        assistant.setHandoffJson(handoffJson);
        assistant.setPromptTokens(promptTokens);
        assistant.setCompletionTokens(completionTokens);
        assistant.setLatencyMs(latencyMs);
        assistant.setCreatedAt(LocalDateTime.now());
        messageMapper.insert(assistant);
        return assistant;
    }

    private void touchConversation(Long conversationId) {
        LocalDateTime now = LocalDateTime.now();
        Conversation update = new Conversation();
        update.setId(conversationId);
        update.setLastMessageAt(now);
        update.setUpdatedAt(now);
        conversationMapper.updateById(update);
    }

    record HandoffMeta(String reasonCode, String reason) {
    }

    static HandoffMeta parseHandoffMeta(String handoffJson, ObjectMapper objectMapper) {
        if (!StringUtils.hasText(handoffJson)) {
            return new HandoffMeta("unknown", "转人工");
        }
        try {
            JsonNode node = objectMapper.readTree(handoffJson);
            String reasonCode = node.path("reasonCode").asText("");
            String reason = node.path("reason").asText("");
            if (!StringUtils.hasText(reasonCode)) {
                reasonCode = "unknown";
            }
            if (!StringUtils.hasText(reason)) {
                reason = "转人工";
            }
            return new HandoffMeta(reasonCode, reason);
        } catch (Exception ex) {
            return new HandoffMeta("unknown", "转人工");
        }
    }

    /** P7：记录会话转人工标记（原因码:原因），不接真实人工坐席系统。 */
    private void markConversationHandoff(Long conversationId, String requestId, String handoffJson) {
        HandoffMeta meta = parseHandoffMeta(handoffJson, objectMapper);
        String reason = meta.reasonCode() + ":" + meta.reason();
        if (reason.length() > 255) {
            reason = reason.substring(0, 255);
        }
        try {
            conversationMapper.update(null, new LambdaUpdateWrapper<Conversation>()
                    .eq(Conversation::getId, conversationId)
                    .set(Conversation::getHandoffStatus, "REQUESTED")
                    .set(Conversation::getHandoffReason, reason)
                    .set(Conversation::getHandoffAt, LocalDateTime.now()));
            log.info("conversation handoff recorded conversationId={} requestId={} reasonCode={}",
                    conversationId, requestId, meta.reasonCode());
        } catch (Exception ex) {
            log.warn("record conversation handoff failed conversationId={} requestId={}: {}",
                    conversationId, requestId, ex.getMessage());
        }
    }

    /** 每用户每分钟请求数限制（Redis 滑动窗口，fail-fast 返回 429）。 */
    private void checkRateLimit(Long userId, String requestId) {
        int limit = properties.getRateLimitPerUserPerMinute();
        if (limit <= 0) {
            return;
        }
        String key = "rate:chat:" + userId;
        long now = System.currentTimeMillis();
        long windowStart = now - 60_000L;
        redisTemplate.opsForZSet().removeRangeByScore(key, 0, windowStart);
        Long count = redisTemplate.opsForZSet().zCard(key);
        if (count != null && count >= limit) {
            throw new ApiException(ErrorCode.RATE_LIMITED, "请求过于频繁，请稍后重试",
                    Map.of("reason", "RATE_LIMIT_PER_MINUTE", "limit", limit));
        }
        redisTemplate.opsForZSet().add(key, requestId + ":" + now, now);
        redisTemplate.expire(key, Duration.ofSeconds(120));
    }

    private void acquireStreamSlot(Long userId, String requestId) {
        String key = "stream:active:" + userId;
        Boolean acquired = redisTemplate.opsForValue().setIfAbsent(key, requestId,
                Duration.ofSeconds(properties.getSseTimeoutSeconds() + 5));
        if (!Boolean.TRUE.equals(acquired)) {
            throw new ApiException(ErrorCode.RATE_LIMITED, "已有进行中的对话，请等待当前回复完成",
                    Map.of("reason", "CONCURRENT_STREAM_LIMIT"));
        }
    }

    private void releaseStreamSlot(Long userId) {
        try {
            redisTemplate.delete("stream:active:" + userId);
        } catch (Exception ex) {
            log.warn("release stream slot failed userId={}: {}", userId, ex.getMessage());
        }
    }
}
