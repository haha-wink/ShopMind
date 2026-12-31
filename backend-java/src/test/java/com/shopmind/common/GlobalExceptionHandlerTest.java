package com.shopmind.common;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

class GlobalExceptionHandlerTest {

    public record SampleRequest(@NotBlank(message = "name 不能为空") String name) {
    }

    @RestController
    static class SampleController {
        @GetMapping("/not-found")
        String notFound() {
            throw new ApiException(ErrorCode.NOT_FOUND, "会话不存在");
        }

        @GetMapping("/boom")
        String boom() {
            throw new IllegalStateException("db down");
        }

        @PostMapping("/validate")
        String validate(@Valid @RequestBody SampleRequest request) {
            return request.name();
        }
    }

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.standaloneSetup(new SampleController())
                .setControllerAdvice(new GlobalExceptionHandler())
                .addFilters(new RequestIdFilter())
                .build();
    }

    @Test
    void apiExceptionMapsToErrorEnvelope() throws Exception {
        mockMvc.perform(get("/not-found").header("X-Request-Id", "req-12345678"))
                .andExpect(status().isNotFound())
                .andExpect(header().string("X-Request-Id", "req-12345678"))
                .andExpect(jsonPath("$.code").value("NOT_FOUND"))
                .andExpect(jsonPath("$.message").value("会话不存在"))
                .andExpect(jsonPath("$.requestId").value("req-12345678"))
                .andExpect(jsonPath("$.retryable").value(false));
    }

    @Test
    void unexpectedExceptionIsMaskedAsInternalError() throws Exception {
        mockMvc.perform(get("/boom").header("X-Request-Id", "req-12345678"))
                .andExpect(status().isInternalServerError())
                .andExpect(jsonPath("$.code").value("INTERNAL_ERROR"))
                .andExpect(jsonPath("$.retryable").value(true))
                .andExpect(jsonPath("$.message").value(ErrorCode.INTERNAL_ERROR.defaultMessage()));
    }

    @Test
    void validationFailureReturnsDetails() throws Exception {
        mockMvc.perform(post("/validate")
                        .header("X-Request-Id", "req-12345678")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.details[0].field").value("name"));
    }

    @Test
    void missingRequestIdIsGeneratedAndReturned() throws Exception {
        mockMvc.perform(get("/not-found"))
                .andExpect(status().isNotFound())
                .andExpect(header().exists("X-Request-Id"))
                .andExpect(jsonPath("$.requestId").isNotEmpty());
    }
}
