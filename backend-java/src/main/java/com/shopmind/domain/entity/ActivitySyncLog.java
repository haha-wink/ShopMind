package com.shopmind.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.LocalDateTime;
import lombok.Data;

@Data
@TableName("activity_sync_log")
public class ActivitySyncLog {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String sourceFile;
    private String status;
    private String message;
    private LocalDateTime createdAt;
}
