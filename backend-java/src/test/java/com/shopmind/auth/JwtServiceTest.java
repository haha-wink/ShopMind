package com.shopmind.auth;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.shopmind.config.ShopMindProperties;
import io.jsonwebtoken.ExpiredJwtException;
import io.jsonwebtoken.JwtException;
import org.junit.jupiter.api.Test;

class JwtServiceTest {

    private JwtService newService(String secret, long expireMinutes) {
        ShopMindProperties properties = new ShopMindProperties();
        properties.setJwtSecret(secret);
        properties.setJwtExpireMinutes(expireMinutes);
        return new JwtService(properties);
    }

    @Test
    void generateAndParse() {
        JwtService jwtService = newService("0123456789abcdef0123456789abcdef", 120);
        String token = jwtService.generate(1L, "demo");
        AuthUser user = jwtService.parse(token);
        assertEquals(1L, user.id());
        assertEquals("demo", user.username());
        assertEquals(7200L, jwtService.expireSeconds());
    }

    @Test
    void tamperedTokenIsRejected() {
        JwtService jwtService = newService("0123456789abcdef0123456789abcdef", 120);
        String token = jwtService.generate(1L, "demo");
        String tampered = token.substring(0, token.length() - 2) + "xx";
        assertThrows(JwtException.class, () -> jwtService.parse(tampered));
    }

    @Test
    void expiredTokenIsRejectedWithExpiredException() throws InterruptedException {
        JwtService jwtService = newService("0123456789abcdef0123456789abcdef", 0);
        String token = jwtService.generate(1L, "demo");
        Thread.sleep(1100);
        assertThrows(ExpiredJwtException.class, () -> jwtService.parse(token));
    }

    @Test
    void shortSecretIsRejectedAtStartup() {
        assertThrows(IllegalStateException.class, () -> newService("too-short", 120));
    }
}
