package com.shopmind.internal.dto;

public record OrderItemView(String productName, String skuName, int quantity, String unitPrice) {
}
