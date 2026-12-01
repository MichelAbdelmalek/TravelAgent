package com.travelagent.web.config;

import com.travelagent.web.security.ClientIpResolver;
import com.travelagent.web.security.RateLimitFilter;
import jakarta.servlet.DispatcherType;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.core.userdetails.User;
import org.springframework.security.core.userdetails.UserDetails;
import org.springframework.security.core.userdetails.UserDetailsService;
import org.springframework.security.provisioning.InMemoryUserDetailsManager;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.csrf.CsrfFilter;
import org.springframework.security.web.header.writers.ReferrerPolicyHeaderWriter.ReferrerPolicy;

/**
 * CSRF on (session-backed token, added automatically by Thymeleaf th:action forms), strict CSP without
 * inline scripts or styles, clickjacking/sniffing/referrer/permissions headers, session fixation protection,
 * rate limiting, and an optional form login for deployments that must not be open.
 */
@Configuration
@EnableWebSecurity
public class SecurityConfig {

    static final String CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            + "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
            + "frame-ancestors 'none'";

    @Bean
    public SecurityFilterChain securityFilterChain(HttpSecurity http, AppProperties props,
                                                   ClientIpResolver ipResolver,
                                                   @org.springframework.beans.factory.annotation.Value("${server.servlet.session.cookie.secure:false}")
                                                   boolean cookieSecure) throws Exception {
        http
                .csrf(Customizer.withDefaults())
                .headers(h -> {
                    h.contentSecurityPolicy(c -> c.policyDirectives(CSP));
                    h.frameOptions(f -> f.deny());
                    h.referrerPolicy(r -> r.policy(ReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN));
                    h.permissionsPolicyHeader(p -> p.policy("geolocation=(), camera=(), microphone=()"));
                    h.contentTypeOptions(Customizer.withDefaults());
                    if (cookieSecure) {
                        h.httpStrictTransportSecurity(s -> s.maxAgeInSeconds(31_536_000));
                    } else {
                        h.httpStrictTransportSecurity(s -> s.disable());
                    }
                    h.cacheControl(Customizer.withDefaults());
                })
                .sessionManagement(s -> s.sessionFixation(f -> f.migrateSession()))
                .addFilterAfter(new RateLimitFilter(props.rateLimit(), ipResolver), CsrfFilter.class);

        if (props.auth().enabled()) {
            http.authorizeHttpRequests(a -> a
                            .dispatcherTypeMatchers(DispatcherType.ERROR, DispatcherType.FORWARD).permitAll()
                            .requestMatchers("/webjars/**", "/css/**", "/js/**", "/actuator/health", "/error",
                                    "/login", "/privacy", "/disclaimer").permitAll()
                            .anyRequest().authenticated())
                    .formLogin(f -> f.loginPage("/login").permitAll())
                    .logout(l -> l.logoutSuccessUrl("/login?logout").permitAll());
        } else {
            http.authorizeHttpRequests(a -> a.anyRequest().permitAll());
        }
        return http.build();
    }

    /**
     * Always defined so that Boot never generates a random default user (and logs its password).
     * Contains exactly one user when authentication is enabled, none otherwise.
     */
    @Bean
    public UserDetailsService userDetailsService(AppProperties props) {
        if (!props.auth().enabled()) {
            return new InMemoryUserDetailsManager();
        }
        UserDetails user = User.withUsername(props.auth().username())
                .password("{bcrypt}" + props.auth().passwordBcrypt())
                .roles("USER")
                .build();
        return new InMemoryUserDetailsManager(user);
    }
}
