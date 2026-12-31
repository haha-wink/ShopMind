package com.shopmind.internal;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** P4 活动过期检查：定时将超过 endAt 的 ACTIVE 活动置为 ENDED，并归档对应 KB 文档。 */
@Component
public class ActivityExpireScheduler {

    private static final Logger logger = LoggerFactory.getLogger(ActivityExpireScheduler.class);

    private final ActivityQueryService activityQueryService;

    public ActivityExpireScheduler(ActivityQueryService activityQueryService) {
        this.activityQueryService = activityQueryService;
    }

    @Scheduled(fixedDelayString = "${shopmind.activity.expire-check-ms:60000}",
            initialDelayString = "${shopmind.activity.expire-check-ms:60000}")
    public void expireOverdue() {
        try {
            int expired = activityQueryService.expireOverdue();
            if (expired > 0) {
                logger.info("activity expire check marked {} activity(ies) as ENDED", expired);
            }
        } catch (Exception ex) {
            logger.warn("activity expire check failed: {}", ex.getMessage());
        }
    }
}
