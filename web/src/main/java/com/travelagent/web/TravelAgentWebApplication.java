package com.travelagent.web;

import com.travelagent.web.config.AppProperties;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.EnableConfigurationProperties;

@SpringBootApplication
@EnableConfigurationProperties(AppProperties.class)
public class TravelAgentWebApplication {

    public static void main(String[] args) {
        SpringApplication.run(TravelAgentWebApplication.class, args);
    }
}
