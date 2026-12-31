package com.shopmind.catalog;

import com.shopmind.common.ApiResponse;
import com.shopmind.internal.KbQueryService;
import com.shopmind.internal.dto.KbSourceView;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/sources")
public class KbSourceController {

    private final KbQueryService kbQueryService;

    public KbSourceController(KbQueryService kbQueryService) {
        this.kbQueryService = kbQueryService;
    }

    @GetMapping("/{docNo}")
    public ApiResponse<KbSourceView> detail(@PathVariable String docNo) {
        return ApiResponse.ok(kbQueryService.getPublicSource(docNo));
    }
}
