package com.travelagent.web.security;

import com.travelagent.web.config.AppProperties;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * Determines the client IP for rate limiting. X-Forwarded-For is honoured ONLY when app.trust-proxy=true
 * (i.e. the app sits behind a reverse proxy that overwrites the header); otherwise it is ignored so that
 * clients cannot evade limits by spoofing it.
 */
@Component
public class ClientIpResolver {

    private final boolean trustProxy;

    @Autowired
    public ClientIpResolver(AppProperties props) {
        this.trustProxy = props.trustProxy();
    }

    public ClientIpResolver(boolean trustProxy) {
        this.trustProxy = trustProxy;
    }

    public String resolve(HttpServletRequest request) {
        if (trustProxy) {
            String xff = request.getHeader("X-Forwarded-For");
            if (xff != null && !xff.isBlank()) {
                // Use the RIGHT-most entry: it is the address appended by our own (single, trusted) reverse
                // proxy. Left-most entries are client-controlled and can be spoofed to evade rate limits.
                String[] parts = xff.split(",");
                String last = parts[parts.length - 1].trim();
                if (!last.isEmpty() && last.length() <= 45 && last.matches("[0-9a-fA-F:.]+")) {
                    return last;
                }
            }
        }
        String remote = request.getRemoteAddr();
        return remote == null ? "unknown" : remote;
    }
}
