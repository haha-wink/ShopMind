package com.shopmind.internal.dto;

public record SkuView(String skuId, String skuNo, String name, String price, int availableStock, String stockStatus) {
}
