package com.shopmind.internal.dto;

public record IndexedResult(String docNo, int chunkCount, String contentHash) {
}
