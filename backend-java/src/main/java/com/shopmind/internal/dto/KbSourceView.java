package com.shopmind.internal.dto;

public record KbSourceView(String docNo, String title, String sourceType, String category, String content,
                           String sourceUrl, int version, String effectiveFrom, String effectiveUntil,
                           String updatedAt) {
}
