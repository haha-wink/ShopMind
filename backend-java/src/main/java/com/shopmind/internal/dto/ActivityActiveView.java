package com.shopmind.internal.dto;

import java.util.List;

public record ActivityActiveView(String serverTime, List<ActivityView> items, List<ActivityView> recentEnded) {
}
