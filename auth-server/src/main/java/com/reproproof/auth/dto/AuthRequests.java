package com.reproproof.auth.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

public final class AuthRequests {
    private AuthRequests() {}

    public record Register(
            @NotBlank @Pattern(regexp = "^1[3-9][0-9]{9}$", message = "请输入中国大陆11位手机号") String phone,
            @NotBlank @Size(min = 8, max = 128, message = "密码长度应为8到128个字符") String password,
            @NotBlank @Size(max = 128) String confirmPassword) {
        @Override public String toString() { return "Register[redacted]"; }
    }

    public record Login(
            @NotBlank @Pattern(regexp = "^1[3-9][0-9]{9}$", message = "请输入中国大陆11位手机号") String phone,
            @NotBlank @Size(min = 8, max = 128) String password) {
        @Override public String toString() { return "Login[redacted]"; }
    }

    public record ChangePassword(
            @NotBlank @Size(min = 8, max = 128) String oldPassword,
            @NotBlank @Size(min = 8, max = 128, message = "密码长度应为8到128个字符") String newPassword,
            @NotBlank @Size(max = 128) String confirmPassword) {
        @Override public String toString() { return "ChangePassword[redacted]"; }
    }
}
