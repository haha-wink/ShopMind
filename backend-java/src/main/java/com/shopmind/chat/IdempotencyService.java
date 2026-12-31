package com.shopmind.chat;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HexFormat;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;

/**
 * 流式聊天的幂等控制：idem:{userId}:{key} → PROCESSING / DONE 记录，TTL 24h。
 */
@Service
public class IdempotencyService {

    private static final Logger log = LoggerFactory.getLogger(IdempotencyService.class);
    private static final Duration TTL = Duration.ofHours(24);

    public enum Kind { NEW, REPLAY, IN_PROGRESS, CONFLICT }

    public record IdemRecord(String fingerprint, String status, String conversationId, String messageId,
                             String content, String finishReason, Integer promptTokens, Integer completionTokens,
                             Integer latencyMs, String citationsJson, String productCardsJson, String handoffJson) {
    }

    public record Reservation(Kind kind, IdemRecord record) {
    }

    private final StringRedisTemplate redisTemplate;
    private final ObjectMapper objectMapper;

    public IdempotencyService(StringRedisTemplate redisTemplate, ObjectMapper objectMapper) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
    }

    public String fingerprint(Long userId, String conversationId, String clientMessageId, String message) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            String raw = userId + "|" + (conversationId == null ? "" : conversationId.trim()) + "|"
                    + clientMessageId + "|" + message;
            return HexFormat.of().formatHex(digest.digest(raw.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException ex) {
            throw new IllegalStateException(ex);
        }
    }

    public Reservation reserve(Long userId, String key, String fingerprint) {
        String redisKey = redisKey(userId, key);
        IdemRecord processing = new IdemRecord(fingerprint, "PROCESSING", null, null, null, null, null, null,
                null, null, null, null);
        Boolean acquired = redisTemplate.opsForValue().setIfAbsent(redisKey, toJson(processing), TTL);
        if (Boolean.TRUE.equals(acquired)) {
            return new Reservation(Kind.NEW, null);
        }
        String existing = redisTemplate.opsForValue().get(redisKey);
        if (existing == null) {
            return new Reservation(Kind.IN_PROGRESS, null);
        }
        IdemRecord record = fromJson(existing);
        if (record == null) {
            return new Reservation(Kind.IN_PROGRESS, null);
        }
        if (record.fingerprint() == null || !record.fingerprint().equals(fingerprint)) {
            return new Reservation(Kind.CONFLICT, null);
        }
        if ("DONE".equals(record.status())) {
            return new Reservation(Kind.REPLAY, record);
        }
        return new Reservation(Kind.IN_PROGRESS, null);
    }

    public void complete(Long userId, String key, IdemRecord record) {
        redisTemplate.opsForValue().set(redisKey(userId, key), toJson(record), TTL);
    }

    public void release(Long userId, String key) {
        redisTemplate.delete(redisKey(userId, key));
    }

    private String toJson(IdemRecord record) {
        try {
            return objectMapper.writeValueAsString(record);
        } catch (Exception ex) {
            throw new IllegalStateException("序列化幂等记录失败", ex);
        }
    }

    private IdemRecord fromJson(String json) {
        try {
            return objectMapper.readValue(json, IdemRecord.class);
        } catch (Exception ex) {
            log.warn("幂等记录解析失败: {}", ex.getMessage());
            return null;
        }
    }

    private static String redisKey(Long userId, String key) {
        return "idem:" + userId + ":" + key;
    }
}
