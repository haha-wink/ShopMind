package com.shopmind.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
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
import com.shopmind.domain.entity.Activity;
import com.shopmind.domain.entity.ActivityProduct;
import com.shopmind.domain.entity.ActivityRule;
import com.shopmind.domain.entity.KbDocument;
import com.shopmind.domain.mapper.ActivityMapper;
import com.shopmind.domain.mapper.ActivityProductMapper;
import com.shopmind.domain.mapper.ActivityRuleMapper;
import com.shopmind.domain.mapper.KbDocumentMapper;
import com.shopmind.internal.dto.ActivityActiveView;
import com.shopmind.internal.dto.ActivityQuoteView;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class ActivityQueryServiceTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 12, 30, 12, 0);

    private ActivityMapper activityMapper;
    private ActivityRuleMapper ruleMapper;
    private ActivityProductMapper productMapper;
    private KbDocumentMapper kbDocumentMapper;
    private ActivityQueryService service;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, Activity.class);
        TableInfoHelper.initTableInfo(assistant, ActivityRule.class);
        TableInfoHelper.initTableInfo(assistant, ActivityProduct.class);
        TableInfoHelper.initTableInfo(assistant, KbDocument.class);
    }

    @BeforeEach
    void setUp() {
        activityMapper = mock(ActivityMapper.class);
        ruleMapper = mock(ActivityRuleMapper.class);
        productMapper = mock(ActivityProductMapper.class);
        kbDocumentMapper = mock(KbDocumentMapper.class);
        service = new ActivityQueryService(activityMapper, ruleMapper, productMapper, kbDocumentMapper,
                () -> NOW, 0);
    }

    private static Activity activity(long id, String no, String type, String scope, String status,
                                     LocalDateTime start, LocalDateTime end) {
        Activity a = new Activity();
        a.setId(id);
        a.setActivityNo(no);
        a.setTitle(no + "活动");
        a.setType(type);
        a.setScope(scope);
        a.setStatus(status);
        a.setStartAt(start);
        a.setEndAt(end);
        a.setVersion(1);
        a.setSource("MARKDOWN");
        a.setSourceUrl("content/activities/" + no + ".md");
        a.setDescription(no + " 规则说明");
        return a;
    }

    private static ActivityRule rule(long activityId, String type, String threshold, String discount,
                                     String rate, String maxDiscount, String shippingFee) {
        ActivityRule r = new ActivityRule();
        r.setActivityId(activityId);
        r.setRuleType(type);
        r.setThresholdAmount(threshold == null ? null : new BigDecimal(threshold));
        r.setDiscountAmount(discount == null ? null : new BigDecimal(discount));
        r.setDiscountRate(rate == null ? null : new BigDecimal(rate));
        r.setMaxDiscount(maxDiscount == null ? null : new BigDecimal(maxDiscount));
        r.setShippingFee(shippingFee == null ? null : new BigDecimal(shippingFee));
        return r;
    }

    private void stubActivities() {
        Activity a1 = activity(1L, "ACT-0001", "FULL_REDUCTION", "ALL", "ACTIVE",
                LocalDateTime.of(2026, 12, 1, 0, 0), LocalDateTime.of(2026, 12, 31, 23, 59, 59));
        Activity a2 = activity(2L, "ACT-0002", "FREE_SHIPPING", "ALL", "ACTIVE",
                LocalDateTime.of(2026, 12, 1, 0, 0), LocalDateTime.of(2026, 12, 31, 23, 59, 59));
        Activity a3 = activity(3L, "ACT-0003", "LIMITED_DISCOUNT", "PRODUCT", "ACTIVE",
                LocalDateTime.of(2026, 12, 20, 0, 0), LocalDateTime.of(2026, 12, 31, 23, 59, 59));
        Activity expired = activity(4L, "ACT-0004", "FULL_REDUCTION", "ALL", "ACTIVE",
                LocalDateTime.of(2026, 12, 1, 0, 0), LocalDateTime.of(2026, 12, 15, 23, 59, 59));
        Activity future = activity(5L, "ACT-0005", "FULL_REDUCTION", "ALL", "ACTIVE",
                LocalDateTime.of(2027, 1, 1, 0, 0), LocalDateTime.of(2027, 1, 31, 23, 59, 59));
        when(activityMapper.selectList(any())).thenReturn(List.of(a1, a2, a3, expired, future));
        when(ruleMapper.selectList(any())).thenReturn(List.of(
                rule(1L, "FULL_REDUCTION", "199.00", "30.00", null, null, null),
                rule(2L, "FREE_SHIPPING", "99.00", null, null, null, "8.00"),
                rule(3L, "LIMITED_DISCOUNT", null, null, "0.8500", "50.00", null),
                rule(4L, "FULL_REDUCTION", "99.00", "10.00", null, null, null),
                rule(5L, "FULL_REDUCTION", "300.00", "50.00", null, null, null)));
        when(productMapper.selectList(any())).thenReturn(List.of(mapping(3L, 1001L)));
    }

    private static ActivityProduct mapping(long activityId, long productId) {
        ActivityProduct p = new ActivityProduct();
        p.setActivityId(activityId);
        p.setProductId(productId);
        return p;
    }

    @Test
    void activeFiltersByServerTimeAndKeepsCurrentWindow() {
        stubActivities();

        ActivityActiveView view = service.active(null, false);

        assertEquals("2026-12-30T12:00:00+08:00", view.serverTime());
        assertEquals(List.of("ACT-0001", "ACT-0002", "ACT-0003"),
                view.items().stream().map(item -> item.activityNo()).toList());
        assertNull(view.recentEnded());
    }

    @Test
    void activeWithIncludeEndedReturnsOverdueAsRecentEnded() {
        stubActivities();

        ActivityActiveView view = service.active(null, true);

        assertNotNull(view.recentEnded());
        assertEquals(List.of("ACT-0004"), view.recentEnded().stream().map(item -> item.activityNo()).toList());
        assertTrue(view.items().stream().noneMatch(item -> "ACT-0004".equals(item.activityNo())));
    }

    @Test
    void activeWithProductIdFiltersProductScope() {
        stubActivities();

        ActivityActiveView view = service.active(1001L, false);

        assertEquals(List.of("ACT-0001", "ACT-0002", "ACT-0003"),
                view.items().stream().map(item -> item.activityNo()).toList());
        ActivityActiveView other = service.active(9999L, false);
        assertEquals(List.of("ACT-0001", "ACT-0002"),
                other.items().stream().map(item -> item.activityNo()).toList());
    }

    @Test
    void quote150WithoutProductPicksFreeShippingAndReportsGapToFullReduction() {
        stubActivities();

        ActivityQuoteView view = service.quote("150.00", null);

        assertEquals("150.00", view.amount());
        assertNull(view.productId());
        assertEquals(2, view.items().size());
        assertEquals("ACT-0002", view.best().activityNo());
        assertEquals("8.00", view.best().estimatedDiscount());
        assertEquals("0.00", view.best().gapToThreshold());
        assertEquals("ACT-0001", view.nearest().activityNo());
        assertTrue(!view.nearest().eligible());
        assertEquals("49.00", view.nearest().gapToThreshold());
        assertEquals("0.00", view.nearest().estimatedDiscount());
    }

    @Test
    void quote299ForEarphoneAppliesProductDiscountAndCaps() {
        stubActivities();

        ActivityQuoteView view = service.quote("299.00", 1001L);

        assertEquals(3, view.items().size());
        assertEquals("ACT-0003", view.best().activityNo());
        assertEquals("44.85", view.best().estimatedDiscount());
        assertNull(view.nearest());

        ActivityQuoteView capped = service.quote("1000.00", 1001L);
        assertEquals("ACT-0003", capped.best().activityNo());
        assertEquals("50.00", capped.best().estimatedDiscount());
    }

    @Test
    void quoteExcludesProductScopeWhenProductOutsideRange() {
        stubActivities();

        ActivityQuoteView view = service.quote("100.00", 9999L);

        assertEquals(2, view.items().size());
        assertEquals("ACT-0002", view.best().activityNo());
        assertEquals("8.00", view.best().estimatedDiscount());
        assertEquals("ACT-0001", view.nearest().activityNo());
        assertEquals("99.00", view.nearest().gapToThreshold());
    }

    @Test
    void quoteRejectsInvalidAmount() {
        ApiException ex = assertThrows(ApiException.class, () -> service.quote("abc", null));
        assertEquals(ErrorCode.VALIDATION_FAILED, ex.errorCode());
        assertThrows(ApiException.class, () -> service.quote("-1", null));
        assertThrows(ApiException.class, () -> service.quote("", null));
    }

    @Test
    void expireOverdueMarksActivityEndedAndArchivesKbDocument() {
        Activity overdue = activity(4L, "ACT-0004", "FULL_REDUCTION", "ALL", "ACTIVE",
                LocalDateTime.of(2026, 12, 1, 0, 0), LocalDateTime.of(2026, 12, 15, 23, 59, 59));
        when(activityMapper.selectList(any())).thenReturn(List.of(overdue));
        KbDocument doc = new KbDocument();
        doc.setId(20L);
        doc.setDocNo("ACT-0004");
        doc.setStatus("PUBLISHED");
        when(kbDocumentMapper.selectOne(any())).thenReturn(doc);

        int expired = service.expireOverdue();

        assertEquals(1, expired);
        @SuppressWarnings("unchecked")
        ArgumentCaptor<Activity> activityCaptor = ArgumentCaptor.forClass(Activity.class);
        verify(activityMapper).updateById(activityCaptor.capture());
        assertEquals("ENDED", activityCaptor.getValue().getStatus());
        @SuppressWarnings("unchecked")
        ArgumentCaptor<KbDocument> docCaptor = ArgumentCaptor.forClass(KbDocument.class);
        verify(kbDocumentMapper).updateById(docCaptor.capture());
        assertEquals("ARCHIVED", docCaptor.getValue().getStatus());
    }
}
