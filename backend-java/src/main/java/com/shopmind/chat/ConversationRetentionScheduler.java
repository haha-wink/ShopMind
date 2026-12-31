package com.shopmind.chat;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.config.ShopMindProperties;
import com.shopmind.domain.entity.Conversation;
import com.shopmind.domain.entity.Message;
import com.shopmind.domain.mapper.ConversationMapper;
import com.shopmind.domain.mapper.MessageMapper;
import java.time.LocalDateTime;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** 对话记录保留 30 天：定时清理超过保留期的会话及其消息（分批执行，幂等）。 */
@Component
public class ConversationRetentionScheduler {

    private static final Logger log = LoggerFactory.getLogger(ConversationRetentionScheduler.class);
    private static final int BATCH_SIZE = 500;
    private static final int MAX_BATCHES = 20;

    private final ConversationMapper conversationMapper;
    private final MessageMapper messageMapper;
    private final ShopMindProperties properties;

    public ConversationRetentionScheduler(ConversationMapper conversationMapper, MessageMapper messageMapper,
                                          ShopMindProperties properties) {
        this.conversationMapper = conversationMapper;
        this.messageMapper = messageMapper;
        this.properties = properties;
    }

    @Scheduled(fixedDelayString = "${shopmind.conversation-cleanup-ms:3600000}",
            initialDelayString = "${shopmind.conversation-cleanup-initial-delay-ms:60000}")
    public void purgeExpiredConversations() {
        int days = properties.getConversationRetentionDays();
        if (days <= 0) {
            return;
        }
        LocalDateTime cutoff = LocalDateTime.now().minusDays(days);
        int deletedConversations = 0;
        int deletedMessages = 0;
        try {
            for (int i = 0; i < MAX_BATCHES; i++) {
                List<Conversation> expired = conversationMapper.selectList(
                        new LambdaQueryWrapper<Conversation>()
                                .lt(Conversation::getUpdatedAt, cutoff)
                                .orderByAsc(Conversation::getId)
                                .last("LIMIT " + BATCH_SIZE));
                if (expired.isEmpty()) {
                    break;
                }
                List<Long> ids = expired.stream().map(Conversation::getId).toList();
                deletedMessages += messageMapper.delete(new LambdaQueryWrapper<Message>()
                        .in(Message::getConversationId, ids));
                deletedConversations += conversationMapper.deleteBatchIds(ids);
                if (expired.size() < BATCH_SIZE) {
                    break;
                }
            }
            if (deletedConversations > 0 || deletedMessages > 0) {
                log.info("conversation retention cleanup done retentionDays={} deletedConversations={} deletedMessages={}",
                        days, deletedConversations, deletedMessages);
            }
        } catch (Exception ex) {
            log.warn("conversation retention cleanup failed retentionDays={} error={}", days, ex.getMessage());
        }
    }
}
