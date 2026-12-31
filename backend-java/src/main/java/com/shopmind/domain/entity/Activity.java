package com.shopmind.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.LocalDateTime;
import lombok.Data;

@Data
@TableName("activity")
public class Activity {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String activityNo;
    private String title;
    private String type;
    private String scope;
    private LocalDateTime startAt;
    private LocalDateTime endAt;
    private String status;
    private Integer version;
    private String source;
    private String sourceUrl;
    private String contentHash;
    private String description;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
