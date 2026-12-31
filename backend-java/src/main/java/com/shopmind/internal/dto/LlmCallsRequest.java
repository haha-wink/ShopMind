package com.shopmind.internal.dto;

import java.util.List;

public record LlmCallsRequest(List<LlmCallItem> items) {
}
