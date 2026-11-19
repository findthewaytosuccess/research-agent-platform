package com.reproproof.auth.dto;

import java.time.Instant;

public record LoginResponse(String accessToken, String tokenType, Instant expiresAt, UserProfile user) {
    @Override public String toString() { return "LoginResponse[redacted]"; }
}
