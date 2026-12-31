package com.shopmind.internal.dto;

public record ActivityQuoteItem(String activityNo, String title, String type, String scope,
                                boolean eligible, String estimatedDiscount, String gapToThreshold,
                                String thresholdAmount, String endAt, String summary) {
}
