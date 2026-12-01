package com.travelagent.web.security;

import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.travelagent.web.AbstractWebTest;
import org.junit.jupiter.api.Test;

class SecurityHeadersTest extends AbstractWebTest {

    @Test
    void landingPageCarriesSecurityHeaders() throws Exception {
        mvc.perform(get("/").with(remoteAddr("10.20.0.1")))
                .andExpect(status().isOk())
                .andExpect(header().string("Content-Security-Policy", containsString("default-src 'self'")))
                .andExpect(header().string("Content-Security-Policy", containsString("script-src 'self'")))
                .andExpect(header().string("Content-Security-Policy", containsString("style-src 'self'")))
                .andExpect(header().string("Content-Security-Policy", containsString("frame-ancestors 'none'")))
                .andExpect(header().string("Content-Security-Policy", containsString("object-src 'none'")))
                .andExpect(header().string("X-Frame-Options", "DENY"))
                .andExpect(header().string("X-Content-Type-Options", "nosniff"))
                .andExpect(header().string("Referrer-Policy", "strict-origin-when-cross-origin"))
                .andExpect(header().string("Permissions-Policy", containsString("geolocation=()")));
    }

    @Test
    void pagesDoNotUseInlineScriptsStylesOrHandlers() throws Exception {
        for (String path : new String[] {"/", "/plan/new", "/privacy", "/disclaimer"}) {
            String html = mvc.perform(get(path).with(remoteAddr("10.20.0.2")))
                    .andExpect(status().isOk())
                    .andReturn().getResponse().getContentAsString();
            org.junit.jupiter.api.Assertions.assertFalse(
                    java.util.regex.Pattern.compile("<script(?![^>]*\\bsrc=)[^>]*>").matcher(html).find(),
                    "inline script in " + path);
            org.junit.jupiter.api.Assertions.assertFalse(html.contains("<style"), "inline style element in " + path);
            org.junit.jupiter.api.Assertions.assertFalse(
                    java.util.regex.Pattern.compile("\\sstyle=\"").matcher(html).find(), "style attribute in " + path);
            org.junit.jupiter.api.Assertions.assertFalse(
                    java.util.regex.Pattern.compile("\\son[a-z]+=\"").matcher(html).find(), "inline handler in " + path);
        }
    }
}
