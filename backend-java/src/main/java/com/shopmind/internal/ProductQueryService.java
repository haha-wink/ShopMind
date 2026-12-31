package com.shopmind.internal;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.TimeUtils;
import com.shopmind.domain.entity.Inventory;
import com.shopmind.domain.entity.Product;
import com.shopmind.domain.entity.Sku;
import com.shopmind.domain.mapper.InventoryMapper;
import com.shopmind.domain.mapper.ProductMapper;
import com.shopmind.domain.mapper.SkuMapper;
import com.shopmind.internal.dto.ProductView;
import com.shopmind.internal.dto.SkuView;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;

@Service
public class ProductQueryService {

    private static final int LOW_STOCK_THRESHOLD = 10;

    private final ProductMapper productMapper;
    private final SkuMapper skuMapper;
    private final InventoryMapper inventoryMapper;

    public ProductQueryService(ProductMapper productMapper, SkuMapper skuMapper, InventoryMapper inventoryMapper) {
        this.productMapper = productMapper;
        this.skuMapper = skuMapper;
        this.inventoryMapper = inventoryMapper;
    }

    public List<ProductView> search(String keyword, Integer limit) {
        return search(keyword, null, limit);
    }

    public List<ProductView> search(String keyword, String category, Integer limit) {
        String kw = keyword == null ? "" : keyword.trim();
        if (kw.length() > 50) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "keyword 长度不能超过 50");
        }
        String cat = category == null ? "" : category.trim();
        if (cat.length() > 64) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "category 长度不能超过 64");
        }
        int size = normalizeLimit(limit);
        LambdaQueryWrapper<Product> wrapper = new LambdaQueryWrapper<Product>().eq(Product::getStatus, 1);
        if (!kw.isEmpty()) {
            wrapper.and(w -> w.like(Product::getName, kw).or().like(Product::getCategory, kw).or()
                    .like(Product::getBrand, kw).or().like(Product::getDescription, kw));
        }
        if (!cat.isEmpty()) {
            wrapper.like(Product::getCategory, cat);
        }
        wrapper.orderByAsc(Product::getId).last("LIMIT " + size);
        List<Product> products = productMapper.selectList(wrapper);
        return buildViews(products, false);
    }

    public List<String> categories() {
        List<Product> products = productMapper.selectList(new LambdaQueryWrapper<Product>()
                .select(Product::getCategory)
                .eq(Product::getStatus, 1)
                .orderByAsc(Product::getCategory));
        return products.stream()
                .map(Product::getCategory)
                .filter(category -> category != null && !category.isBlank())
                .distinct()
                .toList();
    }

    public List<ProductView> listAll() {
        List<Product> products = productMapper.selectList(new LambdaQueryWrapper<Product>()
                .eq(Product::getStatus, 1)
                .orderByAsc(Product::getCategory)
                .orderByAsc(Product::getId));
        return buildViews(products, true);
    }

    public ProductView detail(Long productId) {
        Product product = productMapper.selectById(productId);
        if (product == null || !Integer.valueOf(1).equals(product.getStatus())) {
            throw new ApiException(ErrorCode.NOT_FOUND, "商品不存在");
        }
        return buildViews(List.of(product), true).get(0);
    }

    private List<ProductView> buildViews(List<Product> products, boolean withDescription) {
        if (products.isEmpty()) {
            return List.of();
        }
        List<Long> productIds = products.stream().map(Product::getId).toList();
        List<Sku> skus = skuMapper.selectList(new LambdaQueryWrapper<Sku>()
                .in(Sku::getProductId, productIds)
                .eq(Sku::getStatus, 1)
                .orderByAsc(Sku::getId));
        Map<Long, Inventory> inventoryBySku = new HashMap<>();
        if (!skus.isEmpty()) {
            List<Long> skuIds = skus.stream().map(Sku::getId).toList();
            for (Inventory inventory : inventoryMapper.selectList(
                    new LambdaQueryWrapper<Inventory>().in(Inventory::getSkuId, skuIds))) {
                inventoryBySku.put(inventory.getSkuId(), inventory);
            }
        }
        Map<Long, List<Sku>> skusByProduct = skus.stream().collect(Collectors.groupingBy(Sku::getProductId));

        List<ProductView> views = new ArrayList<>();
        for (Product product : products) {
            List<Sku> productSkus = skusByProduct.getOrDefault(product.getId(), List.of());
            List<SkuView> skuViews = new ArrayList<>();
            BigDecimal min = null;
            BigDecimal max = null;
            boolean inStock = false;
            for (Sku sku : productSkus) {
                int available = Optional.ofNullable(inventoryBySku.get(sku.getId()))
                        .map(Inventory::getAvailableStock).orElse(0);
                if (available > 0) {
                    inStock = true;
                }
                min = min == null || sku.getPrice().compareTo(min) < 0 ? sku.getPrice() : min;
                max = max == null || sku.getPrice().compareTo(max) > 0 ? sku.getPrice() : max;
                skuViews.add(new SkuView(String.valueOf(sku.getId()), sku.getSkuNo(), sku.getName(),
                        TimeUtils.money(sku.getPrice()), available, stockStatus(available)));
            }
            views.add(new ProductView(String.valueOf(product.getId()), product.getProductNo(), product.getName(),
                    product.getCategory(), product.getBrand(), withDescription ? product.getDescription() : null,
                    TimeUtils.money(min), TimeUtils.money(max), product.getMainImageUrl(), inStock, skuViews));
        }
        return views;
    }

    private static String stockStatus(int available) {
        if (available <= 0) {
            return "OUT_OF_STOCK";
        }
        if (available <= LOW_STOCK_THRESHOLD) {
            return "LOW_STOCK";
        }
        return "IN_STOCK";
    }

    private static int normalizeLimit(Integer limit) {
        if (limit == null) {
            return 5;
        }
        if (limit < 1 || limit > 10) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "limit 取值范围 1-10");
        }
        return limit;
    }
}
