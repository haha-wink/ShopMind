package com.shopmind.common;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.Locale;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * 内部接口 HMAC-SHA256 签名：
 * signature = hex(HMAC_SHA256(secret, timestamp + "\n" + requestId + "\n" + rawBody))
 * 与 docs/api/java-python-protocol.md §1.3 一致。
 */
public final class InternalAuthSigner {

    private static final String ALGORITHM = "HmacSHA256";

    private InternalAuthSigner() {
    }

    public static String sign(String secret, String timestamp, String requestId, byte[] rawBody) {
        try {
            Mac mac = Mac.getInstance(ALGORITHM);
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), ALGORITHM));
            mac.update((timestamp + "\n" + requestId + "\n").getBytes(StandardCharsets.UTF_8));
            if (rawBody != null && rawBody.length > 0) {
                mac.update(rawBody);
            }
            return HexFormat.of().formatHex(mac.doFinal());
        } catch (GeneralSecurityException ex) {
            throw new IllegalStateException("HMAC-SHA256 unavailable", ex);
        }
    }

    public static boolean verify(String secret, String timestamp, String requestId, byte[] rawBody, String signature) {
        if (secret == null || secret.isBlank() || timestamp == null || requestId == null
                || signature == null || signature.isBlank()) {
            return false;
        }
        String expected = sign(secret, timestamp, requestId, rawBody);
        byte[] expectedBytes = expected.getBytes(StandardCharsets.US_ASCII);
        byte[] actualBytes = signature.trim().toLowerCase(Locale.ROOT).getBytes(StandardCharsets.US_ASCII);
        return MessageDigest.isEqual(expectedBytes, actualBytes);
    }
}
