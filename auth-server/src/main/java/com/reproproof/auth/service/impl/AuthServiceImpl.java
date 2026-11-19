package com.reproproof.auth.service.impl;

import com.reproproof.auth.config.AuthProperties;
import com.reproproof.auth.dto.AuthRequests;
import com.reproproof.auth.dto.LoginResponse;
import com.reproproof.auth.dto.UserProfile;
import com.reproproof.auth.entity.UserAccount;
import com.reproproof.auth.exception.AuthException;
import com.reproproof.auth.mapper.SessionMapper;
import com.reproproof.auth.mapper.UserMapper;
import com.reproproof.auth.security.TokenCodec;
import com.reproproof.auth.service.AuthService;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Optional;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class AuthServiceImpl implements AuthService {
    private final UserMapper users;
    private final SessionMapper sessions;
    private final PasswordEncoder passwords;
    private final TokenCodec tokens;
    private final AuthProperties properties;
    private final Clock clock;
    private final String dummyPasswordHash;

    public AuthServiceImpl(UserMapper users, SessionMapper sessions, PasswordEncoder passwords,
                           TokenCodec tokens, AuthProperties properties, Clock clock) {
        this.users = users;
        this.sessions = sessions;
        this.passwords = passwords;
        this.tokens = tokens;
        this.properties = properties;
        this.clock = clock;
        this.dummyPasswordHash = passwords.encode(tokens.generate());
    }

    @Override
    @Transactional
    public UserProfile register(AuthRequests.Register request) {
        confirmPassword(request.password(), request.confirmPassword());
        String encoded = passwords.encode(request.password());
        try {
            users.insert(request.phone(), encoded, now());
        } catch (DuplicateKeyException exception) {
            throw new AuthException(HttpStatus.CONFLICT, "PHONE_ALREADY_REGISTERED", "该手机号已注册");
        }
        return profile(users.findByPhone(request.phone()));
    }

    @Override
    @Transactional
    public LoginResponse login(AuthRequests.Login request) {
        // Serialize login and password changes for the same account.
        UserAccount user = users.findByPhoneForUpdate(request.phone());
        String encoded = user == null ? dummyPasswordHash : user.passwordHash();
        boolean matches = passwords.matches(request.password(), encoded);
        if (user == null || !matches) {
            throw new AuthException(HttpStatus.UNAUTHORIZED, "INVALID_CREDENTIALS", "手机号或密码错误");
        }
        Instant issuedAt = clock.instant();
        Instant expiresAt = issuedAt.plus(properties.tokenTtl());
        String token = tokens.generate();
        sessions.deleteExpiredByUser(user.id(), utc(issuedAt));
        sessions.insert(tokens.hash(token), user.id(), utc(issuedAt), utc(expiresAt));
        return new LoginResponse(token, "Bearer", expiresAt, profile(user));
    }

    @Override
    public Optional<UserProfile> authenticate(String tokenHash) {
        return Optional.ofNullable(sessions.findActiveUser(tokenHash, now())).map(this::profile);
    }

    @Override
    @Transactional
    public void changePassword(long userId, String tokenHash, AuthRequests.ChangePassword request) {
        confirmPassword(request.newPassword(), request.confirmPassword());
        UserAccount user = users.findByIdForUpdate(userId);
        // Recheck after acquiring the lock in case another request revoked this session.
        UserAccount active = sessions.findActiveUser(tokenHash, now());
        if (user == null || active == null || active.id() != userId) {
            throw new AuthException(HttpStatus.UNAUTHORIZED, "UNAUTHENTICATED", "登录状态已失效，请重新登录");
        }
        if (!passwords.matches(request.oldPassword(), user.passwordHash())) {
            throw new AuthException(HttpStatus.BAD_REQUEST, "OLD_PASSWORD_INCORRECT", "旧密码错误");
        }
        if (request.oldPassword().equals(request.newPassword())) {
            throw new AuthException(HttpStatus.BAD_REQUEST, "PASSWORD_UNCHANGED", "新密码应与旧密码不同");
        }
        users.updatePassword(userId, passwords.encode(request.newPassword()), now());
        sessions.deleteByUser(userId);
    }

    @Override
    @Transactional
    public void logout(long userId, String tokenHash) {
        sessions.deleteByToken(tokenHash, userId);
    }

    private void confirmPassword(String password, String confirmation) {
        if (!password.equals(confirmation)) {
            throw new AuthException(HttpStatus.BAD_REQUEST, "PASSWORD_CONFIRMATION_MISMATCH", "两次输入的密码不一致");
        }
    }

    private UserProfile profile(UserAccount user) {
        return new UserProfile(user.id(), user.phone(), user.createdAt().toInstant(ZoneOffset.UTC));
    }

    private LocalDateTime now() {
        return utc(clock.instant());
    }

    private LocalDateTime utc(Instant instant) {
        return LocalDateTime.ofInstant(instant, ZoneOffset.UTC);
    }
}
