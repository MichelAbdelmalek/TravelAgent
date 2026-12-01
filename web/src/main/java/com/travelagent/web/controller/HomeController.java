package com.travelagent.web.controller;

import com.travelagent.web.config.AppProperties;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;

@Controller
public class HomeController {

    private final AppProperties props;

    public HomeController(AppProperties props) {
        this.props = props;
    }

    @GetMapping("/")
    public String index() {
        return "index";
    }

    @GetMapping("/privacy")
    public String privacy() {
        return "privacy";
    }

    @GetMapping("/disclaimer")
    public String disclaimer() {
        return "disclaimer";
    }

    @GetMapping("/login")
    public String login() {
        return props.auth().enabled() ? "login" : "redirect:/";
    }
}
