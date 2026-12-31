package com.shopmind.chat;

import com.shopmind.common.ErrorCode;

public class AiStreamException extends RuntimeException {

    private final ErrorCode errorCode;

    public AiStreamException(ErrorCode errorCode, String message) {
        super(message);
        this.errorCode = errorCode;
    }

    public ErrorCode errorCode() {
        return errorCode;
    }
}
