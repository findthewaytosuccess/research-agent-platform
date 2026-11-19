package com.reproproof.auth.service;

import com.reproproof.auth.dto.AuthRequests;
import com.reproproof.auth.dto.LoginResponse;
import com.reproproof.auth.dto.UserProfile;
import java.util.Optional;

public interface AuthService {
    UserProfile register(AuthRequests.Register request);
    LoginResponse login(AuthRequests.Login request);
    Optional<UserProfile> authenticate(String tokenHash);
    void changePassword(long userId, String tokenHash, AuthRequests.ChangePassword request);
    void logout(long userId, String tokenHash);
}
