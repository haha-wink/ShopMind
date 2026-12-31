package com.shopmind.catalog;

import com.shopmind.common.ApiException;
import com.shopmind.common.ApiResponse;
import com.shopmind.common.ErrorCode;
import com.shopmind.internal.ProductQueryService;
import com.shopmind.internal.dto.ProductView;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/products")
public class ProductController {

    private final ProductQueryService productQueryService;

    public ProductController(ProductQueryService productQueryService) {
        this.productQueryService = productQueryService;
    }

    @GetMapping
    public ApiResponse<Map<String, Object>> catalog() {
        List<ProductView> items = productQueryService.listAll();
        Map<String, List<ProductView>> grouped = new LinkedHashMap<>();
        for (ProductView item : items) {
            String category = item.category() == null || item.category().isBlank() ? "其他" : item.category();
            grouped.computeIfAbsent(category, key -> new ArrayList<>()).add(item);
        }
        List<Map<String, Object>> modules = new ArrayList<>();
        for (Map.Entry<String, List<ProductView>> entry : grouped.entrySet()) {
            Map<String, Object> module = new LinkedHashMap<>();
            module.put("category", entry.getKey());
            module.put("products", entry.getValue());
            modules.add(module);
        }
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("total", items.size());
        data.put("modules", modules);
        return ApiResponse.ok(data);
    }

    @GetMapping("/{productId}")
    public ApiResponse<ProductView> detail(@PathVariable String productId) {
        long id;
        try {
            id = Long.parseLong(productId);
        } catch (NumberFormatException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "productId 非法");
        }
        return ApiResponse.ok(productQueryService.detail(id));
    }
}
