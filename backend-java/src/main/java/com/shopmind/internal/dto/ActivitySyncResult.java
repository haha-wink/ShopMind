package com.shopmind.internal.dto;

import java.util.List;

public record ActivitySyncResult(int scanned, int created, int updated, int unchanged, int failed,
                                 int archived, List<String> docsChanged, List<String> errors,
                                 String syncedAt) {
}
