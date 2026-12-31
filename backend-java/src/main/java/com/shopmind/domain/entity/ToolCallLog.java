package com.shopmind.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.time.LocalDateTime;
import lombok.Data;

@Data
@TableName("tool_call_log")
public class ToolCallLog {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String requestId;
    private Long conversationId;
    private Long userId;
    private String toolName;
    private String argsJson;
    private String resultSummary;
    private String status;
    private String errorCode;
    private Integer latencyMs;
    private LocalDateTime createdAt;
}
