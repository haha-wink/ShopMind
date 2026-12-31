package com.shopmind.internal.dto;

import java.util.List;

public record LogisticsView(String orderNo, String orderStatus, String carrier, String trackingNo,
                            List<LogisticsTraceView> traces) {
}
