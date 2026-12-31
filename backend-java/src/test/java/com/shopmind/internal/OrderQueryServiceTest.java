package com.shopmind.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.domain.entity.OrderEntity;
import com.shopmind.domain.mapper.LogisticsTraceMapper;
import com.shopmind.domain.mapper.OrderItemMapper;
import com.shopmind.domain.mapper.OrderMapper;
import com.shopmind.internal.dto.OrderView;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class OrderQueryServiceTest {

    private OrderMapper orderMapper;
    private OrderItemMapper orderItemMapper;
    private LogisticsTraceMapper logisticsTraceMapper;
    private OrderQueryService service;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, OrderEntity.class);
    }

    @BeforeEach
    void setUp() {
        orderMapper = mock(OrderMapper.class);
        orderItemMapper = mock(OrderItemMapper.class);
        logisticsTraceMapper = mock(LogisticsTraceMapper.class);
        service = new OrderQueryService(orderMapper, orderItemMapper, logisticsTraceMapper);
    }

    @Test
    void listOrdersByTrackingNoReturnsOwnedOrder() {
        OrderEntity order = new OrderEntity();
        order.setId(5002L);
        order.setOrderNo("SM202612290002");
        order.setUserId(1L);
        order.setStatus("SHIPPED");
        order.setTotalAmount(new BigDecimal("328.00"));
        order.setPayAmount(new BigDecimal("328.00"));
        order.setCarrier("中通快递");
        order.setTrackingNo("ZT9876543210");
        order.setCreatedAt(LocalDateTime.of(2026, 12, 29, 9, 10));
        when(orderMapper.selectList(any())).thenReturn(List.of(order));
        when(orderItemMapper.selectList(any())).thenReturn(List.of());

        List<OrderView> result = service.listOrders(1L, null, "ZT9876543210", 5);

        assertEquals(1, result.size());
        assertEquals("SM202612290002", result.get(0).orderNo());
        assertEquals("ZT9876543210", result.get(0).trackingNo());
        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaQueryWrapper<OrderEntity>> captor = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(orderMapper).selectList(captor.capture());
        String sql = captor.getValue().getSqlSegment();
        assertTrue(sql.contains("tracking_no"), "应带 tracking_no 条件: " + sql);
        assertTrue(sql.contains("user_id"), "应带 user_id 归属条件: " + sql);
    }

    @Test
    void listOrdersByUnknownTrackingNoReturnsNotFound() {
        when(orderMapper.selectList(any())).thenReturn(List.of());
        ApiException ex = assertThrows(ApiException.class,
                () -> service.listOrders(1L, null, "ZT0000000000", 5));
        assertEquals(ErrorCode.NOT_FOUND, ex.errorCode());
        assertEquals("未查到该订单", ex.getMessage());
    }

    @Test
    void listOrdersWithoutFiltersReturnsRecentOrdersEvenIfEmpty() {
        when(orderMapper.selectList(any())).thenReturn(List.of());
        assertTrue(service.listOrders(1L, null, null, 5).isEmpty());
    }

    @Test
    void countOrdersWithTrackingNoUsesOwnershipAndTrackingFilter() {
        when(orderMapper.selectCount(any())).thenReturn(1L);

        assertEquals(1L, service.countOrders(1L, null, "ZT9876543210"));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<LambdaQueryWrapper<OrderEntity>> captor = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(orderMapper).selectCount(captor.capture());
        String sql = captor.getValue().getSqlSegment();
        assertTrue(sql.contains("tracking_no"), "应带 tracking_no 条件: " + sql);
        assertTrue(sql.contains("user_id"), "应带 user_id 归属条件: " + sql);
    }

    @Test
    void detailOfOtherUsersOrderReturnsNotFound() {
        when(orderMapper.selectOne(any())).thenReturn(null);
        ApiException ex = assertThrows(ApiException.class,
                () -> service.detail("SM202612290002", 2L));
        assertEquals(ErrorCode.NOT_FOUND, ex.errorCode());
        assertEquals("未查到该订单", ex.getMessage());
    }
}
