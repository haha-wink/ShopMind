package com.shopmind.internal;

import com.shopmind.common.ApiException;
import com.shopmind.common.ApiResponse;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.TimeUtils;
import com.shopmind.internal.dto.ActivityActiveView;
import com.shopmind.internal.dto.ActivityQuoteView;
import com.shopmind.internal.dto.ActivitySyncResult;
import com.shopmind.internal.dto.IndexedResult;
import com.shopmind.internal.dto.KbDocumentView;
import com.shopmind.internal.dto.LlmCallsRequest;
import com.shopmind.internal.dto.LogisticsView;
import com.shopmind.internal.dto.MarkIndexedRequest;
import com.shopmind.internal.dto.OrderDetailView;
import com.shopmind.internal.dto.OrderView;
import com.shopmind.internal.dto.ProductView;
import com.shopmind.internal.dto.ToolCallsRequest;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/internal/v1")
public class InternalToolController {

    private final ProductQueryService productQueryService;
    private final OrderQueryService orderQueryService;
    private final KbQueryService kbQueryService;
    private final TelemetryService telemetryService;
    private final ActivityQueryService activityQueryService;
    private final ActivitySyncService activitySyncService;

    public InternalToolController(ProductQueryService productQueryService, OrderQueryService orderQueryService,
                                  KbQueryService kbQueryService, TelemetryService telemetryService,
                                  ActivityQueryService activityQueryService,
                                  ActivitySyncService activitySyncService) {
        this.productQueryService = productQueryService;
        this.orderQueryService = orderQueryService;
        this.kbQueryService = kbQueryService;
        this.telemetryService = telemetryService;
        this.activityQueryService = activityQueryService;
        this.activitySyncService = activitySyncService;
    }

    @GetMapping("/tools/products/categories")
    public ApiResponse<Map<String, List<String>>> productCategories() {
        return ApiResponse.ok(Map.of("items", productQueryService.categories()));
    }

    @GetMapping("/tools/products/search")
    public ApiResponse<Map<String, List<ProductView>>> searchProducts(@RequestParam(required = false) String keyword,
                                                                      @RequestParam(required = false) String category,
                                                                      @RequestParam(required = false) Integer limit) {
        return ApiResponse.ok(Map.of("items", productQueryService.search(keyword, category, limit)));
    }

    @GetMapping("/tools/products/{productId}")
    public ApiResponse<ProductView> productDetail(@PathVariable String productId) {
        return ApiResponse.ok(productQueryService.detail(requireLong(productId, "productId")));
    }

    @GetMapping("/tools/orders")
    public ApiResponse<Map<String, Object>> listOrders(@RequestParam String userId,
                                                       @RequestParam(required = false) String orderNo,
                                                       @RequestParam(required = false) String trackingNo,
                                                       @RequestParam(required = false) Integer limit) {
        Long uid = requireLong(userId, "userId");
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("items", orderQueryService.listOrders(uid, orderNo, trackingNo, limit));
        data.put("total", orderQueryService.countOrders(uid, orderNo, trackingNo));
        return ApiResponse.ok(data);
    }

    @GetMapping("/tools/orders/{orderNo}")
    public ApiResponse<OrderDetailView> orderDetail(@PathVariable String orderNo, @RequestParam String userId) {
        return ApiResponse.ok(orderQueryService.detail(orderNo, requireLong(userId, "userId")));
    }

    @GetMapping("/tools/orders/{orderNo}/logistics")
    public ApiResponse<LogisticsView> logistics(@PathVariable String orderNo, @RequestParam String userId) {
        return ApiResponse.ok(orderQueryService.logistics(orderNo, requireLong(userId, "userId")));
    }

    @GetMapping("/tools/activities/active")
    public ApiResponse<ActivityActiveView> activeActivities(@RequestParam(required = false) String productId,
                                                            @RequestParam(required = false) Boolean includeEnded) {
        return ApiResponse.ok(activityQueryService.active(optionalLong(productId, "productId"),
                Boolean.TRUE.equals(includeEnded)));
    }

    @GetMapping("/tools/activities/quote")
    public ApiResponse<ActivityQuoteView> quoteActivity(@RequestParam String amount,
                                                        @RequestParam(required = false) String productId) {
        return ApiResponse.ok(activityQueryService.quote(amount, optionalLong(productId, "productId")));
    }

    @PostMapping("/activities/sync")
    public ApiResponse<ActivitySyncResult> syncActivities() {
        return ApiResponse.ok(activitySyncService.syncLocal());
    }

    @PostMapping("/activities/expire")
    public ApiResponse<Map<String, Object>> expireActivities() {
        int expired = activityQueryService.expireOverdue();
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("expired", expired);
        data.put("serverTime", TimeUtils.iso(ActivityQueryService.shanghaiNow()));
        return ApiResponse.ok(data);
    }

    @PostMapping("/telemetry/llm-calls")
    public ApiResponse<Map<String, Integer>> saveLlmCalls(@RequestBody LlmCallsRequest request) {
        return ApiResponse.ok(Map.of("accepted", telemetryService.saveLlmCalls(request)));
    }

    @PostMapping("/telemetry/tool-calls")
    public ApiResponse<Map<String, Integer>> saveToolCalls(@RequestBody ToolCallsRequest request) {
        return ApiResponse.ok(Map.of("accepted", telemetryService.saveToolCalls(request)));
    }

    @GetMapping("/kb/documents")
    public ApiResponse<Map<String, List<KbDocumentView>>> kbDocuments(@RequestParam(required = false) String status,
                                                                      @RequestParam(required = false) String updatedSince) {
        return ApiResponse.ok(Map.of("items", kbQueryService.list(status, updatedSince)));
    }

    @PostMapping("/kb/documents/{docNo}/chunks-indexed")
    public ApiResponse<IndexedResult> markIndexed(@PathVariable String docNo,
                                                  @RequestBody MarkIndexedRequest request) {
        return ApiResponse.ok(kbQueryService.markIndexed(docNo, request));
    }

    private static Long requireLong(String value, String field) {
        if (value == null || value.isBlank()) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, field + " 不能为空");
        }
        try {
            return Long.valueOf(value.trim());
        } catch (NumberFormatException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, field + " 需为数字");
        }
    }

    private static Long optionalLong(String value, String field) {
        if (value == null || value.isBlank()) {
            return null;
        }
        return requireLong(value, field);
    }
}
