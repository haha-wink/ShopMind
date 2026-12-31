package com.shopmind.web;

import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;

@Controller
public class SpaController {

    @GetMapping({"/", "/login", "/chat", "/products", "/products/{productId}",
            "/orders/{orderNo}", "/sources/{docNo}"})
    public String index() {
        return "forward:/index.html";
    }
}
