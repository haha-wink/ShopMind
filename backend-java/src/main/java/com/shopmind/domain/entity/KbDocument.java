package com.shopmind.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.LocalDateTime;
import lombok.Data;

@Data
@TableName("kb_document")
public class KbDocument {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String docNo;
    private String title;
    private String sourceType;
    private String category;
    private String content;
    private String contentHash;
    private String sourceUrl;
    private LocalDateTime effectiveFrom;
    private LocalDateTime effectiveUntil;
    private String visibility;
    private Integer chunkCount;
    private Integer version;
    private String status;
    private LocalDateTime publishedAt;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
