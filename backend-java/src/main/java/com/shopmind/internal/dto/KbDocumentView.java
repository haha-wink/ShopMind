package com.shopmind.internal.dto;

public record KbDocumentView(String docId, String docNo, String title, String sourceType, String category,
                             String content, String contentHash, String sourceUrl, String effectiveFrom,
                             String effectiveUntil, String visibility, int version, String status,
                             String updatedAt) {
}
