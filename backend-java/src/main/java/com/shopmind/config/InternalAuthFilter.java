package com.shopmind.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.ErrorResponse;
import com.shopmind.common.InternalAuthSigner;
import com.shopmind.common.RequestIdFilter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * /internal/** 的内部鉴权：X-Internal-Token + X-Timestamp（±5 分钟）+ X-Request-Id + X-Signature（HMAC-SHA256）。
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE + 10)
public class InternalAuthFilter extends OncePerRequestFilter {

    private static final Logger log = LoggerFactory.getLogger(InternalAuthFilter.class);
    private static final long MAX_SKEW_MILLIS = 5 * 60 * 1000L;

    private final ShopMindProperties properties;
    private final ObjectMapper objectMapper;

    public InternalAuthFilter(ShopMindProperties properties, ObjectMapper objectMapper) {
        this.properties = properties;
        this.objectMapper = objectMapper;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String uri = request.getRequestURI();
        return !uri.startsWith("/internal/") || "OPTIONS".equalsIgnoreCase(request.getMethod());
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        byte[] rawBody = request.getInputStream().readAllBytes();
        String token = request.getHeader("X-Internal-Token");
        String timestamp = request.getHeader("X-Timestamp");
        String requestId = request.getHeader("X-Request-Id");
        String signature = request.getHeader("X-Signature");

        boolean ok = true;
        String reason = null;
        if (token == null || !MessageDigest.isEqual(token.getBytes(StandardCharsets.UTF_8),
                properties.getInternalApiToken().getBytes(StandardCharsets.UTF_8))) {
            ok = false;
            reason = "bad token";
        } else if (requestId == null || requestId.isBlank()) {
            ok = false;
            reason = "missing requestId";
        } else if (!withinSkew(timestamp)) {
            ok = false;
            reason = "bad timestamp";
        } else if (!InternalAuthSigner.verify(properties.getInternalHmacSecret(), timestamp, requestId, rawBody,
                signature)) {
            ok = false;
            reason = "bad signature";
        }

        if (!ok) {
            log.warn("internal auth rejected: {} uri={} requestId={}", reason, request.getRequestURI(),
                    RequestIdFilter.current());
            ErrorResponse body = ErrorResponse.of(ErrorCode.AUTH_UNAUTHORIZED, "内部接口鉴权失败",
                    RequestIdFilter.current(), null);
            response.setStatus(ErrorCode.AUTH_UNAUTHORIZED.httpStatus());
            response.setContentType(MediaType.APPLICATION_JSON_VALUE);
            response.setCharacterEncoding(StandardCharsets.UTF_8.name());
            response.getWriter().write(objectMapper.writeValueAsString(body));
            return;
        }

        chain.doFilter(new CachedBodyHttpServletRequest(request, rawBody), response);
    }

    private boolean withinSkew(String timestamp) {
        if (timestamp == null || timestamp.isBlank()) {
            return false;
        }
        try {
            long ts = Long.parseLong(timestamp.trim());
            return Math.abs(System.currentTimeMillis() - ts) <= MAX_SKEW_MILLIS;
        } catch (NumberFormatException ex) {
            return false;
        }
    }
}
