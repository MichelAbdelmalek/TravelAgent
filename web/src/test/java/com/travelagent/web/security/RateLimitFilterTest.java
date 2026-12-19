package com.travelagent.web.security;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.travelagent.web.config.AppProperties;
import jakarta.servlet.ServletException;
import java.io.IOException;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class RateLimitFilterTest {

    private static MockHttpServletRequest request(String method, String path, String remote) {
        MockHttpServletRequest r = new MockHttpServletRequest(method, path);
        r.setRemoteAddr(remote);
        return r;
    }

    private static int status(RateLimitFilter f, MockHttpServletRequest req) throws ServletException, IOException {
        MockHttpServletResponse res = new MockHttpServletResponse();
        f.doFilter(req, res, new MockFilterChain());
        return res.getStatus();
    }

    @Test
    void submitsPerHourAreLimitedPerIp() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(2, 1000, 10), new ClientIpResolver(false));
        assertEquals(200, status(f, request("POST", "/plan", "10.0.0.1")));
        assertEquals(200, status(f, request("POST", "/plan", "10.0.0.1")));

        MockHttpServletResponse res = new MockHttpServletResponse();
        f.doFilter(request("POST", "/plan", "10.0.0.1"), res, new MockFilterChain());
        assertEquals(429, res.getStatus());
        assertNotNull(res.getHeader("Retry-After"));
        assertTrue(Long.parseLong(res.getHeader("Retry-After")) >= 1);

        // another client is unaffected
        assertEquals(200, status(f, request("POST", "/plan", "10.0.0.2")));
    }

    @Test
    void replanCountsAsSubmit() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(2, 1000, 10), new ClientIpResolver(false));
        assertEquals(200, status(f, request("POST", "/plans/abc/picks/fp_4/replan", "10.0.3.1")));
        assertEquals(200, status(f, request("POST", "/plans/abc/picks/fp_5/replan", "10.0.3.1")));
        assertEquals(429, status(f, request("POST", "/plan", "10.0.3.1")));
    }

    @Test
    void otherRoutesAreNotSubjectToTheSubmitLimit() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(1, 1000, 10), new ClientIpResolver(false));
        for (int i = 0; i < 5; i++) {
            assertEquals(200, status(f, request("GET", "/plan/new", "10.0.1.1")));
        }
    }

    @Test
    void generalRequestsPerMinuteAreLimited() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(5, 3, 10), new ClientIpResolver(false));
        for (int i = 0; i < 3; i++) {
            assertEquals(200, status(f, request("GET", "/", "10.0.2.1")));
        }
        assertEquals(429, status(f, request("GET", "/", "10.0.2.1")));
    }

    @Test
    void jsonRoutesGetJsonErrors() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(5, 1, 10), new ClientIpResolver(false));
        status(f, request("GET", "/plans/x/status.json", "10.0.3.1"));
        MockHttpServletResponse res = new MockHttpServletResponse();
        f.doFilter(request("GET", "/plans/x/status.json", "10.0.3.1"), res, new MockFilterChain());
        assertEquals(429, res.getStatus());
        assertTrue(res.getContentType().startsWith("application/json"));
        assertTrue(res.getContentAsString().contains("rate_limited"));
    }

    @Test
    void staticAssetsAreNotCounted() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(5, 1, 10), new ClientIpResolver(false));
        for (int i = 0; i < 10; i++) {
            assertEquals(200, status(f, request("GET", "/css/app.css", "10.0.4.1")));
            assertEquals(200, status(f, request("GET", "/webjars/bootstrap/css/bootstrap.min.css", "10.0.4.1")));
        }
    }

    @Test
    void forwardedForIsIgnoredUnlessProxyIsTrusted() throws Exception {
        // Not trusted: rotating X-Forwarded-For does not evade the limit.
        RateLimitFilter untrusted = new RateLimitFilter(new AppProperties.RateLimit(5, 2, 10), new ClientIpResolver(false));
        for (int i = 0; i < 2; i++) {
            MockHttpServletRequest r = request("GET", "/", "10.0.5.1");
            r.addHeader("X-Forwarded-For", "9.9.9." + i);
            assertEquals(200, status(untrusted, r));
        }
        MockHttpServletRequest spoofed = request("GET", "/", "10.0.5.1");
        spoofed.addHeader("X-Forwarded-For", "9.9.9.200");
        assertEquals(429, status(untrusted, spoofed));

        // Trusted proxy: the forwarded client address is the bucket key.
        RateLimitFilter trusted = new RateLimitFilter(new AppProperties.RateLimit(5, 1, 10), new ClientIpResolver(true));
        MockHttpServletRequest a = request("GET", "/", "10.0.5.9");
        a.addHeader("X-Forwarded-For", "8.8.8.1");
        MockHttpServletRequest b = request("GET", "/", "10.0.5.9");
        b.addHeader("X-Forwarded-For", "8.8.8.2");
        assertEquals(200, status(trusted, a));
        assertEquals(200, status(trusted, b));
    }

    @Test
    void ipResolverRejectsGarbageForwardedValues() {
        ClientIpResolver r = new ClientIpResolver(true);
        MockHttpServletRequest req = request("GET", "/", "10.0.6.1");
        req.addHeader("X-Forwarded-For", "1.2.3.4, <script>");
        assertEquals("10.0.6.1", r.resolve(req));
    }

    @Test
    void ipResolverUsesRightMostEntryAddedByTrustedProxy() {
        ClientIpResolver r = new ClientIpResolver(true);
        MockHttpServletRequest req = request("GET", "/", "10.0.6.1");
        // Client spoofs a left-most value; our proxy appends the real client address on the right.
        req.addHeader("X-Forwarded-For", "6.6.6.6, 203.0.113.7");
        assertEquals("203.0.113.7", r.resolve(req));
    }

    @Test
    void eleventh_post_in_an_hour_is_429() throws Exception {
        RateLimitFilter f = new RateLimitFilter(new AppProperties.RateLimit(5, 1000, 10), new ClientIpResolver(false));
        for (int i = 0; i < 10; i++) {
            assertEquals(200, status(f, request("POST", "/plans/abc/fares/fp_1/book", "10.9.0.1")));
        }
        MockHttpServletResponse limited = new MockHttpServletResponse();
        f.doFilter(request("POST", "/plans/abc/fares/fp_2/book", "10.9.0.1"), limited, new MockFilterChain());
        assertEquals(429, limited.getStatus());
        assertEquals("no-referrer", limited.getHeader("Referrer-Policy"));
        assertEquals(200, status(f, request("POST", "/plans/abc/fares/fp_1/book", "10.9.0.2")));
        assertEquals(200, status(f, request("GET", "/plans/abc", "10.9.0.1")));
    }
}
