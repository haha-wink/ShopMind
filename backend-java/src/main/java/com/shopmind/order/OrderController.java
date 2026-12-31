package com.shopmind.order;

import com.shopmind.common.ApiResponse;
import com.shopmind.common.SecurityUtils;
import com.shopmind.internal.OrderQueryService;
import com.shopmind.internal.dto.OrderDetailView;
import java.util.LinkedHashMap;
import java.util.Map;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/orders")
public class OrderController {

    private final OrderQueryService orderQueryService;

    public OrderController(OrderQueryService orderQueryService) {
        this.orderQueryService = orderQueryService;
    }

    @GetMapping("/{orderNo}")
    public ApiResponse<Map<String, Object>> detail(@PathVariable String orderNo) {
        Long userId = SecurityUtils.currentUser().id();
        OrderDetailView detail = orderQueryService.detail(orderNo, userId);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("order", detail.order());
        data.put("logisticsSummary", detail.logisticsSummary());
        data.put("logistics", orderQueryService.logistics(orderNo, userId));
        return ApiResponse.ok(data);
    }
}
