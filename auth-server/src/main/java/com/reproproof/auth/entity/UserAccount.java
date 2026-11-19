package com.reproproof.auth.entity;

import java.time.LocalDateTime;

public record UserAccount(Long id, String phone, String passwordHash, LocalDateTime createdAt) {
    @Override
    public String toString() {
        return "UserAccount[id=" + id + "]";
    }
}
