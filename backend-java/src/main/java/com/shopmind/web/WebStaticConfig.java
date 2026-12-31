package com.shopmind.web;

import com.shopmind.config.ShopMindProperties;
import java.nio.file.Path;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.ResourceHandlerRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
public class WebStaticConfig implements WebMvcConfigurer {

    private final ShopMindProperties properties;

    public WebStaticConfig(ShopMindProperties properties) {
        this.properties = properties;
    }

    @Override
    public void addResourceHandlers(ResourceHandlerRegistry registry) {
        String dir = properties.getWebDistDir();
        if (dir == null || dir.isBlank()) {
            return;
        }
        String location = Path.of(dir).toAbsolutePath().normalize().toUri().toString();
        if (!location.endsWith("/")) {
            location = location + "/";
        }
        registry.addResourceHandler("/assets/**").addResourceLocations(location + "assets/");
        registry.addResourceHandler("/index.html", "/favicon.ico").addResourceLocations(location);
    }
}
