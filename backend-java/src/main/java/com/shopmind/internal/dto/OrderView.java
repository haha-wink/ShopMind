package com.shopmind.internal.dto;

import java.util.List;

public record OrderView(String orderId, String orderNo, String status, String totalAmount, String payAmount,
                        String carrier, String trackingNo, String createdAt, String paidAt, String shippedAt,
                        List<OrderItemView> items) {
}
