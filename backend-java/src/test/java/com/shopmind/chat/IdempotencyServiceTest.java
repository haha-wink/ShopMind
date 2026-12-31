package com.shopmind.chat;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.lenient;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

@ExtendWith(MockitoExtension.class)
class IdempotencyServiceTest {

    @Mock
    private StringRedisTemplate redisTemplate;

    @Mock
    private ValueOperations<String, String> valueOperations;

    private final ObjectMapper objectMapper = new ObjectMapper();
    private IdempotencyService service;

    @BeforeEach
    void setUp() {
        lenient().when(redisTemplate.opsForValue()).thenReturn(valueOperations);
        service = new IdempotencyService(redisTemplate, objectMapper);
    }

    @Test
    void reserveNewWhenKeyAbsent() {
        when(valueOperations.setIfAbsent(eq("idem:1:k1"), anyString(), any(Duration.class))).thenReturn(true);
        IdempotencyService.Reservation reservation = service.reserve(1L, "k1", "fp-1");
        assertEquals(IdempotencyService.Kind.NEW, reservation.kind());
        assertNull(reservation.record());
    }

    @Test
    void conflictingFingerprintIsRejected() throws Exception {
        when(valueOperations.setIfAbsent(eq("idem:1:k1"), anyString(), any(Duration.class))).thenReturn(false);
        IdempotencyService.IdemRecord existing = new IdempotencyService.IdemRecord("fp-other", "PROCESSING", null,
                null, null, null, null, null, null, null, null, null);
        when(valueOperations.get("idem:1:k1")).thenReturn(objectMapper.writeValueAsString(existing));
        IdempotencyService.Reservation reservation = service.reserve(1L, "k1", "fp-1");
        assertEquals(IdempotencyService.Kind.CONFLICT, reservation.kind());
    }

    @Test
    void processingRecordReturnsInProgress() throws Exception {
        when(valueOperations.setIfAbsent(eq("idem:1:k1"), anyString(), any(Duration.class))).thenReturn(false);
        IdempotencyService.IdemRecord existing = new IdempotencyService.IdemRecord("fp-1", "PROCESSING", null, null,
                null, null, null, null, null, null, null, null);
        when(valueOperations.get("idem:1:k1")).thenReturn(objectMapper.writeValueAsString(existing));
        IdempotencyService.Reservation reservation = service.reserve(1L, "k1", "fp-1");
        assertEquals(IdempotencyService.Kind.IN_PROGRESS, reservation.kind());
    }

    @Test
    void doneRecordReturnsReplayPayload() throws Exception {
        when(valueOperations.setIfAbsent(eq("idem:1:k1"), anyString(), any(Duration.class))).thenReturn(false);
        IdempotencyService.IdemRecord existing = new IdempotencyService.IdemRecord("fp-1", "DONE", "1001", "90002",
                "你好", "completed", 12, 3, 1200, null, null, null);
        when(valueOperations.get("idem:1:k1")).thenReturn(objectMapper.writeValueAsString(existing));
        IdempotencyService.Reservation reservation = service.reserve(1L, "k1", "fp-1");
        assertEquals(IdempotencyService.Kind.REPLAY, reservation.kind());
        assertEquals("90002", reservation.record().messageId());
        assertEquals("你好", reservation.record().content());
    }

    @Test
    void completeWritesDoneRecordWithTtl() {
        IdempotencyService.IdemRecord done = new IdempotencyService.IdemRecord("fp-1", "DONE", "1001", "90002",
                "你好", "completed", 1, 2, 100, null, null, null);
        service.complete(1L, "k1", done);
        verify(valueOperations).set(eq("idem:1:k1"), anyString(), any(Duration.class));
    }

    @Test
    void fingerprintIsStableAndSensitiveToInputs() {
        String fp = service.fingerprint(1L, null, "c1", "hello");
        assertEquals(fp, service.fingerprint(1L, null, "c1", "hello"));
        assertNotEquals(fp, service.fingerprint(1L, null, "c1", "hello2"));
        assertNotEquals(fp, service.fingerprint(2L, null, "c1", "hello"));
        assertNotEquals(fp, service.fingerprint(1L, "1001", "c1", "hello"));
    }
}
