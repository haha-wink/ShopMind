package com.shopmind.config;

import lombok.Getter;
import lombok.Setter;
import org.springframework.boot.context.properties.ConfigurationProperties;

@Getter
@Setter
@ConfigurationProperties(prefix = "shopmind")
public class ShopMindProperties {

    private String aiServiceBaseUrl = "http://localhost:8002";
    private String internalApiToken = "";
    private String internalHmacSecret = "";
    private String jwtSecret = "";
    private long jwtExpireMinutes = 120;
    private int rateLimitPerUserPerMinute = 20;
    private int maxConcurrentStreamsPerUser = 1;
    private long sseTimeoutSeconds = 120;
    private int replyMaxChars = 300;
    private int agentMaxSteps = 8;
    // P5 上下文记忆：最近 20 轮（user+assistant ≤40 条），单条限长 + 总预算裁剪
    private int historyMaxTurns = 20;
    private int historyTokenBudget = 6000;
    private int historyMaxCharsPerMessage = 2000;
    // 生产态前端构建产物目录（由 Java 同源静态托管）
    private String webDistDir = "frontend-web/dist";
    // 对话记录保留天数：超过后列表不可见并定时清理（<=0 表示不清理、不过滤）
    private int conversationRetentionDays = 30;
}
