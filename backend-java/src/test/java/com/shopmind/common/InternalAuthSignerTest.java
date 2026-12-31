package com.shopmind.common;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;

class InternalAuthSignerTest {

    private static final String SECRET = "shopmind-dev-hmac-secret-change-me";

    @Test
    void signIsDeterministicAndVerifies() {
        byte[] body = "{\"requestId\":\"r1\"}".getBytes(StandardCharsets.UTF_8);
        String signature = InternalAuthSigner.sign(SECRET, "1700000000000", "req-1", body);
        assertEquals(64, signature.length());
        assertEquals(signature, InternalAuthSigner.sign(SECRET, "1700000000000", "req-1", body));
        assertTrue(InternalAuthSigner.verify(SECRET, "1700000000000", "req-1", body, signature));
        assertTrue(InternalAuthSigner.verify(SECRET, "1700000000000", "req-1", body, signature.toUpperCase()));
    }

    @Test
    void tamperedBodyOrHeadersFailVerification() {
        byte[] body = "{\"a\":1}".getBytes(StandardCharsets.UTF_8);
        String signature = InternalAuthSigner.sign(SECRET, "1700000000000", "req-1", body);
        assertFalse(InternalAuthSigner.verify(SECRET, "1700000000000", "req-1",
                "{\"a\":2}".getBytes(StandardCharsets.UTF_8), signature));
        assertFalse(InternalAuthSigner.verify(SECRET, "1700000000001", "req-1", body, signature));
        assertFalse(InternalAuthSigner.verify(SECRET, "1700000000000", "req-2", body, signature));
        assertFalse(InternalAuthSigner.verify("other-secret", "1700000000000", "req-1", body, signature));
        assertFalse(InternalAuthSigner.verify(SECRET, "1700000000000", "req-1", body, null));
    }

    @Test
    void emptyBodyIsSupportedForGetRequests() {
        String signature = InternalAuthSigner.sign(SECRET, "1700000000000", "req-get", new byte[0]);
        assertTrue(InternalAuthSigner.verify(SECRET, "1700000000000", "req-get", null, signature));
    }
}
