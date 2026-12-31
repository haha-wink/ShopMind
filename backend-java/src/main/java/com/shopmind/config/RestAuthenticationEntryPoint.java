package com.shopmind.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.shopmind.auth.JwtAuthFilter;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.ErrorResponse;
import com.shopmind.common.RequestIdFilter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.springframework.http.MediaType;
import org.springframework.security.core.AuthenticationException;
import org.springframework.security.web.AuthenticationEntryPoint;
import org.springframework.stereotype.Component;

@Component
public class RestAuthenticationEntryPoint implements AuthenticationEntryPoint {

    private final ObjectMapper objectMapper;

    public RestAuthenticationEntryPoint(ObjectMapper objectMapper) {
        this.objectMapper = objectMapper;
    }

    @Override
    public void commence(HttpServletRequest request, HttpServletResponse response,
                         AuthenticationException authException) throws IOException {
        Object attr = request.getAttribute(JwtAuthFilter.AUTH_ERROR_ATTR);
        ErrorCode code = attr instanceof ErrorCode errorCode ? errorCode : ErrorCode.AUTH_UNAUTHORIZED;
        ErrorResponse body = ErrorResponse.of(code, code.defaultMessage(), RequestIdFilter.current(), null);
        response.setStatus(code.httpStatus());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.getWriter().write(objectMapper.writeValueAsString(body));
    }
}
