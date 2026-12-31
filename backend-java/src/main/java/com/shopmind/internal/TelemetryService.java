package com.shopmind.internal;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.domain.entity.LlmCallLog;
import com.shopmind.domain.entity.ToolCallLog;
import com.shopmind.domain.mapper.LlmCallLogMapper;
import com.shopmind.domain.mapper.ToolCallLogMapper;
import com.shopmind.internal.dto.LlmCallItem;
import com.shopmind.internal.dto.LlmCallsRequest;
import com.shopmind.internal.dto.ToolCallItem;
import com.shopmind.internal.dto.ToolCallsRequest;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

@Service
public class TelemetryService {

    private static final int MAX_BATCH = 50;
    private static final Set<String> CALL_TYPES = Set.of("chat", "embedding", "rerank");
    private static final ZoneOffset SHANGHAI = ZoneOffset.ofHours(8);

    private final LlmCallLogMapper llmCallLogMapper;
    private final ToolCallLogMapper toolCallLogMapper;
    private final ObjectMapper objectMapper;

    public TelemetryService(LlmCallLogMapper llmCallLogMapper, ToolCallLogMapper toolCallLogMapper,
                            ObjectMapper objectMapper) {
        this.llmCallLogMapper = llmCallLogMapper;
        this.toolCallLogMapper = toolCallLogMapper;
        this.objectMapper = objectMapper;
    }

    public int saveLlmCalls(LlmCallsRequest request) {
        List<LlmCallItem> items = requireItems(request == null ? null : request.items());
        for (LlmCallItem item : items) {
            if (item == null || !StringUtils.hasText(item.requestId()) || !StringUtils.hasText(item.model())
                    || !StringUtils.hasText(item.provider()) || !StringUtils.hasText(item.status())) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "requestId/provider/model/status 不能为空");
            }
            if (!CALL_TYPES.contains(item.callType())) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "callType 需为 chat/embedding/rerank");
            }
            if (!Set.of("SUCCESS", "FAILED").contains(item.status())) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "status 需为 SUCCESS/FAILED");
            }
            LlmCallLog log = new LlmCallLog();
            log.setRequestId(item.requestId());
            log.setConversationId(parseLong(item.conversationId(), "conversationId"));
            log.setUserId(parseLong(item.userId(), "userId"));
            log.setCallType(item.callType());
            log.setProvider(item.provider());
            log.setModel(item.model());
            log.setPromptTokens(zero(item.promptTokens()));
            log.setCompletionTokens(zero(item.completionTokens()));
            log.setTotalTokens(zero(item.totalTokens()));
            log.setLatencyMs(zero(item.latencyMs()));
            log.setStatus(item.status());
            log.setErrorCode(item.errorCode());
            log.setCreatedAt(parseTime(item.createdAt()));
            llmCallLogMapper.insert(log);
        }
        return items.size();
    }

    public int saveToolCalls(ToolCallsRequest request) {
        List<ToolCallItem> items = requireItems(request == null ? null : request.items());
        for (ToolCallItem item : items) {
            if (item == null || !StringUtils.hasText(item.requestId()) || !StringUtils.hasText(item.toolName())
                    || !StringUtils.hasText(item.status())) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "requestId/toolName/status 不能为空");
            }
            if (!Set.of("SUCCESS", "FAILED").contains(item.status())) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "status 需为 SUCCESS/FAILED");
            }
            ToolCallLog log = new ToolCallLog();
            log.setRequestId(item.requestId());
            log.setConversationId(parseLong(item.conversationId(), "conversationId"));
            log.setUserId(parseLong(item.userId(), "userId"));
            log.setToolName(item.toolName());
            log.setArgsJson(toJson(item.argsJson()));
            String summary = item.resultSummary() == null ? "" : item.resultSummary();
            log.setResultSummary(summary.length() > 512 ? summary.substring(0, 512) : summary);
            log.setStatus(item.status());
            log.setErrorCode(item.errorCode());
            log.setLatencyMs(zero(item.latencyMs()));
            log.setCreatedAt(parseTime(item.createdAt()));
            toolCallLogMapper.insert(log);
        }
        return items.size();
    }

    private static <T> List<T> requireItems(List<T> items) {
        if (items == null || items.isEmpty()) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "items 不能为空");
        }
        if (items.size() > MAX_BATCH) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "单批最多 50 条");
        }
        return items;
    }

    private static int zero(Integer value) {
        return value == null ? 0 : value;
    }

    private static Long parseLong(String value, String field) {
        if (!StringUtils.hasText(value)) {
            return null;
        }
        try {
            return Long.valueOf(value.trim());
        } catch (NumberFormatException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, field + " 需为数字");
        }
    }

    private static LocalDateTime parseTime(String iso) {
        if (!StringUtils.hasText(iso)) {
            return LocalDateTime.now(SHANGHAI);
        }
        try {
            return OffsetDateTime.parse(iso.trim()).atZoneSameInstant(SHANGHAI).toLocalDateTime();
        } catch (DateTimeParseException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "createdAt 需为 ISO-8601 时间");
        }
    }

    private String toJson(Object value) {
        if (value == null) {
            return null;
        }
        try {
            return objectMapper.writeValueAsString(value);
        } catch (JsonProcessingException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "argsJson 不是合法 JSON");
        }
    }
}
