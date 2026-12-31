package com.shopmind.internal.dto;

public record ActivityRuleView(String ruleType, String thresholdAmount, String discountAmount,
                               String discountRate, String discountPrice, String maxDiscount,
                               String shippingFee, String category) {
}
