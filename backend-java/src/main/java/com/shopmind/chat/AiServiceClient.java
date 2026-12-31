package com.shopmind.chat;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.InternalAuthSigner;
import com.shopmind.config.ShopMindProperties;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.ConnectException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * 调用 Python AI 服务的内部流式接口（同构 SSE），并做内部 HMAC 签名。
 */
@Component
public class AiServiceClient {

    private static final Logger log = LoggerFactory.getLogger(AiServiceClient.class);

    @FunctionalInterface
    public interface EventConsumer {
        void onEvent(AiEvent event);
    }

    private final ShopMindProperties properties;
    private final ObjectMapper objectMapper;
    private final HttpClient httpClient;

    public AiServiceClient(ShopMindProperties properties, ObjectMapper objectMapper) {
        this.properties = properties;
        this.objectMapper = objectMapper;
        this.httpClient = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(2))
                .version(HttpClient.Version.HTTP_1_1)
                .build();
    }

    public void streamChat(String requestId, String conversationId, Long userId, String message,
                           List<Map<String, String>> history, EventConsumer consumer) {
        String baseUrl = properties.getAiServiceBaseUrl().replaceAll("/+$", "");
        String url = baseUrl + "/internal/v1/agent/stream";

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("requestId", requestId);
        body.put("conversationId", conversationId);
        body.put("userId", String.valueOf(userId));
        body.put("message", message);
        body.put("history", history);
        body.put("options", Map.of(
                "replyMaxChars", properties.getReplyMaxChars(),
                "maxSteps", properties.getAgentMaxSteps(),
                "degradeOnToolError", true));
        byte[] rawBody;
        try {
            rawBody = objectMapper.writeValueAsBytes(body);
        } catch (JsonProcessingException ex) {
            throw new AiStreamException(ErrorCode.INTERNAL_ERROR, "构造 AI 请求失败");
        }

        String timestamp = String.valueOf(System.currentTimeMillis());
        String signature = InternalAuthSigner.sign(properties.getInternalHmacSecret(), timestamp, requestId, rawBody);
        HttpRequest request = HttpRequest.newBuilder(URI.create(url))
                .timeout(Duration.ofSeconds(properties.getSseTimeoutSeconds()))
                .header("Content-Type", "application/json")
                .header("Accept", "text/event-stream")
                .header("X-Internal-Token", properties.getInternalApiToken())
                .header("X-Request-Id", requestId)
                .header("X-Timestamp", timestamp)
                .header("X-Signature", signature)
                .POST(HttpRequest.BodyPublishers.ofByteArray(rawBody))
                .build();

        HttpResponse<InputStream> response;
        try {
            response = httpClient.send(request, HttpResponse.BodyHandlers.ofInputStream());
        } catch (HttpTimeoutException ex) {
            throw new AiStreamException(ErrorCode.AI_SERVICE_TIMEOUT, "AI 服务连接超时");
        } catch (ConnectException ex) {
            throw new AiStreamException(ErrorCode.AI_SERVICE_UNAVAILABLE, "AI 服务不可用");
        } catch (IOException ex) {
            throw new AiStreamException(ErrorCode.AI_SERVICE_UNAVAILABLE, "AI 服务调用失败");
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new AiStreamException(ErrorCode.INTERNAL_ERROR, "AI 服务调用被中断");
        }

        if (response.statusCode() != 200) {
            String errorBody = readAll(response.body());
            log.warn("ai service returned {} requestId={} body={}", response.statusCode(), requestId, errorBody);
            ErrorCode code = switch (response.statusCode()) {
                case 504 -> ErrorCode.AI_SERVICE_TIMEOUT;
                case 429 -> ErrorCode.LLM_QUOTA_EXCEEDED;
                case 400 -> ErrorCode.VALIDATION_FAILED;
                default -> ErrorCode.AI_SERVICE_UNAVAILABLE;
            };
            throw new AiStreamException(code, code.defaultMessage());
        }

        try (BufferedReader reader = new BufferedReader(
                new InputStreamReader(response.body(), StandardCharsets.UTF_8))) {
            String line;
            String event = null;
            String id = null;
            StringBuilder data = new StringBuilder();
            while ((line = reader.readLine()) != null) {
                if (line.isEmpty()) {
                    dispatch(id, event, data, consumer);
                    event = null;
                    id = null;
                    data.setLength(0);
                    continue;
                }
                if (line.startsWith(":")) {
                    continue;
                }
                if (line.startsWith("event:")) {
                    event = line.substring(6).trim();
                } else if (line.startsWith("id:")) {
                    id = line.substring(3).trim();
                } else if (line.startsWith("data:")) {
                    if (data.length() > 0) {
                        data.append('\n');
                    }
                    data.append(line.substring(5).trim());
                }
            }
            dispatch(id, event, data, consumer);
        } catch (IOException ex) {
            throw new AiStreamException(ErrorCode.AI_SERVICE_TIMEOUT, "AI 服务流中断");
        }
    }

    private static void dispatch(String id, String event, StringBuilder data, EventConsumer consumer) {
        if (event == null && data.length() == 0) {
            return;
        }
        consumer.onEvent(new AiEvent(id, event == null ? "message" : event, data.toString()));
    }

    private static String readAll(InputStream input) {
        try (input) {
            return new String(input.readAllBytes(), StandardCharsets.UTF_8);
        } catch (IOException ex) {
            return "";
        }
    }
}
