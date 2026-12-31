package com.shopmind.internal.dto;

import java.util.List;

public record ActivityQuoteView(String serverTime, String amount, String productId,
                                ActivityQuoteItem best, ActivityQuoteItem nearest,
                                List<ActivityQuoteItem> items) {
}
