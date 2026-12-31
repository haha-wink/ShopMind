package com.shopmind;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@MapperScan("com.shopmind.domain.mapper")
@ConfigurationPropertiesScan
@EnableScheduling
public class ShopMindApplication {

    public static void main(String[] args) {
        SpringApplication.run(ShopMindApplication.class, args);
    }
}
