package com.travelagent.web.security;

import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import com.travelagent.web.config.AppProperties;
import com.travelagent.web.session.JobOwnershipRegistry;
import io.github.bucket4j.Bandwidth;
import io.github.bucket4j.Bucket;
import io.github.bucket4j.ConsumptionProbe;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Optional;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Per-IP request limit, and an hourly limit on plan submissions (POST /plan) per IP and per owner token.
 * Each plan costs real LLM compute, so this is the main denial-of-wallet control. Static assets are not
 * counted. Not a Spring bean: it is added to the security filter chain explicitly (see SecurityConfig).
 */
public class RateLimitFilter extends OncePerRequestFilter {

    private static final java.util.regex.Pattern FARE_BOOK_PATH = java.util.regex.Pattern.compile("^/plans/[^/]+/fares/[^/]+/book$");

    private static final java.util.regex.Pattern REPLAN_PATH = java.util.regex.Pattern.compile("^/plans/[^/]+/picks/[^/]+/replan$");

    private final AppProperties.RateLimit limits;
    private final ClientIpResolver ips;
    private final Cache<String, Bucket> buckets = Caffeine.newBuilder()
            .expireAfterAccess(Duration.ofHours(2))
            .maximumSize(100_000)
            .build();

    public RateLimitFilter(AppProperties.RateLimit limits, ClientIpResolver ips) {
        this.limits = limits;
        this.ips = ips;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String path = pathOf(request);
        return path.startsWith("/webjars/") || path.startsWith("/css/") || path.startsWith("/js/")
                || path.startsWith("/actuator/") || path.equals("/favicon.ico");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String ip = ips.resolve(request);

        ConsumptionProbe general = bucket("ip:" + ip, limits.requestsPerMinute(), Duration.ofMinutes(1))
                .tryConsumeAndReturnRemaining(1);
        if (!general.isConsumed()) {
            reject(request, response, general);
            return;
        }

        boolean post = "POST".equalsIgnoreCase(request.getMethod());
        if (post && (pathOf(request).equals("/plan") || REPLAN_PATH.matcher(pathOf(request)).matches())
                && !consumeSubmit(request, response, ip)) {
            return;
        }
        if ("POST".equalsIgnoreCase(request.getMethod()) && FARE_BOOK_PATH.matcher(pathOf(request)).matches()) {
            ConsumptionProbe fare = bucket("fare-ip:" + ip, limits.fareLinksPerHour(), Duration.ofHours(1))
                    .tryConsumeAndReturnRemaining(1);
            if (!fare.isConsumed()) {
                response.setHeader("Referrer-Policy", "no-referrer");
                reject(request, response, fare);
                return;
            }
        }
        chain.doFilter(request, response);
    }

    /** One plan submission (a new plan or a re-plan) against the per-IP and per-owner hourly buckets. */
    private boolean consumeSubmit(HttpServletRequest request, HttpServletResponse response, String ip)
            throws IOException {
        ConsumptionProbe byIp = bucket("submit-ip:" + ip, limits.submitsPerHour(), Duration.ofHours(1))
                .tryConsumeAndReturnRemaining(1);
        if (!byIp.isConsumed()) {
            reject(request, response, byIp);
            return false;
        }
        Optional<String> owner = JobOwnershipRegistry.existingOwnerToken(request.getSession(false));
        if (owner.isPresent()) {
            ConsumptionProbe byOwner = bucket("submit-owner:" + owner.get(), limits.submitsPerHour(),
                    Duration.ofHours(1)).tryConsumeAndReturnRemaining(1);
            if (!byOwner.isConsumed()) {
                reject(request, response, byOwner);
                return false;
            }
        }
        return true;
    }

    private Bucket bucket(String key, int capacity, Duration period) {
        return buckets.get(key, k -> Bucket.builder()
                .addLimit(Bandwidth.builder().capacity(capacity).refillIntervally(capacity, period).build())
                .build());
    }

    private void reject(HttpServletRequest request, HttpServletResponse response, ConsumptionProbe probe)
            throws IOException {
        long retryAfter = Math.max(1, (probe.getNanosToWaitForRefill() + 999_999_999L) / 1_000_000_000L);
        response.setStatus(429);
        response.setHeader("Retry-After", Long.toString(retryAfter));
        response.setHeader("Cache-Control", "no-store");
        String path = pathOf(request);
        if (path.endsWith(".json")) {
            response.setContentType("application/json");
            response.setCharacterEncoding(StandardCharsets.UTF_8.name());
            response.getWriter().write("{\"error\":\"rate_limited\",\"retry_after_seconds\":" + retryAfter + "}");
        } else {
            response.setContentType("text/html");
            response.setCharacterEncoding(StandardCharsets.UTF_8.name());
            response.getWriter().write("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"/>"
                    + "<title>Too many requests</title></head><body><main>"
                    + "<h1>Slow down a little</h1>"
                    + "<p>You have made too many requests. Please wait about " + retryAfter
                    + " seconds and try again.</p><p><a href=\"/\">Back to the start page</a></p>"
                    + "</main></body></html>");
        }
    }

    private static String pathOf(HttpServletRequest request) {
        String uri = request.getRequestURI();
        String ctx = request.getContextPath();
        return ctx != null && !ctx.isEmpty() && uri.startsWith(ctx) ? uri.substring(ctx.length()) : uri;
    }
}
