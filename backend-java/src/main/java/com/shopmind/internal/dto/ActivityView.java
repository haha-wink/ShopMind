package com.shopmind.internal.dto;

import java.util.List;

public record ActivityView(String activityId, String activityNo, String title, String type, String scope,
                           String status, String startAt, String endAt, int version, String source,
                           String sourceUrl, String description, List<String> productIds,
                           ActivityRuleView rule) {
}
