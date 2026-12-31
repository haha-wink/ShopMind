package com.shopmind.internal.dto;

import java.util.List;

public record ProductView(String productId, String productNo, String name, String category, String brand,
                          String description, String minPrice, String maxPrice, String mainImageUrl,
                          boolean inStock, List<SkuView> skus) {
}
