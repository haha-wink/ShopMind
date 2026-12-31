package com.shopmind.domain.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import lombok.Data;

@Data
@TableName("activity_rule")
public class ActivityRule {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long activityId;
    private String ruleType;
    private BigDecimal thresholdAmount;
    private BigDecimal discountAmount;
    private BigDecimal discountRate;
    private BigDecimal discountPrice;
    private BigDecimal maxDiscount;
    private BigDecimal shippingFee;
    private String category;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
