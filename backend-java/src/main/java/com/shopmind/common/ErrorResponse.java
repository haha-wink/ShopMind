package com.shopmind.common;

public record ErrorResponse(String code, String message, String requestId, boolean retryable, Object details) {

    public static ErrorResponse of(ErrorCode errorCode, String message, String requestId, Object details) {
        return new ErrorResponse(errorCode.name(), message, requestId, errorCode.retryable(), details);
    }
}
