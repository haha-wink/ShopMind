package com.shopmind.chat;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.shopmind.auth.AuthUser;
import com.shopmind.chat.dto.ConversationMessagesView;
import com.shopmind.chat.dto.ConversationView;
import com.shopmind.chat.dto.MessageView;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.TimeUtils;
import com.shopmind.config.ShopMindProperties;
import com.shopmind.domain.entity.Conversation;
import com.shopmind.domain.entity.Message;
import com.shopmind.domain.mapper.ConversationMapper;
import com.shopmind.domain.mapper.MessageMapper;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

@Service
public class ConversationQueryService {

    private final ConversationMapper conversationMapper;
    private final MessageMapper messageMapper;
    private final ObjectMapper objectMapper;
    private final ShopMindProperties properties;

    public ConversationQueryService(ConversationMapper conversationMapper, MessageMapper messageMapper,
                                    ObjectMapper objectMapper, ShopMindProperties properties) {
        this.conversationMapper = conversationMapper;
        this.messageMapper = messageMapper;
        this.objectMapper = objectMapper;
        this.properties = properties;
    }

    public Map<String, List<ConversationView>> list(AuthUser user, Integer limit) {
        return list(user, limit, null);
    }

    public Map<String, List<ConversationView>> list(AuthUser user, Integer limit, Long beforeId) {
        int size = normalize(limit, 20, 50);
        LambdaQueryWrapper<Conversation> query = new LambdaQueryWrapper<Conversation>()
                .eq(Conversation::getUserId, user.id())
                .eq(Conversation::getStatus, 1)
                .lt(beforeId != null, Conversation::getId, beforeId)
                .orderByDesc(Conversation::getUpdatedAt)
                .orderByDesc(Conversation::getId)
                .last("LIMIT " + size);
        LocalDateTime cutoff = retentionCutoff();
        if (cutoff != null) {
            query.ge(Conversation::getUpdatedAt, cutoff);
        }
        List<Conversation> conversations = conversationMapper.selectList(query);
        List<ConversationView> items = conversations.stream()
                .map(c -> new ConversationView(String.valueOf(c.getId()), c.getTitle(),
                        TimeUtils.iso(c.getLastMessageAt()), TimeUtils.iso(c.getCreatedAt())))
                .toList();
        return Map.of("items", items);
    }

    public ConversationMessagesView messages(Long conversationId, AuthUser user, Integer limit) {
        Conversation conversation = conversationMapper.selectOne(new LambdaQueryWrapper<Conversation>()
                .eq(Conversation::getId, conversationId)
                .eq(Conversation::getUserId, user.id()));
        if (conversation == null || isExpired(conversation)) {
            throw new ApiException(ErrorCode.NOT_FOUND, "会话不存在");
        }
        int size = normalize(limit, 100, 200);
        List<Message> messages = new ArrayList<>(messageMapper.selectList(new LambdaQueryWrapper<Message>()
                .eq(Message::getConversationId, conversationId)
                .orderByDesc(Message::getId)
                .last("LIMIT " + size)));
        Collections.reverse(messages);
        List<MessageView> items = messages.stream().map(this::toView).toList();
        return new ConversationMessagesView(String.valueOf(conversationId), items);
    }

    /** 对话记录保留截止时间：超过该时间的会话不再返回；保留天数 <= 0 时不过滤。 */
    private LocalDateTime retentionCutoff() {
        int days = properties.getConversationRetentionDays();
        return days > 0 ? LocalDateTime.now().minusDays(days) : null;
    }

    private boolean isExpired(Conversation conversation) {
        LocalDateTime cutoff = retentionCutoff();
        return cutoff != null && conversation.getUpdatedAt() != null
                && conversation.getUpdatedAt().isBefore(cutoff);
    }

    private MessageView toView(Message message) {
        return new MessageView(String.valueOf(message.getId()), message.getRole(), message.getContent(),
                message.getFinishReason(), parseJson(message.getCitationsJson()),
                parseJson(message.getProductCardsJson()), parseJson(message.getHandoffJson()),
                message.getPromptTokens() == null ? 0 : message.getPromptTokens(),
                message.getCompletionTokens() == null ? 0 : message.getCompletionTokens(),
                message.getLatencyMs() == null ? 0 : message.getLatencyMs(),
                TimeUtils.iso(message.getCreatedAt()));
    }

    private JsonNode parseJson(String raw) {
        if (!StringUtils.hasText(raw)) {
            return null;
        }
        try {
            return objectMapper.readTree(raw);
        } catch (Exception ex) {
            return null;
        }
    }

    private static int normalize(Integer value, int defaultValue, int max) {
        if (value == null) {
            return defaultValue;
        }
        if (value < 1 || value > max) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "limit 取值范围 1-" + max);
        }
        return value;
    }
}
