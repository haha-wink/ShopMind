package com.shopmind.common;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;

public final class TimeUtils {

    private static final DateTimeFormatter ISO_OFFSET = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ssXXX");
    private static final ZoneOffset SHANGHAI = ZoneOffset.ofHours(8);

    private TimeUtils() {
    }

    public static String iso(LocalDateTime time) {
        return time == null ? null : time.atOffset(SHANGHAI).format(ISO_OFFSET);
    }

    public static String money(BigDecimal amount) {
        return amount == null ? null : amount.setScale(2, RoundingMode.HALF_UP).toPlainString();
    }
}
