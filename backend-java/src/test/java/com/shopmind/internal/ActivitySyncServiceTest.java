package com.shopmind.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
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
import com.shopmind.internal.ActivitySyncService.ParsedActivity;
import com.shopmind.internal.dto.ActivitySyncResult;
import java.io.IOException;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.HexFormat;
import java.util.List;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;

class ActivitySyncServiceTest {

    private static final LocalDateTime NOW = LocalDateTime.of(2026, 12, 30, 12, 0);

    private static final String FULL_REDUCTION_MD = """
            ---
            activityNo: ACT-0001
            title: 冬季满减活动
            type: FULL_REDUCTION
            scope: ALL
            startAt: 2026-12-01 00:00:00
            endAt: 2026-12-31 23:59:59
            status: ACTIVE
            thresholdAmount: 199.00
            discountAmount: 30.00
            ---
            冬季满减活动：全场满 199 元减 30 元。
            """;

    @TempDir
    Path tempDir;

    private ActivityMapper activityMapper;
    private ActivityRuleMapper ruleMapper;
    private ActivityProductMapper productMapper;
    private ActivitySyncLogMapper syncLogMapper;
    private KbDocumentMapper kbDocumentMapper;
    private ProductMapper productMapperForCheck;
    private ActivityQueryService queryService;
    private ActivitySyncService service;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, Activity.class);
        TableInfoHelper.initTableInfo(assistant, ActivityRule.class);
        TableInfoHelper.initTableInfo(assistant, ActivityProduct.class);
        TableInfoHelper.initTableInfo(assistant, KbDocument.class);
        TableInfoHelper.initTableInfo(assistant, ActivitySyncLog.class);
        TableInfoHelper.initTableInfo(assistant, Product.class);
    }

    @BeforeEach
    void setUp() {
        activityMapper = mock(ActivityMapper.class);
        ruleMapper = mock(ActivityRuleMapper.class);
        productMapper = mock(ActivityProductMapper.class);
        syncLogMapper = mock(ActivitySyncLogMapper.class);
        kbDocumentMapper = mock(KbDocumentMapper.class);
        productMapperForCheck = mock(ProductMapper.class);
        queryService = mock(ActivityQueryService.class);
        service = new ActivitySyncService(activityMapper, ruleMapper, productMapper, syncLogMapper,
                kbDocumentMapper, productMapperForCheck, queryService, tempDir.toString(), () -> NOW);
    }

    @Test
    void parseMarkdownBuildsStructuredActivity() {
        ParsedActivity parsed = ActivitySyncService.parseMarkdown(FULL_REDUCTION_MD);

        assertEquals("ACT-0001", parsed.activityNo());
        assertEquals("FULL_REDUCTION", parsed.type());
        assertEquals("ALL", parsed.scope());
        assertEquals(new BigDecimal("199.00"), parsed.thresholdAmount());
        assertEquals(new BigDecimal("30.00"), parsed.discountAmount());
        assertEquals(LocalDateTime.of(2026, 12, 1, 0, 0), parsed.startAt());
        assertEquals(LocalDateTime.of(2026, 12, 31, 23, 59, 59), parsed.endAt());
        assertTrue(parsed.description().contains("满 199 元减 30 元"));
        assertTrue(parsed.productIds().isEmpty());
    }

    @Test
    void parseMarkdownValidatesInvalidFields() {
        assertThrows(IllegalArgumentException.class,
                () -> ActivitySyncService.parseMarkdown("没有 front matter"));
        assertThrows(IllegalArgumentException.class,
                () -> ActivitySyncService.parseMarkdown(FULL_REDUCTION_MD.replace("thresholdAmount: 199.00",
                        "thresholdAmount: 20.00")));
        assertThrows(IllegalArgumentException.class,
                () -> ActivitySyncService.parseMarkdown(FULL_REDUCTION_MD.replace("thresholdAmount: 199.00",
                        "thresholdAmount: 199.00\nunknownKey: x")));
        assertThrows(IllegalArgumentException.class,
                () -> ActivitySyncService.parseMarkdown(FULL_REDUCTION_MD.replace("scope: ALL",
                        "scope: PRODUCT")));
        assertThrows(IllegalArgumentException.class,
                () -> ActivitySyncService.parseMarkdown(FULL_REDUCTION_MD.replace("endAt: 2026-12-31 23:59:59",
                        "endAt: 2026-11-01 00:00:00")));
        assertThrows(IllegalArgumentException.class,
                () -> ActivitySyncService.parseMarkdown(FULL_REDUCTION_MD.replace("FULL_REDUCTION",
                        "UNKNOWN_TYPE")));
    }

    @Test
    void syncLocalCreatesActivityRuleAndPublishedKbDocument() throws IOException {
        Files.writeString(tempDir.resolve("ACT-0001.md"), FULL_REDUCTION_MD, StandardCharsets.UTF_8);
        when(activityMapper.selectOne(any())).thenReturn(null);
        when(activityMapper.selectList(any())).thenReturn(List.of());
        when(kbDocumentMapper.selectOne(any())).thenReturn(null);

        ActivitySyncResult result = service.syncLocal();

        assertEquals(1, result.scanned());
        assertEquals(1, result.created());
        assertEquals(0, result.failed());
        assertEquals(List.of("ACT-0001"), result.docsChanged());
        assertTrue(result.errors().isEmpty());

        ArgumentCaptor<Activity> activityCaptor = ArgumentCaptor.forClass(Activity.class);
        verify(activityMapper).insert(activityCaptor.capture());
        Activity saved = activityCaptor.getValue();
        assertEquals("ACT-0001", saved.getActivityNo());
        assertEquals("ACTIVE", saved.getStatus());
        assertEquals(1, saved.getVersion());
        assertTrue(saved.getSourceUrl().endsWith("/ACT-0001.md"));
        assertNotNull(saved.getContentHash());

        ArgumentCaptor<ActivityRule> ruleCaptor = ArgumentCaptor.forClass(ActivityRule.class);
        verify(ruleMapper).insert(ruleCaptor.capture());
        assertEquals(new BigDecimal("199.00"), ruleCaptor.getValue().getThresholdAmount());

        ArgumentCaptor<KbDocument> docCaptor = ArgumentCaptor.forClass(KbDocument.class);
        verify(kbDocumentMapper).insert(docCaptor.capture());
        KbDocument doc = docCaptor.getValue();
        assertEquals("ACT-0001", doc.getDocNo());
        assertEquals("ACTIVITY", doc.getSourceType());
        assertEquals("PUBLISHED", doc.getStatus());
        assertEquals(LocalDateTime.of(2026, 12, 1, 0, 0), doc.getEffectiveFrom());
        assertEquals(LocalDateTime.of(2026, 12, 31, 23, 59, 59), doc.getEffectiveUntil());
        verify(syncLogMapper, atLeastOnce()).insert(any(ActivitySyncLog.class));
    }

    @Test
    void syncLocalArchivesExpiredMarkdownWithoutTouchingActiveStatus() throws IOException {
        String expired = FULL_REDUCTION_MD
                .replace("activityNo: ACT-0001", "activityNo: ACT-0004")
                .replace("endAt: 2026-12-31 23:59:59", "endAt: 2026-12-15 23:59:59");
        Files.writeString(tempDir.resolve("ACT-0004.md"), expired, StandardCharsets.UTF_8);
        when(activityMapper.selectOne(any())).thenReturn(null);
        when(activityMapper.selectList(any())).thenReturn(List.of());
        when(kbDocumentMapper.selectOne(any())).thenReturn(null);

        ActivitySyncResult result = service.syncLocal();

        assertEquals(1, result.created());
        ArgumentCaptor<Activity> activityCaptor = ArgumentCaptor.forClass(Activity.class);
        verify(activityMapper).insert(activityCaptor.capture());
        assertEquals("ENDED", activityCaptor.getValue().getStatus());
        ArgumentCaptor<KbDocument> docCaptor = ArgumentCaptor.forClass(KbDocument.class);
        verify(kbDocumentMapper).insert(docCaptor.capture());
        assertEquals("ARCHIVED", docCaptor.getValue().getStatus());
    }

    @Test
    void syncLocalInvalidFileKeepsOldDataAndLogsFailure() throws IOException {
        Files.writeString(tempDir.resolve("BAD.md"), "not a valid markdown", StandardCharsets.UTF_8);
        when(activityMapper.selectList(any())).thenReturn(List.of());

        ActivitySyncResult result = service.syncLocal();

        assertEquals(1, result.scanned());
        assertEquals(1, result.failed());
        assertEquals(0, result.created());
        assertEquals(0, result.updated());
        assertFalse(result.errors().isEmpty());
        assertTrue(result.errors().get(0).startsWith("BAD.md"));
        verify(activityMapper, never()).insert(any(Activity.class));
        verify(activityMapper, never()).updateById(any(Activity.class));
        verify(ruleMapper, never()).insert(any(ActivityRule.class));

        ArgumentCaptor<ActivitySyncLog> logCaptor = ArgumentCaptor.forClass(ActivitySyncLog.class);
        verify(syncLogMapper, atLeastOnce()).insert(logCaptor.capture());
        assertTrue(logCaptor.getAllValues().stream().anyMatch(log -> "FAILED".equals(log.getStatus())));
    }

    @Test
    void syncLocalUnchangedContentSkipsWrites() throws IOException {
        Files.writeString(tempDir.resolve("ACT-0001.md"), FULL_REDUCTION_MD, StandardCharsets.UTF_8);
        Activity existing = new Activity();
        existing.setId(1L);
        existing.setActivityNo("ACT-0001");
        existing.setStatus("ACTIVE");
        existing.setVersion(1);
        existing.setContentHash(sha256(FULL_REDUCTION_MD));
        when(activityMapper.selectOne(any())).thenReturn(existing);
        when(activityMapper.selectList(any())).thenReturn(List.of());

        ActivitySyncResult result = service.syncLocal();

        assertEquals(1, result.scanned());
        assertEquals(1, result.unchanged());
        assertEquals(0, result.updated());
        assertTrue(result.docsChanged().isEmpty());
        verify(activityMapper, never()).updateById(any(Activity.class));
        verify(ruleMapper, never()).delete(any());
        verify(kbDocumentMapper, never()).updateById(any(KbDocument.class));
    }

    @Test
    void syncLocalMissingDirectoryKeepsOldDataAndLogsFailure() {
        ActivitySyncService missing = new ActivitySyncService(activityMapper, ruleMapper, productMapper,
                syncLogMapper, kbDocumentMapper, productMapperForCheck, queryService,
                tempDir.resolve("not-exists").toString(), () -> NOW);

        ActivitySyncResult result = missing.syncLocal();

        assertEquals(1, result.failed());
        assertTrue(result.errors().get(0).contains("目录不存在"));
        verify(activityMapper, never()).insert(any(Activity.class));
        verify(activityMapper, never()).updateById(any(Activity.class));
        verify(syncLogMapper).insert(any(ActivitySyncLog.class));
    }

    @Test
    void syncLocalRejectsProductScopeWithUnknownProduct() throws IOException {
        String productScope = FULL_REDUCTION_MD
                .replace("scope: ALL", "scope: PRODUCT\nproductIds: 9999");
        Files.writeString(tempDir.resolve("ACT-0009.md"), productScope, StandardCharsets.UTF_8);
        when(activityMapper.selectOne(any())).thenReturn(null);
        when(activityMapper.selectList(any())).thenReturn(List.of());
        when(productMapperForCheck.selectList(any())).thenReturn(List.of());

        ActivitySyncResult result = service.syncLocal();

        assertEquals(1, result.failed());
        assertTrue(result.errors().get(0).contains("productIds"));
        verify(activityMapper, never()).insert(any(Activity.class));
        verify(kbDocumentMapper, never()).insert(any(KbDocument.class));
    }

    @Test
    void syncLocalDisabledMarkdownArchivesKbDocument() throws IOException {
        String disabled = FULL_REDUCTION_MD.replace("status: ACTIVE", "status: DISABLED");
        Files.writeString(tempDir.resolve("ACT-0001.md"), disabled, StandardCharsets.UTF_8);
        when(activityMapper.selectOne(any())).thenReturn(null);
        when(activityMapper.selectList(any())).thenReturn(List.of());
        when(kbDocumentMapper.selectOne(any())).thenReturn(null);

        service.syncLocal();

        ArgumentCaptor<Activity> activityCaptor = ArgumentCaptor.forClass(Activity.class);
        verify(activityMapper).insert(activityCaptor.capture());
        assertEquals("DISABLED", activityCaptor.getValue().getStatus());
        ArgumentCaptor<KbDocument> docCaptor = ArgumentCaptor.forClass(KbDocument.class);
        verify(kbDocumentMapper).insert(docCaptor.capture());
        assertEquals("ARCHIVED", docCaptor.getValue().getStatus());
    }

    private static String sha256(String raw) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(digest.digest(raw.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception ex) {
            throw new IllegalStateException(ex);
        }
    }
}
