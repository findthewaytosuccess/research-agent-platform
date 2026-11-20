"""API compatibility and opt-in MySQL tests, using individually scoped accounts."""
from datetime import timedelta
import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient
from reproproof.api import create_app
from reproproof.auth.config import Settings
from reproproof.auth.database import Database
from reproproof.auth.security import encode_password, matches_password, token_hash

# Generated with Spring Security 7.1.2 defaultsForSpringSecurity_v5_8 and a synthetic password.
JAVA_HASH = '2469b370df2fbdd3f426b862665127db9c261a78ae0885679696f52457f11b83db471ff52f6d63b011da2fa293f701dd'
JAVA_PASSWORD = 'test-migration-密码😀'


class AuthContractTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(auth_settings=Settings(), auth_required=False), base_url='http://127.0.0.1:8765')

    def test_validation_and_missing_credentials(self):
        self.assertEqual(401, self.client.get('/api/auth/me').status_code)
        for body in ({}, {'phone': '123', 'password': 'test-pass', 'confirmPassword': 'test-pass'}):
            response = self.client.post('/api/auth/register', json=body)
            self.assertEqual(400, response.status_code)
            self.assertEqual('VALIDATION_FAILED', response.json()['code'])
        response = self.client.post('/api/auth/register', content='{', headers={'Content-Type': 'application/json'})
        self.assertEqual('INVALID_JSON', response.json()['code'])

    def test_invalid_header_and_openapi(self):
        response = self.client.post('/api/auth/login', headers={'Authorization': 'Bearer broken'}, json={})
        self.assertEqual(401, response.status_code)
        self.assertEqual('no-store', response.headers['Cache-Control'])
        paths = self.client.get('/openapi.json').json()['paths']
        self.assertEqual(6, len([path for path in paths if path.startswith('/api/auth/')]))
        self.assertIn('/api/turns', paths)

    def test_password_encoding_unicode_and_malformed_hash(self):
        value = ' test-密码-😀 '
        encoded = encode_password(value)
        self.assertEqual(96, len(encoded))
        self.assertTrue(matches_password(value, encoded))
        self.assertFalse(matches_password(value.strip(), encoded))
        self.assertFalse(matches_password(value, 'bad'))
        self.assertNotEqual(encoded, encode_password(value))

    def test_environment_validation(self):
        with patch.dict(os.environ, {'AUTH_DB_PASSWORD': 'test-only', 'AUTH_TOKEN_TTL': '12h'}, clear=True):
            self.assertEqual(timedelta(hours=12), Settings.from_env().token_ttl)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_env()

    def test_unconfigured_accounts_leave_workbench_routes_available(self):
        with patch.dict(os.environ, {}, clear=True):
            client = TestClient(create_app(auth_required=False), base_url='http://127.0.0.1:8765')
            response = client.post('/api/auth/login', json={'phone': '13800138000', 'password': 'test-password'})
            self.assertEqual(503, response.status_code)
            self.assertEqual('AUTH_NOT_CONFIGURED', response.json()['code'])
            self.assertEqual(200, client.get('/openapi.json').status_code)

    def test_auth_origin_body_limit_and_legacy_policy(self):
        body = {'phone': '13800138000', 'password': 'test-password'}
        response = self.client.post('/api/auth/login', json=body, headers={'Origin': 'https://outside.example'})
        self.assertEqual(403, response.status_code)
        response = self.client.put('/api/auth/password', content=b'x' * 131073,
                                   headers={'Content-Type': 'application/json'})
        self.assertEqual(413, response.status_code)
        self.assertEqual(401, self.client.post('/api/auth/logout').status_code)
        self.assertEqual(403, self.client.post('/api/chats', json={'title': 'test'}).status_code)

    def test_java_password_hash_compatibility(self):
        self.assertTrue(matches_password(JAVA_PASSWORD, JAVA_HASH))
        self.assertFalse(matches_password('wrong-password', JAVA_HASH))


@unittest.skipUnless(os.environ.get('AUTH_TEST_DB_URL'), 'Set AUTH_TEST_DB_URL for scoped MySQL integration tests')
class MySQLAuthTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, {'AUTH_DB_URL': os.environ['AUTH_TEST_DB_URL'],
                                    'AUTH_DB_USERNAME': os.environ.get('AUTH_TEST_DB_USERNAME', 'reproproof_auth'),
                                    'AUTH_DB_PASSWORD': os.environ.get('AUTH_TEST_DB_PASSWORD', '')}):
            self.settings = Settings.from_env()
        self.database = Database(self.settings)
        self.app = create_app(auth_settings=self.settings, auth_database=self.database, auth_required=False)
        self.client = TestClient(self.app, base_url='http://127.0.0.1:8765')
        self.phone = '199' + str(secrets.randbelow(10**8)).zfill(8)
        self.password = secrets.token_urlsafe(18)
        self.created = False
        self.addCleanup(self.cleanup_account)

    def cleanup_account(self):
        if self.created:
            with self.database.transaction() as connection, connection.cursor() as cursor:
                cursor.execute('DELETE FROM app_user WHERE phone=%s', (self.phone,))

    def register(self):
        response = self.client.post('/api/auth/register', json={
            'phone': self.phone, 'password': self.password, 'confirmPassword': self.password})
        self.created = response.status_code == 201
        self.assertTrue(self.created, response.text)
        return response.json()

    def login(self, password=None):
        return self.client.post('/api/auth/login', json={'phone': self.phone, 'password': password or self.password})

    def headers(self, token):
        return {'Authorization': 'Bearer ' + token}

    def test_registration_login_password_change_and_logout(self):
        user = self.register()
        self.assertNotIn('passwordHash', user)
        duplicate = self.client.post('/api/auth/register', json={
            'phone': self.phone, 'password': self.password, 'confirmPassword': self.password})
        self.assertEqual(409, duplicate.status_code)
        self.assertEqual(401, self.login('wrong-password').status_code)
        first = self.login().json()['accessToken']
        second = self.login().json()['accessToken']
        current = self.client.get('/api/auth/me', headers=self.headers(first)).json()
        self.assertEqual({key:user[key] for key in ('id','phone','createdAt')},
                         {key:current[key] for key in ('id','phone','createdAt')})
        self.assertEqual('phone', current['loginType'])
        change = {'oldPassword': 'wrong-password', 'newPassword': 'test-new-password', 'confirmPassword': 'test-new-password'}
        self.assertEqual(400, self.client.put('/api/auth/password', headers=self.headers(first), json=change).status_code)
        change['oldPassword'] = self.password
        changed = self.client.put('/api/auth/password', headers=self.headers(first), json=change)
        self.assertEqual(204, changed.status_code)
        self.assertEqual(b'', changed.content)
        for token in (first, second):
            self.assertEqual(401, self.client.get('/api/auth/me', headers=self.headers(token)).status_code)
        self.assertEqual(401, self.login().status_code)
        fresh = self.login('test-new-password').json()['accessToken']
        self.assertEqual(204, self.client.post('/api/auth/logout', headers=self.headers(fresh)).status_code)
        self.assertEqual(401, self.client.get('/api/auth/me', headers=self.headers(fresh)).status_code)

    def test_existing_session_and_expiration(self):
        user = self.register()
        # Simulate a token issued by the Java service using its identical table format.
        token = secrets.token_urlsafe(32)
        with self.database.transaction() as connection, connection.cursor() as cursor:
            cursor.execute('INSERT INTO auth_session (token_hash,user_id,created_at,expires_at) '
                           'VALUES (%s,%s,UTC_TIMESTAMP(),DATE_ADD(UTC_TIMESTAMP(), INTERVAL 1 DAY))',
                           (token_hash(token), user['id']))
        self.assertEqual(200, self.client.get('/api/auth/me', headers=self.headers(token)).status_code)
        with self.database.transaction() as connection, connection.cursor() as cursor:
            cursor.execute("UPDATE auth_session SET expires_at='2000-01-01' WHERE token_hash=%s", (token_hash(token),))
        self.assertEqual(401, self.client.get('/api/auth/me', headers=self.headers(token)).status_code)

    def test_java_account_can_login_and_change_password(self):
        user = self.register()
        with self.database.transaction() as connection, connection.cursor() as cursor:
            cursor.execute('UPDATE app_user SET password_hash=%s WHERE id=%s', (JAVA_HASH, user['id']))
        response = self.login(JAVA_PASSWORD)
        self.assertEqual(200, response.status_code)
        token = response.json()['accessToken']
        changed = self.client.put('/api/auth/password', headers=self.headers(token), json={
            'oldPassword': JAVA_PASSWORD, 'newPassword': self.password, 'confirmPassword': self.password})
        self.assertEqual(204, changed.status_code)
        self.assertEqual(200, self.login().status_code)

    def test_concurrent_duplicate_registration(self):
        body = {'phone': self.phone, 'password': self.password, 'confirmPassword': self.password}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: self.client.post('/api/auth/register', json=body), range(2)))
        self.created = any(response.status_code == 201 for response in responses)
        self.assertEqual([201, 409], sorted(response.status_code for response in responses))

    def test_concurrent_login_and_password_change(self):
        user = self.register()
        token = self.login().json()['accessToken']
        with ThreadPoolExecutor(max_workers=2) as pool:
            login = pool.submit(self.login)
            change = pool.submit(self.client.put, '/api/auth/password', headers=self.headers(token), json={
                'oldPassword': self.password, 'newPassword': 'test-new-password', 'confirmPassword': 'test-new-password'})
            self.assertEqual(204, change.result().status_code)
            result = login.result()
        self.assertIn(result.status_code, (200, 401))
        if result.status_code == 200:
            self.assertEqual(401, self.client.get('/api/auth/me', headers=self.headers(result.json()['accessToken'])).status_code)
        with self.database.transaction() as connection, connection.cursor() as cursor:
            cursor.execute('SELECT COUNT(*) AS count FROM auth_session WHERE user_id=%s', (user['id'],))
            self.assertEqual(0, cursor.fetchone()['count'])
