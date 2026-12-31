package com.shopmind.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.domain.entity.KbDocument;
import com.shopmind.domain.mapper.KbDocumentMapper;
import com.shopmind.internal.dto.KbSourceView;
import java.time.LocalDateTime;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class KbQueryServiceTest {

    private KbDocumentMapper kbDocumentMapper;
    private KbQueryService service;

    @BeforeAll
    static void initTableInfo() {
        MapperBuilderAssistant assistant = new MapperBuilderAssistant(new MybatisConfiguration(), "");
        TableInfoHelper.initTableInfo(assistant, KbDocument.class);
    }

    @BeforeEach
    void setUp() {
        kbDocumentMapper = mock(KbDocumentMapper.class);
        service = new KbQueryService(kbDocumentMapper);
    }

    private static KbDocument doc(String docNo, String status, String visibility) {
        KbDocument doc = new KbDocument();
        doc.setDocNo(docNo);
        doc.setTitle("退换货政策");
        doc.setSourceType("POLICY");
        doc.setCategory("退换货");
        doc.setContent("七天无理由退货");
        doc.setSourceUrl("content/kb/refund.md");
        doc.setVersion(2);
        doc.setStatus(status);
        doc.setVisibility(visibility);
        doc.setEffectiveFrom(LocalDateTime.of(2026, 12, 1, 0, 0));
        doc.setUpdatedAt(LocalDateTime.of(2026, 12, 30, 12, 0));
        return doc;
    }

    @Test
    void getPublicSourceReturnsPublishedPublicDocument() {
        when(kbDocumentMapper.selectOne(any())).thenReturn(doc("KB-0001", "PUBLISHED", "PUBLIC"));
        KbSourceView view = service.getPublicSource("KB-0001");
        assertEquals("KB-0001", view.docNo());
        assertEquals("退换货政策", view.title());
        assertEquals(2, view.version());
        assertEquals("content/kb/refund.md", view.sourceUrl());
        assertEquals("七天无理由退货", view.content());
        assertEquals("2026-12-01T00:00:00+08:00", view.effectiveFrom());
    }

    @Test
    void getPublicSourceRejectsArchivedOrPrivateOrMissingDocument() {
        when(kbDocumentMapper.selectOne(any()))
                .thenReturn(doc("ACT-0004", "ARCHIVED", "PUBLIC"))
                .thenReturn(doc("KB-0009", "PUBLISHED", "INTERNAL"))
                .thenReturn(null);
        for (String docNo : new String[] {"ACT-0004", "KB-0009", "KB-9999"}) {
            ApiException ex = assertThrows(ApiException.class, () -> service.getPublicSource(docNo));
            assertEquals(ErrorCode.NOT_FOUND, ex.errorCode());
        }
    }
}
