package com.reproproof.auth.config;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "auth")
public record AuthProperties(Duration tokenTtl) {
    public AuthProperties {
        if (tokenTtl == null || tokenTtl.isNegative() || tokenTtl.isZero()
                || tokenTtl.compareTo(Duration.ofDays(30)) > 0) {
            throw new IllegalArgumentException("auth.token-ttl must be positive and at most 30 days");
        }
    }
}
