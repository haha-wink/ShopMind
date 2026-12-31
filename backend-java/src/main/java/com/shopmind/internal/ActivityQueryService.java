package com.shopmind.internal;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.TimeUtils;
import com.shopmind.domain.entity.Activity;
import com.shopmind.domain.entity.ActivityProduct;
import com.shopmind.domain.entity.ActivityRule;
import com.shopmind.domain.entity.KbDocument;
import com.shopmind.domain.mapper.ActivityMapper;
import com.shopmind.domain.mapper.ActivityProductMapper;
import com.shopmind.domain.mapper.ActivityRuleMapper;
import com.shopmind.domain.mapper.KbDocumentMapper;
import com.shopmind.internal.dto.ActivityActiveView;
import com.shopmind.internal.dto.ActivityQuoteItem;
import com.shopmind.internal.dto.ActivityQuoteView;
import com.shopmind.internal.dto.ActivityRuleView;
import com.shopmind.internal.dto.ActivityView;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

@Service
public class ActivityQueryService {

    private static final ZoneOffset SHANGHAI = ZoneOffset.ofHours(8);
    private static final BigDecimal DEFAULT_SHIPPING_FEE = new BigDecimal("8.00");
    private static final BigDecimal MAX_AMOUNT = new BigDecimal("99999999.99");
    private static final int MAX_CACHE_TTL_SECONDS = 60;
    private static final String TYPE_FULL_REDUCTION = "FULL_REDUCTION";
    private static final String TYPE_FREE_SHIPPING = "FREE_SHIPPING";
    private static final String SCOPE_ALL = "ALL";
    private static final String SCOPE_PRODUCT = "PRODUCT";
    private static final String STATUS_ACTIVE = "ACTIVE";
    private static final String STATUS_ENDED = "ENDED";

    private final ActivityMapper activityMapper;
    private final ActivityRuleMapper activityRuleMapper;
    private final ActivityProductMapper activityProductMapper;
    private final KbDocumentMapper kbDocumentMapper;
    private final Supplier<LocalDateTime> nowProvider;
    private final long cacheTtlMillis;

    private volatile CachedSnapshot cache;

    record ActivityBundle(Activity activity, ActivityRule rule, List<Long> productIds) {
    }

    private record CachedSnapshot(long expiresAtMillis, List<ActivityBundle> bundles) {
    }

    private record Computation(ActivityBundle bundle, boolean eligible, BigDecimal discount, BigDecimal gap,
                               BigDecimal threshold, String summary) {
        ActivityQuoteItem toItem() {
            Activity activity = bundle.activity();
            return new ActivityQuoteItem(activity.getActivityNo(), activity.getTitle(), activity.getType(),
                    activity.getScope(), eligible, TimeUtils.money(discount), TimeUtils.money(gap),
                    threshold == null ? null : TimeUtils.money(threshold), TimeUtils.iso(activity.getEndAt()),
                    summary);
        }
    }

    @Autowired
    public ActivityQueryService(ActivityMapper activityMapper, ActivityRuleMapper activityRuleMapper,
                                ActivityProductMapper activityProductMapper, KbDocumentMapper kbDocumentMapper,
                                @Value("${shopmind.activity.cache-ttl-seconds:30}") long cacheTtlSeconds) {
        this(activityMapper, activityRuleMapper, activityProductMapper, kbDocumentMapper,
                ActivityQueryService::shanghaiNow,
                Math.max(0, Math.min(cacheTtlSeconds, MAX_CACHE_TTL_SECONDS)) * 1000L);
    }

    ActivityQueryService(ActivityMapper activityMapper, ActivityRuleMapper activityRuleMapper,
                         ActivityProductMapper activityProductMapper, KbDocumentMapper kbDocumentMapper,
                         Supplier<LocalDateTime> nowProvider, long cacheTtlMillis) {
        this.activityMapper = activityMapper;
        this.activityRuleMapper = activityRuleMapper;
        this.activityProductMapper = activityProductMapper;
        this.kbDocumentMapper = kbDocumentMapper;
        this.nowProvider = nowProvider;
        this.cacheTtlMillis = Math.max(0, cacheTtlMillis);
    }

    public static LocalDateTime shanghaiNow() {
        return LocalDateTime.now(SHANGHAI);
    }

    public ActivityActiveView active(Long productId, boolean includeEnded) {
        LocalDateTime now = nowProvider.get();
        List<ActivityBundle> activeBundles = loadActive(now);
        if (productId != null) {
            activeBundles = applicable(activeBundles, productId);
        }
        List<ActivityView> items = activeBundles.stream().map(this::toView).toList();
        List<ActivityView> recentEnded = null;
        if (includeEnded) {
            List<ActivityBundle> ended = loadRecentEnded(now);
            if (productId != null) {
                ended = applicable(ended, productId);
            }
            recentEnded = ended.stream().map(this::toView).toList();
        }
        return new ActivityActiveView(TimeUtils.iso(now), items, recentEnded);
    }

    public ActivityQuoteView quote(String amountText, Long productId) {
        BigDecimal amount = parseAmount(amountText);
        LocalDateTime now = nowProvider.get();
        List<ActivityBundle> bundles = applicable(loadActive(now), productId);
        List<Computation> computations = new ArrayList<>();
        for (ActivityBundle bundle : bundles) {
            computations.add(compute(bundle, amount));
        }
        Comparator<Computation> comparator = Comparator
                .comparing(Computation::eligible, Comparator.reverseOrder())
                .thenComparing(computation -> computation.eligible()
                        ? computation.discount().negate()
                        : computation.gap());
        computations.sort(comparator);
        List<ActivityQuoteItem> items = computations.stream().map(Computation::toItem).toList();
        ActivityQuoteItem best = items.stream()
                .filter(item -> item.eligible() && new BigDecimal(item.estimatedDiscount()).signum() > 0)
                .findFirst().orElse(null);
        ActivityQuoteItem nearest = items.stream()
                .filter(item -> !item.eligible() && new BigDecimal(item.gapToThreshold()).signum() > 0)
                .findFirst().orElse(null);
        return new ActivityQuoteView(TimeUtils.iso(now), TimeUtils.money(amount),
                productId == null ? null : String.valueOf(productId), best, nearest, items);
    }

    public int expireOverdue() {
        LocalDateTime now = nowProvider.get();
        List<Activity> overdue = new ArrayList<>(safeList(activityMapper.selectList(
                new LambdaQueryWrapper<Activity>()
                        .eq(Activity::getStatus, STATUS_ACTIVE)
                        .lt(Activity::getEndAt, now))));
        int expired = 0;
        for (Activity activity : overdue) {
            Activity update = new Activity();
            update.setId(activity.getId());
            update.setStatus(STATUS_ENDED);
            activityMapper.updateById(update);
            archiveKbDocument(activity.getActivityNo());
            expired++;
        }
        if (expired > 0) {
            invalidateCache();
        }
        return expired;
    }

    public void invalidateCache() {
        cache = null;
    }

    private List<ActivityBundle> loadActive(LocalDateTime now) {
        List<ActivityBundle> bundles = loadStatusActiveCached();
        return bundles.stream()
                .filter(bundle -> {
                    Activity activity = bundle.activity();
                    if (activity.getStartAt() == null || activity.getStartAt().isAfter(now)) {
                        return false;
                    }
                    return activity.getEndAt() == null || !activity.getEndAt().isBefore(now);
                })
                .toList();
    }

    private List<ActivityBundle> loadStatusActiveCached() {
        long nowMillis = System.currentTimeMillis();
        CachedSnapshot snapshot = cache;
        if (cacheTtlMillis > 0 && snapshot != null && snapshot.expiresAtMillis() > nowMillis) {
            return snapshot.bundles();
        }
        List<Activity> activities = safeList(activityMapper.selectList(
                new LambdaQueryWrapper<Activity>().eq(Activity::getStatus, STATUS_ACTIVE)));
        List<ActivityBundle> bundles = assembleBundles(activities);
        if (cacheTtlMillis > 0) {
            cache = new CachedSnapshot(nowMillis + cacheTtlMillis, bundles);
        }
        return bundles;
    }

    private List<ActivityBundle> loadRecentEnded(LocalDateTime now) {
        List<Activity> ended = safeList(activityMapper.selectList(new LambdaQueryWrapper<Activity>()
                .and(w -> w.eq(Activity::getStatus, STATUS_ENDED)
                        .or(n -> n.eq(Activity::getStatus, STATUS_ACTIVE).le(Activity::getEndAt, now)))
                .orderByDesc(Activity::getEndAt)
                .last("LIMIT 5")));
        return assembleBundles(ended).stream()
                .filter(bundle -> {
                    Activity activity = bundle.activity();
                    if (STATUS_ENDED.equals(activity.getStatus())) {
                        return true;
                    }
                    return STATUS_ACTIVE.equals(activity.getStatus()) && activity.getEndAt() != null
                            && !activity.getEndAt().isAfter(now);
                })
                .sorted(Comparator.comparing((ActivityBundle bundle) -> bundle.activity().getEndAt(),
                        Comparator.nullsLast(Comparator.reverseOrder())))
                .limit(5)
                .toList();
    }

    private List<ActivityBundle> assembleBundles(List<Activity> activities) {
        if (activities == null || activities.isEmpty()) {
            return List.of();
        }
        List<Long> ids = activities.stream().map(Activity::getId).toList();
        Map<Long, ActivityRule> rulesByActivity = new LinkedHashMap<>();
        for (ActivityRule rule : safeList(activityRuleMapper.selectList(
                new LambdaQueryWrapper<ActivityRule>().in(ActivityRule::getActivityId, ids)))) {
            rulesByActivity.putIfAbsent(rule.getActivityId(), rule);
        }
        Map<Long, List<Long>> productsByActivity = safeList(activityProductMapper.selectList(
                        new LambdaQueryWrapper<ActivityProduct>().in(ActivityProduct::getActivityId, ids)))
                .stream()
                .collect(Collectors.groupingBy(ActivityProduct::getActivityId,
                        Collectors.mapping(ActivityProduct::getProductId, Collectors.toList())));
        List<ActivityBundle> bundles = new ArrayList<>();
        for (Activity activity : activities) {
            ActivityRule rule = rulesByActivity.get(activity.getId());
            if (rule == null) {
                continue;
            }
            bundles.add(new ActivityBundle(activity, rule,
                    productsByActivity.getOrDefault(activity.getId(), List.of())));
        }
        return bundles;
    }

    private static List<ActivityBundle> applicable(List<ActivityBundle> bundles, Long productId) {
        if (productId == null) {
            // 未指定商品时，指定商品范围的活动无法确认适用，不参与优惠计算
            return bundles.stream().filter(bundle -> SCOPE_ALL.equals(bundle.activity().getScope())).toList();
        }
        return bundles.stream()
                .filter(bundle -> SCOPE_ALL.equals(bundle.activity().getScope())
                        || (SCOPE_PRODUCT.equals(bundle.activity().getScope())
                        && bundle.productIds().contains(productId)))
                .toList();
    }

    private Computation compute(ActivityBundle bundle, BigDecimal amount) {
        Activity activity = bundle.activity();
        ActivityRule rule = bundle.rule();
        BigDecimal zero = BigDecimal.ZERO;
        if (TYPE_FULL_REDUCTION.equals(activity.getType())) {
            BigDecimal threshold = rule.getThresholdAmount() == null ? zero : rule.getThresholdAmount();
            BigDecimal discountAmount = rule.getDiscountAmount() == null ? zero : rule.getDiscountAmount();
            boolean eligible = amount.compareTo(threshold) >= 0;
            BigDecimal discount = eligible ? discountAmount.min(amount) : zero;
            BigDecimal gap = eligible ? zero : threshold.subtract(amount).max(zero);
            String summary = "满 " + plain(threshold) + " 元减 " + plain(discountAmount) + " 元";
            return new Computation(bundle, eligible, discount, gap, threshold, summary);
        }
        if (TYPE_FREE_SHIPPING.equals(activity.getType())) {
            BigDecimal threshold = rule.getThresholdAmount() == null ? zero : rule.getThresholdAmount();
            BigDecimal fee = rule.getShippingFee() == null ? DEFAULT_SHIPPING_FEE : rule.getShippingFee();
            boolean eligible = amount.compareTo(threshold) >= 0;
            BigDecimal discount = eligible ? fee : zero;
            BigDecimal gap = eligible ? zero : threshold.subtract(amount).max(zero);
            String summary = "满 " + plain(threshold) + " 元包邮（基础运费 " + plain(fee) + " 元）";
            return new Computation(bundle, eligible, discount, gap, threshold, summary);
        }
        // LIMITED_DISCOUNT
        if (rule.getDiscountPrice() != null) {
            BigDecimal price = rule.getDiscountPrice();
            boolean eligible = amount.compareTo(price) > 0;
            BigDecimal discount = eligible ? amount.subtract(price) : zero;
            String summary = "限时价 " + plain(price) + " 元";
            return new Computation(bundle, eligible, discount, zero, price, summary);
        }
        BigDecimal rate = rule.getDiscountRate() == null ? BigDecimal.ONE : rule.getDiscountRate();
        boolean eligible = amount.signum() > 0 && rate.compareTo(BigDecimal.ONE) < 0;
        BigDecimal discount = eligible
                ? amount.multiply(BigDecimal.ONE.subtract(rate)).setScale(2, RoundingMode.HALF_UP)
                : zero;
        if (rule.getMaxDiscount() != null && discount.compareTo(rule.getMaxDiscount()) > 0) {
            discount = rule.getMaxDiscount();
        }
        if (discount.compareTo(amount) > 0) {
            discount = amount;
        }
        String summary = formatRate(rate);
        if (rule.getMaxDiscount() != null) {
            summary += "（最高优惠 " + plain(rule.getMaxDiscount()) + " 元）";
        }
        return new Computation(bundle, eligible, discount, zero, null, summary);
    }

    private ActivityView toView(ActivityBundle bundle) {
        Activity activity = bundle.activity();
        ActivityRule rule = bundle.rule();
        ActivityRuleView ruleView = new ActivityRuleView(rule.getRuleType(),
                TimeUtils.money(rule.getThresholdAmount()), TimeUtils.money(rule.getDiscountAmount()),
                rule.getDiscountRate() == null ? null : rule.getDiscountRate().stripTrailingZeros().toPlainString(),
                TimeUtils.money(rule.getDiscountPrice()), TimeUtils.money(rule.getMaxDiscount()),
                TimeUtils.money(rule.getShippingFee()), rule.getCategory());
        List<String> productIds = bundle.productIds().stream().map(String::valueOf).toList();
        return new ActivityView(String.valueOf(activity.getId()), activity.getActivityNo(), activity.getTitle(),
                activity.getType(), activity.getScope(), activity.getStatus(), TimeUtils.iso(activity.getStartAt()),
                TimeUtils.iso(activity.getEndAt()), activity.getVersion() == null ? 0 : activity.getVersion(),
                activity.getSource(), activity.getSourceUrl(), activity.getDescription(), productIds, ruleView);
    }

    private void archiveKbDocument(String docNo) {
        KbDocument doc = kbDocumentMapper.selectOne(new LambdaQueryWrapper<KbDocument>()
                .eq(KbDocument::getDocNo, docNo));
        if (doc != null && "PUBLISHED".equals(doc.getStatus())) {
            KbDocument update = new KbDocument();
            update.setId(doc.getId());
            update.setStatus("ARCHIVED");
            kbDocumentMapper.updateById(update);
        }
    }

    private static BigDecimal parseAmount(String amountText) {
        if (amountText == null || amountText.isBlank()) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "amount 不能为空");
        }
        BigDecimal amount;
        try {
            amount = new BigDecimal(amountText.trim());
        } catch (NumberFormatException ex) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "amount 需为数字");
        }
        if (amount.signum() < 0) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "amount 不能小于 0");
        }
        if (amount.compareTo(MAX_AMOUNT) > 0) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "amount 超出允许范围");
        }
        return amount.setScale(2, RoundingMode.HALF_UP);
    }

    private static String plain(BigDecimal value) {
        return value.stripTrailingZeros().toPlainString();
    }

    private static String formatRate(BigDecimal rate) {
        BigDecimal zhe = rate.multiply(BigDecimal.TEN).stripTrailingZeros();
        return zhe.toPlainString() + " 折";
    }

    private static <T> List<T> safeList(List<T> list) {
        return list == null ? List.of() : list;
    }
}
