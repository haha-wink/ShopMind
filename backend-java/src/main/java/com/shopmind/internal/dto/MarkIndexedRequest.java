package com.shopmind.internal.dto;

public record MarkIndexedRequest(Integer chunkCount, String contentHash) {
}
