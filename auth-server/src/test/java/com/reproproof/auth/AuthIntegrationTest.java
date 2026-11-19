package com.reproproof.auth;

import com.jayway.jsonpath.JsonPath;
import com.reproproof.auth.dto.AuthRequests;
import com.reproproof.auth.exception.AuthException;
import com.reproproof.auth.security.TokenCodec;
import com.reproproof.auth.service.AuthService;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.ActiveProfiles;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles("test")
class AuthIntegrationTest {
    private static final String PHONE = "13800138000";
    private static final String PASSWORD = "initial-pass-123";
    private static final String NEW_PASSWORD = "updated-pass-456";
    private static final HttpClient HTTP = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();

    @LocalServerPort int port;
    @Autowired JdbcTemplate jdbc;
    @Autowired PasswordEncoder passwords;
    @Autowired TokenCodec tokens;
    @Autowired AuthService auth;

    @BeforeEach
    void clearDatabase() {
        jdbc.update("DELETE FROM auth_session");
        jdbc.update("DELETE FROM app_user");
    }

    @Test
    void registrationStoresHashAndPreventsDuplicates() throws Exception {
        var response = register(PHONE, PASSWORD);
        assertThat(response.statusCode()).isEqualTo(201);
        assertThat(JsonPath.<String>read(response.body(), "$.phone")).isEqualTo(PHONE);
        assertThat(response.body()).doesNotContain("password", PASSWORD);
        String hash = jdbc.queryForObject("SELECT password_hash FROM app_user", String.class);
        assertThat(hash).isNotEqualTo(PASSWORD);
        assertThat(passwords.matches(PASSWORD, hash)).isTrue();
        assertThat(register(PHONE, PASSWORD).statusCode()).isEqualTo(409);
    }

    @Test
    void loginProtectsProfileAndLogoutRevokesOnlyCurrentSession() throws Exception {
        register(PHONE, PASSWORD);
        assertThat(request("GET", "/me", null, null).statusCode()).isEqualTo(401);
        String first = login(PHONE, PASSWORD);
        String second = login(PHONE, PASSWORD);
        assertThat(first).isNotEqualTo(second);
        assertThat(request("GET", "/me", null, first).statusCode()).isEqualTo(200);
        assertThat(jdbc.queryForList("SELECT token_hash FROM auth_session", String.class))
                .contains(tokens.hash(first)).doesNotContain(first);
        assertThat(request("POST", "/logout", null, first).statusCode()).isEqualTo(204);
        assertThat(request("GET", "/me", null, first).statusCode()).isEqualTo(401);
        assertThat(request("GET", "/me", null, second).statusCode()).isEqualTo(200);
    }

    @Test
    void passwordChangeValidatesOldPasswordAndRevokesEverySession() throws Exception {
        register(PHONE, PASSWORD);
        String first = login(PHONE, PASSWORD);
        String second = login(PHONE, PASSWORD);
        assertThat(changePassword(first, "wrong-pass", NEW_PASSWORD).statusCode()).isEqualTo(400);
        assertThat(changePassword(first, PASSWORD, PASSWORD).statusCode()).isEqualTo(400);
        assertThat(request("GET", "/me", null, first).statusCode()).isEqualTo(200);
        assertThat(changePassword(first, PASSWORD, NEW_PASSWORD).statusCode()).isEqualTo(204);
        assertThat(request("GET", "/me", null, first).statusCode()).isEqualTo(401);
        assertThat(request("GET", "/me", null, second).statusCode()).isEqualTo(401);
        assertThat(request("POST", "/login", loginBody(PHONE, PASSWORD), null).statusCode()).isEqualTo(401);
        assertThat(request("GET", "/me", null, login(PHONE, NEW_PASSWORD)).statusCode()).isEqualTo(200);
    }

    @Test
    void rejectsMissingMalformedForgedAndExpiredTokens() throws Exception {
        register(PHONE, PASSWORD);
        assertThat(request("GET", "/me", null, "bad-token").statusCode()).isEqualTo(401);
        assertThat(request("GET", "/me", null, tokens.generate()).statusCode()).isEqualTo(401);
        String token = login(PHONE, PASSWORD);
        jdbc.update("UPDATE auth_session SET expires_at = ?", java.sql.Timestamp.valueOf("2000-01-01 00:00:00"));
        assertThat(request("GET", "/me", null, token).statusCode()).isEqualTo(401);
    }

    @Test
    void badCredentialsHaveSameResponseForUnknownPhoneAndWrongPassword() throws Exception {
        register(PHONE, PASSWORD);
        var wrong = request("POST", "/login", loginBody(PHONE, "wrong-password"), null);
        var unknown = request("POST", "/login", loginBody("13900139000", PASSWORD), null);
        assertThat(wrong.statusCode()).isEqualTo(401);
        assertThat(unknown.statusCode()).isEqualTo(401);
        assertThat(wrong.body()).isEqualTo(unknown.body());
    }

    @Test
    void validatesInputConfirmationAndPreservesUnicodePasswords() throws Exception {
        assertThat(register("123", PASSWORD).statusCode()).isEqualTo(400);
        assertThat(register(PHONE, "short").statusCode()).isEqualTo(400);
        assertThat(register(PHONE, "x".repeat(129)).statusCode()).isEqualTo(400);
        assertThat(request("POST", "/register", "{}", null).statusCode()).isEqualTo(400);
        assertThat(request("POST", "/register", "{", null).statusCode()).isEqualTo(400);
        String mismatch = "{\"phone\":\"" + PHONE + "\",\"password\":\"" + PASSWORD
                + "\",\"confirmPassword\":\"different-pass\"}";
        assertThat(request("POST", "/register", mismatch, null).statusCode()).isEqualTo(400);
        String unicode = " 密码示例abcdefgh ";
        assertThat(register(PHONE, unicode).statusCode()).isEqualTo(201);
        assertThat(request("GET", "/me", null, login(PHONE, unicode)).statusCode()).isEqualTo(200);
        String token = login(PHONE, unicode);
        String invalidChange = "{\"oldPassword\":\"" + unicode + "\",\"newPassword\":\""
                + NEW_PASSWORD + "\",\"confirmPassword\":\"different-pass\"}";
        assertThat(request("PUT", "/password", invalidChange, token).statusCode()).isEqualTo(400);
        assertThat(request("GET", "/me", null, token).statusCode()).isEqualTo(200);
    }

    @Test
    void preventsConcurrentDuplicateRegistration() throws Exception {
        var pool = Executors.newFixedThreadPool(2);
        try {
            Callable<Integer> register = () -> register(PHONE, PASSWORD).statusCode();
            var results = pool.invokeAll(List.of(register, register));
            assertThat(List.of(results.get(0).get(), results.get(1).get())).containsExactlyInAnyOrder(201, 409);
            assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM app_user", Long.class)).isEqualTo(1L);
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void staleAuthenticatedRequestCannotChangePasswordAfterRevocation() throws Exception {
        register(PHONE, PASSWORD);
        String token = login(PHONE, PASSWORD);
        Long id = jdbc.queryForObject("SELECT id FROM app_user", Long.class);
        request("POST", "/logout", null, token);
        assertThatThrownBy(() -> auth.changePassword(id, tokens.hash(token),
                new AuthRequests.ChangePassword(PASSWORD, NEW_PASSWORD, NEW_PASSWORD)))
                .isInstanceOf(AuthException.class);
        assertThat(request("GET", "/me", null, login(PHONE, PASSWORD)).statusCode()).isEqualTo(200);
    }

    @Test
    void accountAndTokensAreScopedAndResponsesAreNotCacheable() throws Exception {
        register(PHONE, PASSWORD);
        register("13900139000", PASSWORD);
        String first = login(PHONE, PASSWORD);
        String other = login("13900139000", PASSWORD);
        var profile = request("GET", "/me", null, first);
        assertThat(profile.headers().firstValue("Cache-Control").orElse("")).contains("no-store");
        assertThat(profile.headers().firstValue("Set-Cookie")).isEmpty();
        changePassword(first, PASSWORD, NEW_PASSWORD);
        assertThat(request("GET", "/me", null, other).statusCode()).isEqualTo(200);
    }

    @Test
    void concurrentOldPasswordLoginCannotLeaveAValidSessionAfterPasswordChange() throws Exception {
        register(PHONE, PASSWORD);
        String current = login(PHONE, PASSWORD);
        var pool = Executors.newFixedThreadPool(2);
        try {
            Callable<HttpResponse<String>> oldLogin = () -> request("POST", "/login", loginBody(PHONE, PASSWORD), null);
            Callable<HttpResponse<String>> change = () -> changePassword(current, PASSWORD, NEW_PASSWORD);
            var results = pool.invokeAll(List.of(oldLogin, change));
            var loginResult = results.get(0).get();
            assertThat(results.get(1).get().statusCode()).isEqualTo(204);
            assertThat(loginResult.statusCode()).isIn(200, 401);
            if (loginResult.statusCode() == 200) {
                String issued = JsonPath.read(loginResult.body(), "$.accessToken");
                assertThat(request("GET", "/me", null, issued).statusCode()).isEqualTo(401);
            }
            assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM auth_session", Long.class)).isZero();
        } finally {
            pool.shutdownNow();
        }
    }

    private HttpResponse<String> register(String phone, String password) throws Exception {
        return request("POST", "/register", "{\"phone\":\"" + phone + "\",\"password\":\"" + password
                + "\",\"confirmPassword\":\"" + password + "\"}", null);
    }

    private String login(String phone, String password) throws Exception {
        var response = request("POST", "/login", loginBody(phone, password), null);
        assertThat(response.statusCode()).isEqualTo(200);
        return JsonPath.read(response.body(), "$.accessToken");
    }

    private String loginBody(String phone, String password) {
        return "{\"phone\":\"" + phone + "\",\"password\":\"" + password + "\"}";
    }

    private HttpResponse<String> changePassword(String token, String oldPassword, String newPassword) throws Exception {
        String body = "{\"oldPassword\":\"" + oldPassword + "\",\"newPassword\":\"" + newPassword
                + "\",\"confirmPassword\":\"" + newPassword + "\"}";
        return request("PUT", "/password", body, token);
    }

    private HttpResponse<String> request(String method, String path, String body, String token) throws Exception {
        var builder = HttpRequest.newBuilder(URI.create("http://localhost:" + port + "/api/auth" + path))
                .timeout(Duration.ofSeconds(15)).header("Content-Type", "application/json");
        if (token != null) builder.header("Authorization", "Bearer " + token);
        builder.method(method, body == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofString(body));
        return HTTP.send(builder.build(), HttpResponse.BodyHandlers.ofString());
    }
}
