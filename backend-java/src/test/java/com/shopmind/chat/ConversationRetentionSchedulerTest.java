package com.shopmind.chat;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.shopmind.config.ShopMindProperties;
import com.shopmind.domain.entity.Conversation;
import com.shopmind.domain.mapper.ConversationMapper;
import com.shopmind.domain.mapper.MessageMapper;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

@ExtendWith(MockitoExtension.class)
class ConversationRetentionSchedulerTest {

    @Mock
    private ConversationMapper conversationMapper;

    @Mock
    private MessageMapper messageMapper;

    @Test
    void deletesExpiredConversationsAndMessages() {
        ShopMindProperties properties = new ShopMindProperties();
        ConversationRetentionScheduler scheduler =
                new ConversationRetentionScheduler(conversationMapper, messageMapper, properties);
        Conversation expired = new Conversation();
        expired.setId(10L);
        when(conversationMapper.selectList(any())).thenReturn(List.of(expired));
        when(messageMapper.delete(any())).thenReturn(2);
        when(conversationMapper.deleteBatchIds(any())).thenReturn(1);

        scheduler.purgeExpiredConversations();

        verify(messageMapper).delete(any());
        verify(conversationMapper).deleteBatchIds(List.of(10L));
    }

    @Test
    void skipsWhenRetentionDisabled() {
        ShopMindProperties properties = new ShopMindProperties();
        properties.setConversationRetentionDays(0);
        ConversationRetentionScheduler scheduler =
                new ConversationRetentionScheduler(conversationMapper, messageMapper, properties);

        scheduler.purgeExpiredConversations();

        verify(conversationMapper, never()).selectList(any());
        verify(messageMapper, never()).delete(any());
    }

    @Test
    void doesNothingWhenNoExpiredConversations() {
        ShopMindProperties properties = new ShopMindProperties();
        ConversationRetentionScheduler scheduler =
                new ConversationRetentionScheduler(conversationMapper, messageMapper, properties);
        when(conversationMapper.selectList(any())).thenReturn(List.of());

        scheduler.purgeExpiredConversations();

        verify(messageMapper, never()).delete(any());
        verify(conversationMapper, never()).deleteBatchIds(any());
    }
}
