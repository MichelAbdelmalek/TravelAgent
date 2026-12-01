package com.travelagent.web.config;

import java.nio.charset.StandardCharsets;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.stereotype.Component;

/** Fails fast on weak configuration. Messages never contain secret values. */
@Component
public class StartupChecks implements InitializingBean {

    static final int MIN_SECRET_BYTES = 32;

    private final AppProperties props;

    public StartupChecks(AppProperties props) {
        this.props = props;
    }

    @Override
    public void afterPropertiesSet() {
        String secret = props.agent().hmacSecret();
        if (secret == null || secret.getBytes(StandardCharsets.UTF_8).length < MIN_SECRET_BYTES) {
            throw new IllegalStateException(
                    "AGENT_HMAC_SECRET must be set and at least " + MIN_SECRET_BYTES + " bytes long");
        }
        if (secret.startsWith("change-me")) {
            throw new IllegalStateException(
                    "AGENT_HMAC_SECRET still has the .env.example placeholder; run `make init` to generate one");
        }
        if (props.auth().enabled()
                && (props.auth().username().isBlank() || props.auth().passwordBcrypt().isBlank())) {
            throw new IllegalStateException(
                    "APP_AUTH_ENABLED=true requires APP_AUTH_USERNAME and APP_AUTH_PASSWORD_BCRYPT");
        }
        if (props.auth().enabled() && !props.auth().passwordBcrypt().startsWith("$2")) {
            throw new IllegalStateException("APP_AUTH_PASSWORD_BCRYPT must be a bcrypt hash");
        }
    }
}
