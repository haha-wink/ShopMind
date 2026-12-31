package com.shopmind.internal.dto;

public record LogisticsSummary(String carrier, String trackingNo, LogisticsTraceView latestTrace, String latestStatus) {
}
