package com.shopmind.internal;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.TimeUtils;
import com.shopmind.domain.entity.LogisticsTrace;
import com.shopmind.domain.entity.OrderEntity;
import com.shopmind.domain.entity.OrderItem;
import com.shopmind.domain.mapper.LogisticsTraceMapper;
import com.shopmind.domain.mapper.OrderItemMapper;
import com.shopmind.domain.mapper.OrderMapper;
import com.shopmind.internal.dto.LogisticsSummary;
import com.shopmind.internal.dto.LogisticsTraceView;
import com.shopmind.internal.dto.LogisticsView;
import com.shopmind.internal.dto.OrderDetailView;
import com.shopmind.internal.dto.OrderItemView;
import com.shopmind.internal.dto.OrderView;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

@Service
public class OrderQueryService {

    private final OrderMapper orderMapper;
    private final OrderItemMapper orderItemMapper;
    private final LogisticsTraceMapper logisticsTraceMapper;

    public OrderQueryService(OrderMapper orderMapper, OrderItemMapper orderItemMapper,
                             LogisticsTraceMapper logisticsTraceMapper) {
        this.orderMapper = orderMapper;
        this.orderItemMapper = orderItemMapper;
        this.logisticsTraceMapper = logisticsTraceMapper;
    }

    public List<OrderView> listOrders(Long userId, String orderNo, String trackingNo, Integer limit) {
        int size = normalizeLimit(limit);
        boolean byOrderNo = StringUtils.hasText(orderNo);
        boolean byTrackingNo = StringUtils.hasText(trackingNo);
        LambdaQueryWrapper<OrderEntity> wrapper = new LambdaQueryWrapper<OrderEntity>()
                .eq(OrderEntity::getUserId, userId);
        if (byOrderNo) {
            wrapper.eq(OrderEntity::getOrderNo, orderNo.trim());
        }
        if (byTrackingNo) {
            wrapper.eq(OrderEntity::getTrackingNo, trackingNo.trim());
        }
        wrapper.orderByDesc(OrderEntity::getCreatedAt).orderByDesc(OrderEntity::getId).last("LIMIT " + size);
        List<OrderEntity> orders = orderMapper.selectList(wrapper);
        if ((byOrderNo || byTrackingNo) && orders.isEmpty()) {
            throw new ApiException(ErrorCode.NOT_FOUND, "未查到该订单");
        }
        return toViews(orders);
    }

    public long countOrders(Long userId, String orderNo, String trackingNo) {
        LambdaQueryWrapper<OrderEntity> wrapper = new LambdaQueryWrapper<OrderEntity>()
                .eq(OrderEntity::getUserId, userId);
        if (StringUtils.hasText(orderNo)) {
            wrapper.eq(OrderEntity::getOrderNo, orderNo.trim());
        }
        if (StringUtils.hasText(trackingNo)) {
            wrapper.eq(OrderEntity::getTrackingNo, trackingNo.trim());
        }
        Long count = orderMapper.selectCount(wrapper);
        return count == null ? 0 : count;
    }

    public OrderDetailView detail(String orderNo, Long userId) {
        OrderEntity order = requireOwnedOrder(orderNo, userId);
        List<OrderItemView> items = itemViews(order.getId());
        OrderView orderView = toView(order, items);

        LogisticsTrace latest = latestTrace(orderNo);
        LogisticsSummary summary = null;
        if (StringUtils.hasText(order.getCarrier()) || latest != null) {
            summary = new LogisticsSummary(order.getCarrier(), order.getTrackingNo(),
                    latest == null ? null : toTraceView(latest), latest == null ? null : latest.getStatus());
        }
        return new OrderDetailView(orderView, summary);
    }

    public LogisticsView logistics(String orderNo, Long userId) {
        OrderEntity order = requireOwnedOrder(orderNo, userId);
        List<LogisticsTraceView> traces = logisticsTraceMapper.selectList(new LambdaQueryWrapper<LogisticsTrace>()
                        .eq(LogisticsTrace::getOrderNo, order.getOrderNo())
                        .orderByDesc(LogisticsTrace::getTraceTime)
                        .orderByDesc(LogisticsTrace::getId)
                        .last("LIMIT 20"))
                .stream().map(OrderQueryService::toTraceView).toList();
        return new LogisticsView(order.getOrderNo(), order.getStatus(), order.getCarrier(), order.getTrackingNo(), traces);
    }

    private OrderEntity requireOwnedOrder(String orderNo, Long userId) {
        OrderEntity order = orderMapper.selectOne(new LambdaQueryWrapper<OrderEntity>()
                .eq(OrderEntity::getOrderNo, orderNo)
                .eq(OrderEntity::getUserId, userId));
        if (order == null) {
            throw new ApiException(ErrorCode.NOT_FOUND, "未查到该订单");
        }
        return order;
    }

    private LogisticsTrace latestTrace(String orderNo) {
        List<LogisticsTrace> list = logisticsTraceMapper.selectList(new LambdaQueryWrapper<LogisticsTrace>()
                .eq(LogisticsTrace::getOrderNo, orderNo)
                .orderByDesc(LogisticsTrace::getTraceTime)
                .orderByDesc(LogisticsTrace::getId)
                .last("LIMIT 1"));
        return list.isEmpty() ? null : list.get(0);
    }

    private List<OrderView> toViews(List<OrderEntity> orders) {
        if (orders.isEmpty()) {
            return List.of();
        }
        List<Long> orderIds = orders.stream().map(OrderEntity::getId).toList();
        Map<Long, List<OrderItem>> itemsByOrder = orderItemMapper.selectList(new LambdaQueryWrapper<OrderItem>()
                        .in(OrderItem::getOrderId, orderIds)
                        .orderByAsc(OrderItem::getId))
                .stream().collect(Collectors.groupingBy(OrderItem::getOrderId));
        return orders.stream()
                .map(order -> toView(order, toItemViews(itemsByOrder.getOrDefault(order.getId(), List.of()))))
                .toList();
    }

    private OrderView toView(OrderEntity order, List<OrderItemView> items) {
        return new OrderView(String.valueOf(order.getId()), order.getOrderNo(), order.getStatus(),
                TimeUtils.money(order.getTotalAmount()), TimeUtils.money(order.getPayAmount()),
                order.getCarrier(), order.getTrackingNo(), TimeUtils.iso(order.getCreatedAt()),
                TimeUtils.iso(order.getPaidAt()), TimeUtils.iso(order.getShippedAt()), items);
    }

    private List<OrderItemView> itemViews(Long orderId) {
        List<OrderItem> items = orderItemMapper.selectList(new LambdaQueryWrapper<OrderItem>()
                .eq(OrderItem::getOrderId, orderId).orderByAsc(OrderItem::getId));
        return toItemViews(items);
    }

    private static List<OrderItemView> toItemViews(List<OrderItem> items) {
        return items.stream().map(item -> new OrderItemView(item.getProductName(), item.getSkuName(),
                        item.getQuantity() == null ? 0 : item.getQuantity(), TimeUtils.money(item.getUnitPrice())))
                .toList();
    }

    private static LogisticsTraceView toTraceView(LogisticsTrace trace) {
        return new LogisticsTraceView(TimeUtils.iso(trace.getTraceTime()), trace.getStatus(),
                trace.getDescription(), trace.getLocation());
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
