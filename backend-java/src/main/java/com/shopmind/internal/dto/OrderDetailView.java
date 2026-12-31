package com.shopmind.internal.dto;

public record OrderDetailView(OrderView order, LogisticsSummary logisticsSummary) {
}
