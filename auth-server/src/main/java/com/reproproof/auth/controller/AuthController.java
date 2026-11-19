package com.reproproof.auth.controller;

import com.reproproof.auth.dto.AuthRequests;
import com.reproproof.auth.dto.LoginResponse;
import com.reproproof.auth.dto.UserProfile;
import com.reproproof.auth.service.AuthService;
import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/auth")
public class AuthController {
    private final AuthService auth;

    public AuthController(AuthService auth) {
        this.auth = auth;
    }

    @PostMapping("/register")
    @ResponseStatus(HttpStatus.CREATED)
    public UserProfile register(@Valid @RequestBody AuthRequests.Register request) {
        return auth.register(request);
    }

    @PostMapping("/login")
    public LoginResponse login(@Valid @RequestBody AuthRequests.Login request) {
        return auth.login(request);
    }

    @GetMapping("/me")
    public UserProfile me(@AuthenticationPrincipal UserProfile user) {
        return user;
    }

    @PutMapping("/password")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void changePassword(@AuthenticationPrincipal UserProfile user, Authentication authentication,
                               @Valid @RequestBody AuthRequests.ChangePassword request) {
        auth.changePassword(user.id(), (String) authentication.getCredentials(), request);
    }

    @PostMapping("/logout")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void logout(@AuthenticationPrincipal UserProfile user, Authentication authentication) {
        auth.logout(user.id(), (String) authentication.getCredentials());
    }
}
