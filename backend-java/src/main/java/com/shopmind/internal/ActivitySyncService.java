package com.shopmind.internal;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.common.TimeUtils;
import com.shopmind.domain.entity.Activity;
import com.shopmind.domain.entity.ActivityProduct;
import com.shopmind.domain.entity.ActivityRule;
import com.shopmind.domain.entity.ActivitySyncLog;
import com.shopmind.domain.entity.KbDocument;
import com.shopmind.domain.entity.Product;
import com.shopmind.domain.mapper.ActivityMapper;
import com.shopmind.domain.mapper.ActivityProductMapper;
import com.shopmind.domain.mapper.ActivityRuleMapper;
import com.shopmind.domain.mapper.ActivitySyncLogMapper;
import com.shopmind.domain.mapper.KbDocumentMapper;
import com.shopmind.domain.mapper.ProductMapper;
import com.shopmind.internal.dto.ActivitySyncResult;
import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * P4 本地 Markdown 活动同步：解析 front matter → 校验 → 内容 hash/版本对比 → 写 MySQL 活动表 + kb_document。
 * 单个文件失败保留上一版本有效数据并写 activity_sync_log；目录不可达/空目录不覆盖已有有效数据（空目录会归档全部）。
 */
@Service
public class ActivitySyncService {

    private static final Logger logger = LoggerFactory.getLogger(ActivitySyncService.class);
    private static final ZoneOffset SHANGHAI = ZoneOffset.ofHours(8);
    private static final Set<String> ALLOWED_KEYS = Set.of(
            "activityNo", "title", "type", "scope", "startAt", "endAt", "status",
            "thresholdAmount", "discountAmount", "discountRate", "discountPrice", "maxDiscount",
            "shippingFee", "category", "productIds");
    private static final Set<String> TYPES = Set.of("FULL_REDUCTION", "FREE_SHIPPING", "LIMITED_DISCOUNT");
    private static final Set<String> SCOPES = Set.of("ALL", "PRODUCT");
    private static final Set<String> REQUESTED_STATUSES = Set.of("ACTIVE", "DISABLED");
    private static final List<DateTimeFormatter> DATE_TIME_FORMATTERS = List.of(
            DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss"),
            DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm"),
            DateTimeFormatter.ISO_LOCAL_DATE_TIME);
    private static final BigDecimal DEFAULT_SHIPPING_FEE = new BigDecimal("8.00");

    private final ActivityMapper activityMapper;
    private final ActivityRuleMapper activityRuleMapper;
    private final ActivityProductMapper activityProductMapper;
    private final ActivitySyncLogMapper activitySyncLogMapper;
    private final KbDocumentMapper kbDocumentMapper;
    private final ProductMapper productMapper;
    private final ActivityQueryService activityQueryService;
    private final String contentDir;
    private final Supplier<LocalDateTime> nowProvider;

    record ParsedActivity(String activityNo, String title, String type, String scope,
                          LocalDateTime startAt, LocalDateTime endAt, String requestedStatus,
                          BigDecimal thresholdAmount, BigDecimal discountAmount, BigDecimal discountRate,
                          BigDecimal discountPrice, BigDecimal maxDiscount, BigDecimal shippingFee,
                          String category, List<Long> productIds, String description) {
    }

    private static final class Accumulator {
        int scanned;
        int created;
        int updated;
        int unchanged;
        int failed;
        int archived;
        final List<String> docsChanged = new ArrayList<>();
        final List<String> errors = new ArrayList<>();

        ActivitySyncResult toResult(String syncedAt) {
            return new ActivitySyncResult(scanned, created, updated, unchanged, failed, archived,
                    List.copyOf(docsChanged), List.copyOf(errors), syncedAt);
        }
    }

    @Autowired
    public ActivitySyncService(ActivityMapper activityMapper, ActivityRuleMapper activityRuleMapper,
                               ActivityProductMapper activityProductMapper,
                               ActivitySyncLogMapper activitySyncLogMapper, KbDocumentMapper kbDocumentMapper,
                               ProductMapper productMapper, ActivityQueryService activityQueryService,
                               @Value("${shopmind.activity.content-dir:content/activities}") String contentDir) {
        this(activityMapper, activityRuleMapper, activityProductMapper, activitySyncLogMapper, kbDocumentMapper,
                productMapper, activityQueryService, contentDir, ActivityQueryService::shanghaiNow);
    }

    ActivitySyncService(ActivityMapper activityMapper, ActivityRuleMapper activityRuleMapper,
                        ActivityProductMapper activityProductMapper, ActivitySyncLogMapper activitySyncLogMapper,
                        KbDocumentMapper kbDocumentMapper, ProductMapper productMapper,
                        ActivityQueryService activityQueryService, String contentDir,
                        Supplier<LocalDateTime> nowProvider) {
        this.activityMapper = activityMapper;
        this.activityRuleMapper = activityRuleMapper;
        this.activityProductMapper = activityProductMapper;
        this.activitySyncLogMapper = activitySyncLogMapper;
        this.kbDocumentMapper = kbDocumentMapper;
        this.productMapper = productMapper;
        this.activityQueryService = activityQueryService;
        this.contentDir = contentDir;
        this.nowProvider = nowProvider;
    }

    public ActivitySyncResult syncLocal() {
        LocalDateTime now = nowProvider.get();
        Accumulator acc = new Accumulator();
        Path dir = Paths.get(contentDir);
        if (!Files.isDirectory(dir)) {
            String message = "活动内容目录不存在: " + contentDir;
            acc.failed++;
            acc.errors.add(message);
            writeSyncLog(contentDir, "FAILED", message);
            return acc.toResult(TimeUtils.iso(now));
        }
        List<Path> files;
        try (Stream<Path> stream = Files.list(dir)) {
            files = stream.filter(Files::isRegularFile)
                    .filter(path -> path.getFileName().toString().toLowerCase(Locale.ROOT).endsWith(".md"))
                    .sorted()
                    .toList();
        } catch (IOException ex) {
            String message = "读取活动内容目录失败: " + ex.getMessage();
            acc.failed++;
            acc.errors.add(message);
            writeSyncLog(contentDir, "FAILED", message);
            return acc.toResult(TimeUtils.iso(now));
        }

        Set<String> seen = new LinkedHashSet<>();
        for (Path file : files) {
            acc.scanned++;
            String fileName = dir.relativize(file).toString().replace('\\', '/');
            String raw;
            try {
                raw = Files.readString(file, StandardCharsets.UTF_8);
            } catch (IOException ex) {
                failFile(acc, fileName, "读取文件失败: " + ex.getMessage());
                continue;
            }
            try {
                ParsedActivity parsed = parseMarkdown(raw);
                if (!seen.add(parsed.activityNo())) {
                    throw new IllegalArgumentException("activityNo 重复: " + parsed.activityNo());
                }
                applyParsed(fileName, raw, parsed, now, acc);
            } catch (Exception ex) {
                failFile(acc, fileName, ex.getMessage() == null ? ex.getClass().getSimpleName() : ex.getMessage());
            }
        }
        archiveMissing(seen, acc);
        activityQueryService.invalidateCache();
        String summary = String.format("scanned=%d created=%d updated=%d unchanged=%d failed=%d archived=%d",
                acc.scanned, acc.created, acc.updated, acc.unchanged, acc.failed, acc.archived);
        writeSyncLog("*", acc.failed > 0 ? "FAILED" : "SUCCESS", summary);
        logger.info("activity sync done {}", summary);
        return acc.toResult(TimeUtils.iso(now));
    }

    private void failFile(Accumulator acc, String fileName, String reason) {
        acc.failed++;
        String message = fileName + ": " + reason;
        acc.errors.add(message);
        writeSyncLog(fileName, "FAILED", message);
        logger.warn("activity sync failed file={} reason={}", fileName, reason);
    }

    private void applyParsed(String fileName, String raw, ParsedActivity parsed, LocalDateTime now,
                             Accumulator acc) {
        String hash = sha256(raw);
        Activity existing = activityMapper.selectOne(new LambdaQueryWrapper<Activity>()
                .eq(Activity::getActivityNo, parsed.activityNo()));
        if (existing != null && hash.equals(existing.getContentHash())) {
            acc.unchanged++;
            return;
        }
        validateProducts(parsed);
        String effectiveStatus = resolveEffectiveStatus(parsed, now);
        int version = existing == null || existing.getVersion() == null ? 1 : existing.getVersion() + 1;
        String sourceUrl = contentDir.replace('\\', '/') + "/" + fileName;

        Activity activity = existing == null ? new Activity() : existing;
        activity.setActivityNo(parsed.activityNo());
        activity.setTitle(parsed.title());
        activity.setType(parsed.type());
        activity.setScope(parsed.scope());
        activity.setStartAt(parsed.startAt());
        activity.setEndAt(parsed.endAt());
        activity.setStatus(effectiveStatus);
        activity.setVersion(version);
        activity.setSource("MARKDOWN");
        activity.setSourceUrl(sourceUrl);
        activity.setContentHash(hash);
        activity.setDescription(parsed.description());
        if (existing == null) {
            activityMapper.insert(activity);
            acc.created++;
        } else {
            activityMapper.updateById(activity);
            acc.updated++;
        }

        activityRuleMapper.delete(new LambdaQueryWrapper<ActivityRule>()
                .eq(ActivityRule::getActivityId, activity.getId()));
        ActivityRule rule = new ActivityRule();
        rule.setActivityId(activity.getId());
        rule.setRuleType(parsed.type());
        rule.setThresholdAmount(parsed.thresholdAmount());
        rule.setDiscountAmount(parsed.discountAmount());
        rule.setDiscountRate(parsed.discountRate());
        rule.setDiscountPrice(parsed.discountPrice());
        rule.setMaxDiscount(parsed.maxDiscount());
        rule.setShippingFee(parsed.shippingFee());
        rule.setCategory(parsed.category());
        activityRuleMapper.insert(rule);

        activityProductMapper.delete(new LambdaQueryWrapper<ActivityProduct>()
                .eq(ActivityProduct::getActivityId, activity.getId()));
        for (Long productId : parsed.productIds()) {
            ActivityProduct mapping = new ActivityProduct();
            mapping.setActivityId(activity.getId());
            mapping.setProductId(productId);
            activityProductMapper.insert(mapping);
        }

        upsertKbDocument(parsed, effectiveStatus, sourceUrl, version, now);
        acc.docsChanged.add(parsed.activityNo());
    }

    private void upsertKbDocument(ParsedActivity parsed, String effectiveStatus, String sourceUrl,
                                  int version, LocalDateTime now) {
        boolean published = "ACTIVE".equals(effectiveStatus);
        KbDocument existing = kbDocumentMapper.selectOne(new LambdaQueryWrapper<KbDocument>()
                .eq(KbDocument::getDocNo, parsed.activityNo()));
        KbDocument doc = existing == null ? new KbDocument() : existing;
        doc.setDocNo(parsed.activityNo());
        doc.setTitle(parsed.title());
        doc.setSourceType("ACTIVITY");
        doc.setCategory("活动");
        doc.setContent(parsed.description());
        doc.setSourceUrl(sourceUrl);
        doc.setEffectiveFrom(parsed.startAt());
        doc.setEffectiveUntil(parsed.endAt());
        doc.setVisibility("PUBLIC");
        doc.setVersion(version);
        doc.setStatus(published ? "PUBLISHED" : "ARCHIVED");
        if (published) {
            doc.setPublishedAt(now);
        }
        if (existing == null) {
            doc.setContentHash("");
            doc.setChunkCount(0);
            kbDocumentMapper.insert(doc);
        } else {
            kbDocumentMapper.updateById(doc);
        }
    }

    private void validateProducts(ParsedActivity parsed) {
        if (!"PRODUCT".equals(parsed.scope())) {
            return;
        }
        List<Product> products = productMapper.selectList(new LambdaQueryWrapper<Product>()
                .in(Product::getId, parsed.productIds())
                .eq(Product::getStatus, 1));
        Set<Long> found = (products == null ? List.<Product>of() : products).stream()
                .map(Product::getId)
                .collect(Collectors.toSet());
        List<Long> missing = parsed.productIds().stream().filter(id -> !found.contains(id)).toList();
        if (!missing.isEmpty()) {
            throw new IllegalArgumentException("productIds 包含不存在或已下架的商品: " + missing);
        }
    }

    private void archiveMissing(Set<String> seen, Accumulator acc) {
        List<Activity> markdownActivities = activityMapper.selectList(new LambdaQueryWrapper<Activity>()
                .eq(Activity::getSource, "MARKDOWN"));
        if (markdownActivities == null) {
            return;
        }
        for (Activity activity : markdownActivities) {
            if (!"ACTIVE".equals(activity.getStatus()) || seen.contains(activity.getActivityNo())) {
                continue;
            }
            Activity update = new Activity();
            update.setId(activity.getId());
            update.setStatus("DISABLED");
            update.setVersion((activity.getVersion() == null ? 1 : activity.getVersion()) + 1);
            activityMapper.updateById(update);
            KbDocument doc = kbDocumentMapper.selectOne(new LambdaQueryWrapper<KbDocument>()
                    .eq(KbDocument::getDocNo, activity.getActivityNo()));
            if (doc != null && "PUBLISHED".equals(doc.getStatus())) {
                KbDocument docUpdate = new KbDocument();
                docUpdate.setId(doc.getId());
                docUpdate.setStatus("ARCHIVED");
                kbDocumentMapper.updateById(docUpdate);
            }
            acc.archived++;
            acc.docsChanged.add(activity.getActivityNo());
        }
    }

    private static String resolveEffectiveStatus(ParsedActivity parsed, LocalDateTime now) {
        if ("DISABLED".equals(parsed.requestedStatus())) {
            return "DISABLED";
        }
        if (parsed.endAt().isBefore(now)) {
            return "ENDED";
        }
        return "ACTIVE";
    }

    private void writeSyncLog(String sourceFile, String status, String message) {
        try {
            ActivitySyncLog entry = new ActivitySyncLog();
            entry.setSourceFile(truncate(sourceFile == null ? "" : sourceFile, 255));
            entry.setStatus(status);
            entry.setMessage(truncate(message == null ? "" : message, 500));
            activitySyncLogMapper.insert(entry);
        } catch (Exception ex) {
            logger.warn("write activity_sync_log failed: {}", ex.getMessage());
        }
    }

    static ParsedActivity parseMarkdown(String raw) {
        String text = raw == null ? "" : raw.replace("\r\n", "\n").replace("\r", "\n");
        if (text.startsWith("\uFEFF")) {
            text = text.substring(1);
        }
        String[] lines = text.split("\n", -1);
        if (lines.length == 0 || !"---".equals(lines[0].trim())) {
            throw new IllegalArgumentException("缺少 front matter：文件需以 --- 开头");
        }
        int endIndex = -1;
        for (int i = 1; i < lines.length; i++) {
            if ("---".equals(lines[i].trim())) {
                endIndex = i;
                break;
            }
        }
        if (endIndex < 0) {
            throw new IllegalArgumentException("缺少 front matter 结束标记 ---");
        }
        Map<String, String> meta = new LinkedHashMap<>();
        for (int i = 1; i < endIndex; i++) {
            String line = lines[i].trim();
            if (line.isEmpty() || line.startsWith("#")) {
                continue;
            }
            int colon = line.indexOf(':');
            if (colon <= 0) {
                throw new IllegalArgumentException("front matter 行格式错误（需 key: value）: " + line);
            }
            String key = line.substring(0, colon).trim();
            String value = line.substring(colon + 1).trim();
            if (!ALLOWED_KEYS.contains(key)) {
                throw new IllegalArgumentException("未知字段: " + key);
            }
            if (meta.containsKey(key)) {
                throw new IllegalArgumentException("重复字段: " + key);
            }
            meta.put(key, value);
        }
        String body = String.join("\n", Arrays.copyOfRange(lines, endIndex + 1, lines.length)).trim();

        String activityNo = requireValue(meta, "activityNo");
        if (!activityNo.matches("[A-Za-z0-9][A-Za-z0-9_-]{1,31}")) {
            throw new IllegalArgumentException("activityNo 格式非法（1-32 位字母/数字/下划线/短横线）");
        }
        String title = requireValue(meta, "title");
        if (title.length() > 128) {
            throw new IllegalArgumentException("title 长度不能超过 128");
        }
        String type = requireValue(meta, "type").toUpperCase(Locale.ROOT);
        if (!TYPES.contains(type)) {
            throw new IllegalArgumentException("type 仅支持 FULL_REDUCTION / FREE_SHIPPING / LIMITED_DISCOUNT");
        }
        String scope = meta.getOrDefault("scope", "ALL").trim().toUpperCase(Locale.ROOT);
        if (scope.isEmpty()) {
            scope = "ALL";
        }
        if (!SCOPES.contains(scope)) {
            throw new IllegalArgumentException("scope 目前仅支持 ALL / PRODUCT（分类范围预留，暂不启用）");
        }
        String requestedStatus = meta.getOrDefault("status", "ACTIVE").trim().toUpperCase(Locale.ROOT);
        if (requestedStatus.isEmpty()) {
            requestedStatus = "ACTIVE";
        }
        if (!REQUESTED_STATUSES.contains(requestedStatus)) {
            throw new IllegalArgumentException("status 仅支持 ACTIVE / DISABLED（ENDED 由系统按 endAt 自动判定）");
        }
        LocalDateTime startAt = parseDateTime("startAt", requireValue(meta, "startAt"));
        LocalDateTime endAt = parseDateTime("endAt", requireValue(meta, "endAt"));
        if (!endAt.isAfter(startAt)) {
            throw new IllegalArgumentException("endAt 必须晚于 startAt");
        }
        if (body.isEmpty()) {
            throw new IllegalArgumentException("活动规则说明正文不能为空");
        }

        List<Long> productIds = parseProductIds(meta.get("productIds"));
        if ("PRODUCT".equals(scope) && productIds.isEmpty()) {
            throw new IllegalArgumentException("scope=PRODUCT 时必须提供 productIds");
        }
        if ("ALL".equals(scope) && !productIds.isEmpty()) {
            throw new IllegalArgumentException("scope=ALL 时不能指定 productIds");
        }
        String category = trimToNull(meta.get("category"));
        if (category != null && category.length() > 64) {
            throw new IllegalArgumentException("category 长度不能超过 64");
        }

        BigDecimal thresholdAmount = parseOptionalMoney(meta, "thresholdAmount");
        BigDecimal discountAmount = parseOptionalMoney(meta, "discountAmount");
        BigDecimal discountRate = parseOptionalRate(meta);
        BigDecimal discountPrice = parseOptionalMoney(meta, "discountPrice");
        BigDecimal maxDiscount = parseOptionalMoney(meta, "maxDiscount");
        BigDecimal shippingFee = parseOptionalMoney(meta, "shippingFee");

        if ("FULL_REDUCTION".equals(type)) {
            if (thresholdAmount == null || thresholdAmount.signum() <= 0) {
                throw new IllegalArgumentException("满减活动 thresholdAmount 必填且需大于 0");
            }
            if (discountAmount == null || discountAmount.signum() <= 0) {
                throw new IllegalArgumentException("满减活动 discountAmount 必填且需大于 0");
            }
            if (discountAmount.compareTo(thresholdAmount) >= 0) {
                throw new IllegalArgumentException("满减活动 discountAmount 必须小于 thresholdAmount");
            }
            rejectFields(type, discountRate, discountPrice, maxDiscount, shippingFee);
        } else if ("FREE_SHIPPING".equals(type)) {
            if (thresholdAmount == null || thresholdAmount.signum() <= 0) {
                throw new IllegalArgumentException("包邮活动 thresholdAmount 必填且需大于 0");
            }
            if (shippingFee == null) {
                shippingFee = DEFAULT_SHIPPING_FEE;
            } else if (shippingFee.signum() <= 0) {
                throw new IllegalArgumentException("包邮活动 shippingFee 需大于 0");
            }
            rejectFields(type, discountAmount, discountRate, discountPrice, maxDiscount);
        } else {
            if (discountAmount != null || thresholdAmount != null || shippingFee != null) {
                throw new IllegalArgumentException("限时折扣不支持 thresholdAmount/discountAmount/shippingFee");
            }
            if (discountRate == null && discountPrice == null) {
                throw new IllegalArgumentException("限时折扣需提供 discountRate 或 discountPrice");
            }
            if (discountRate != null && discountPrice != null) {
                throw new IllegalArgumentException("限时折扣 discountRate 与 discountPrice 只能二选一");
            }
            if (discountPrice != null && maxDiscount != null) {
                throw new IllegalArgumentException("discountPrice 与 maxDiscount 不能同时使用");
            }
        }
        return new ParsedActivity(activityNo, title, type, scope, startAt, endAt, requestedStatus,
                thresholdAmount, discountAmount, discountRate, discountPrice, maxDiscount, shippingFee,
                category, productIds, body);
    }

    private static void rejectFields(String type, BigDecimal... values) {
        for (BigDecimal value : values) {
            if (value != null) {
                throw new IllegalArgumentException(type + " 包含不适用的字段值");
            }
        }
    }

    private static BigDecimal parseOptionalRate(Map<String, String> meta) {
        String raw = trimToNull(meta.get("discountRate"));
        if (raw == null) {
            return null;
        }
        BigDecimal rate = parseDecimal("discountRate", raw);
        if (rate.signum() <= 0 || rate.compareTo(BigDecimal.ONE) >= 0) {
            throw new IllegalArgumentException("discountRate 需在 0 到 1 之间（如 0.85 表示 8.5 折）");
        }
        return rate.setScale(4, RoundingMode.HALF_UP);
    }

    private static BigDecimal parseOptionalMoney(Map<String, String> meta, String key) {
        String raw = trimToNull(meta.get(key));
        if (raw == null) {
            return null;
        }
        BigDecimal value = parseDecimal(key, raw);
        if (value.signum() <= 0) {
            throw new IllegalArgumentException(key + " 需大于 0");
        }
        return value.setScale(2, RoundingMode.HALF_UP);
    }

    private static BigDecimal parseDecimal(String key, String raw) {
        try {
            return new BigDecimal(raw);
        } catch (NumberFormatException ex) {
            throw new IllegalArgumentException(key + " 需为数字: " + raw);
        }
    }

    private static LocalDateTime parseDateTime(String key, String raw) {
        String value = raw.trim();
        if (value.isEmpty()) {
            throw new IllegalArgumentException(key + " 不能为空");
        }
        if (value.endsWith("Z") || value.matches(".*[+-]\\d{2}:?\\d{2}$")) {
            try {
                return OffsetDateTime.parse(value).atZoneSameInstant(SHANGHAI).toLocalDateTime();
            } catch (DateTimeParseException ignored) {
                // fall through to other formats
            }
        }
        for (DateTimeFormatter formatter : DATE_TIME_FORMATTERS) {
            try {
                return LocalDateTime.parse(value, formatter);
            } catch (DateTimeParseException ignored) {
                // try next
            }
        }
        try {
            return LocalDate.parse(value).atStartOfDay();
        } catch (DateTimeParseException ignored) {
            // fall through
        }
        throw new IllegalArgumentException(key + " 时间格式非法（示例: 2026-12-01 00:00:00）: " + raw);
    }

    private static List<Long> parseProductIds(String raw) {
        if (raw == null || raw.isBlank()) {
            return List.of();
        }
        List<Long> ids = new ArrayList<>();
        for (String part : raw.trim().split("[,，\\s]+")) {
            if (part.isBlank()) {
                continue;
            }
            try {
                long id = Long.parseLong(part.trim());
                if (!ids.contains(id)) {
                    ids.add(id);
                }
            } catch (NumberFormatException ex) {
                throw new IllegalArgumentException("productIds 需为数字列表（逗号分隔）: " + raw);
            }
        }
        return List.copyOf(ids);
    }

    private static String requireValue(Map<String, String> meta, String key) {
        String value = trimToNull(meta.get(key));
        if (value == null) {
            throw new IllegalArgumentException("缺少必填字段: " + key);
        }
        return value;
    }

    private static String trimToNull(String value) {
        if (value == null) {
            return null;
        }
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }

    private static String sha256(String raw) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(digest.digest(raw.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException ex) {
            throw new IllegalStateException("SHA-256 unavailable", ex);
        }
    }

    private static String truncate(String value, int max) {
        if (value == null) {
            return "";
        }
        return value.length() <= max ? value : value.substring(0, max);
    }
}
