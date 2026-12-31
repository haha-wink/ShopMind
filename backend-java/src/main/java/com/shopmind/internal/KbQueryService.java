package com.shopmind.internal;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.shopmind.common.ApiException;
import com.shopmind.common.ErrorCode;
import com.shopmind.common.TimeUtils;
import com.shopmind.domain.entity.KbDocument;
import com.shopmind.domain.mapper.KbDocumentMapper;
import com.shopmind.internal.dto.IndexedResult;
import com.shopmind.internal.dto.KbDocumentView;
import com.shopmind.internal.dto.KbSourceView;
import com.shopmind.internal.dto.MarkIndexedRequest;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Set;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

@Service
public class KbQueryService {

    private static final Set<String> STATUSES = Set.of("DRAFT", "PUBLISHED", "ARCHIVED", "ALL");
    private static final ZoneOffset SHANGHAI = ZoneOffset.ofHours(8);

    private final KbDocumentMapper kbDocumentMapper;

    public KbQueryService(KbDocumentMapper kbDocumentMapper) {
        this.kbDocumentMapper = kbDocumentMapper;
    }

    public List<KbDocumentView> list(String status, String updatedSince) {
        String resolvedStatus = StringUtils.hasText(status) ? status.trim().toUpperCase() : "PUBLISHED";
        if (!STATUSES.contains(resolvedStatus)) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "status 取值不合法");
        }
        LambdaQueryWrapper<KbDocument> wrapper = new LambdaQueryWrapper<>();
        if (!"ALL".equals(resolvedStatus)) {
            wrapper.eq(KbDocument::getStatus, resolvedStatus);
        }
        if (StringUtils.hasText(updatedSince)) {
            LocalDateTime since;
            try {
                since = OffsetDateTime.parse(updatedSince.trim()).atZoneSameInstant(SHANGHAI).toLocalDateTime();
            } catch (DateTimeParseException ex) {
                throw new ApiException(ErrorCode.VALIDATION_FAILED, "updatedSince 需为 ISO-8601 时间");
            }
            wrapper.ge(KbDocument::getUpdatedAt, since);
        }
        wrapper.orderByAsc(KbDocument::getUpdatedAt).orderByAsc(KbDocument::getId);
        return kbDocumentMapper.selectList(wrapper).stream()
                .map(doc -> new KbDocumentView(String.valueOf(doc.getId()), doc.getDocNo(), doc.getTitle(),
                        doc.getSourceType(), doc.getCategory(), doc.getContent(), doc.getContentHash(),
                        doc.getSourceUrl(), TimeUtils.iso(doc.getEffectiveFrom()),
                        TimeUtils.iso(doc.getEffectiveUntil()),
                        StringUtils.hasText(doc.getVisibility()) ? doc.getVisibility() : "PUBLIC",
                        doc.getVersion() == null ? 0 : doc.getVersion(), doc.getStatus(),
                        TimeUtils.iso(doc.getUpdatedAt())))
                .toList();
    }

    public KbSourceView getPublicSource(String docNo) {
        String key = StringUtils.hasText(docNo) ? docNo.trim() : "";
        KbDocument doc = kbDocumentMapper.selectOne(new LambdaQueryWrapper<KbDocument>()
                .eq(KbDocument::getDocNo, key));
        boolean publicVisible = !StringUtils.hasText(doc == null ? null : doc.getVisibility())
                || "PUBLIC".equalsIgnoreCase(doc.getVisibility());
        if (doc == null || !"PUBLISHED".equalsIgnoreCase(doc.getStatus()) || !publicVisible) {
            throw new ApiException(ErrorCode.NOT_FOUND, "文档不存在");
        }
        return new KbSourceView(doc.getDocNo(), doc.getTitle(), doc.getSourceType(), doc.getCategory(),
                doc.getContent(), doc.getSourceUrl(), doc.getVersion() == null ? 1 : doc.getVersion(),
                TimeUtils.iso(doc.getEffectiveFrom()), TimeUtils.iso(doc.getEffectiveUntil()),
                TimeUtils.iso(doc.getUpdatedAt()));
    }

    public IndexedResult markIndexed(String docNo, MarkIndexedRequest request) {
        if (request == null || request.chunkCount() == null || request.chunkCount() < 0) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "chunkCount 不能为空且不能小于 0");
        }
        String hash = request.contentHash() == null ? "" : request.contentHash().trim();
        if (hash.length() > 64) {
            throw new ApiException(ErrorCode.VALIDATION_FAILED, "contentHash 长度不能超过 64");
        }
        KbDocument doc = kbDocumentMapper.selectOne(new LambdaQueryWrapper<KbDocument>()
                .eq(KbDocument::getDocNo, docNo));
        if (doc == null) {
            throw new ApiException(ErrorCode.NOT_FOUND, "文档不存在");
        }
        KbDocument update = new KbDocument();
        update.setId(doc.getId());
        update.setChunkCount(request.chunkCount());
        update.setContentHash(hash);
        kbDocumentMapper.updateById(update);
        return new IndexedResult(doc.getDocNo(), request.chunkCount(), hash);
    }
}
