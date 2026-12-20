package com.travelagent.web.config;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import java.time.Duration;
import java.util.List;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

/**
 * Typed configuration ({@code app.*}). Secrets come from the environment only; the HMAC secret length is
 * enforced by {@link StartupChecks} so that its value can never appear in a binding error message.
 */
@Validated
@ConfigurationProperties(prefix = "app")
public record AppProperties(
        @Valid @NotNull @DefaultValue Agent agent,
        @Valid @NotNull @DefaultValue RateLimit rateLimit,
        boolean trustProxy,
        @DefaultValue("180m") Duration jobOwnershipTtl,
        @Valid @NotNull @DefaultValue Auth auth,
        @NotNull @DefaultValue Links links,
        @NotNull @DefaultValue Fares fares) {

    public record Agent(
            @DefaultValue("http://localhost:8000") @NotBlank String baseUrl,
            @NotBlank String hmacKeyId,
            String hmacSecret,
            @DefaultValue("3s") Duration connectTimeout,
            @DefaultValue("15s") Duration readTimeout) {

        /** Never print the secret. */
        @Override
        public String toString() {
            return "Agent[baseUrl=" + baseUrl + ", hmacKeyId=" + hmacKeyId + ", hmacSecret=***]";
        }
    }

    public record RateLimit(
            @DefaultValue("5") int submitsPerHour,
            @DefaultValue("120") int requestsPerMinute,
            @DefaultValue("10") int fareLinksPerHour) {
    }

    /** Hosts a fare book redirect may point to (exact match, case-insensitive). */
    public record Fares(@DefaultValue("links.duffel.com") List<String> bookHosts,
                        @DefaultValue("false") boolean replanEnabled) {
        public Fares {
            bookHosts = bookHosts == null ? List.of() : List.copyOf(bookHosts);
        }
    }

    public record Auth(
            @DefaultValue("false") boolean enabled,
            @DefaultValue("") String username,
            @DefaultValue("") String passwordBcrypt) {

        @Override
        public String toString() {
            return "Auth[enabled=" + enabled + ", username=" + username + ", passwordBcrypt=***]";
        }
    }

    public record Links(List<String> government, List<String> providers, List<String> commercial) {
        public Links {
            government = government == null ? List.of() : List.copyOf(government);
            providers = providers == null ? List.of() : List.copyOf(providers);
            commercial = commercial == null ? List.of() : List.copyOf(commercial);
        }
    }
}
