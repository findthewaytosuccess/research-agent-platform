package com.reproproof.auth.dto;

import java.time.Instant;

public record UserProfile(Long id, String phone, Instant createdAt) {}
