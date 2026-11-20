"""Application identities and expiring, process-local encrypted BYOK credentials."""
from datetime import timedelta, timezone
import hashlib
import hmac
import os
import secrets
import threading
import uuid

from cryptography.fernet import Fernet

from .access import Access
from .key_login import verify_key
from .security import token_hash
from .service import AuthError, now


class CredentialVault:
    def __init__(self, limit=1000):
        self.cipher = Fernet(Fernet.generate_key())
        self.items = {}
        self.lock = threading.Lock()
        self.limit = limit

    def put(self, key, expires):
        ref = uuid.uuid4().hex
        with self.lock:
            self.items = {k: v for k, v in self.items.items() if v[1] > now()}
            if len(self.items) >= self.limit:
                raise AuthError(503, 'SESSION_CAPACITY', '登录会话已满，请稍后重试')
            self.items[ref] = self.cipher.encrypt(key.encode()), expires
        return ref

    def get(self, ref):
        with self.lock:
            value = self.items.get(ref)
            if value is None or value[1] <= now():
                self.items.pop(ref, None)
                raise AuthError(401, 'MODEL_CREDENTIAL_EXPIRED', '模型凭据已到期或服务已重启，请重新进行 Key 登录')
            return self.cipher.decrypt(value[0]).decode()

    def remove(self, ref):
        with self.lock:
            self.items.pop(ref, None)


class Sessions:
    def __init__(self, service_factory, *, verifier=None, identity_secret=None):
        self.service_factory = service_factory
        self.verifier = verifier or verify_key
        self.identity_secret = identity_secret
        self.vault = CredentialVault()

    def service(self):
        return self.service_factory()

    def phone_session(self, digest):
        """Adopt both new logins and pre-existing Java tokens without changing them."""
        service = self.service()
        with service.database.transaction() as db, db.cursor() as cursor:
            cursor.execute('SELECT u.id,u.phone,u.created_at,s.expires_at FROM auth_session s JOIN app_user u ON u.id=s.user_id WHERE s.token_hash=%s AND s.expires_at>%s', (digest, now()))
            user = cursor.fetchone()
            if not user:
                return
            cursor.execute('INSERT INTO auth_principal(id,kind,user_id,created_at) VALUES(%s,%s,%s,%s) ON DUPLICATE KEY UPDATE user_id=user_id',
                           (uuid.uuid4().hex, 'phone', user['id'], now()))
            cursor.execute('SELECT id FROM auth_principal WHERE user_id=%s', (user['id'],))
            pid = cursor.fetchone()['id']
            cursor.execute('INSERT INTO auth_app_session(token_hash,principal_id,model_id,created_at,expires_at) VALUES(%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE token_hash=token_hash',
                           (digest, pid, os.getenv('LOCAL_MODEL_NAME', 'qwen27b'), now(), user['expires_at']))

    def resolve(self, digest):
        service = self.service()
        def read():
            with service.database.transaction() as db, db.cursor() as cursor:
                cursor.execute('SELECT s.*,p.kind,p.user_id,p.created_at AS principal_created,u.phone,u.created_at AS user_created FROM auth_app_session s JOIN auth_principal p ON p.id=s.principal_id LEFT JOIN app_user u ON u.id=p.user_id WHERE s.token_hash=%s AND s.expires_at>%s', (digest, now()))
                return cursor.fetchone()
        row = read()
        if row is None:
            self.phone_session(digest)
            row = read()
        if row is None:
            raise AuthError(401, 'UNAUTHENTICATED', '请登录或重新登录')
        if row['kind'] == 'phone':
            # Legacy session revocation/password changes remain authoritative.
            service.authenticate(digest)
        else:
            self.vault.get(row['credential_ref'])
        admins = {v.strip() for v in os.getenv('AUTH_ADMIN_PRINCIPALS', '').split(',') if v.strip()}
        model = os.getenv('LOCAL_MODEL_NAME', 'qwen27b') if row['kind'] == 'phone' else row['model_id']
        return Access(row['principal_id'], row['kind'], 'local' if row['kind'] == 'phone' else 'deepseek',
                      model, digest, row['credential_ref'], row['kind'] == 'phone' and row['principal_id'] in admins, self), row

    def key_login(self, api_key, requested_model=None):
        secret = self.identity_secret or os.getenv('AUTH_IDENTITY_SECRET', '')
        if len(secret) < 32:
            raise AuthError(503, 'AUTH_NOT_CONFIGURED', '管理员尚未配置稳定的 AUTH_IDENTITY_SECRET')
        models = self.verifier(api_key)
        preferred = requested_model or os.getenv('DEEPSEEK_MODEL', 'deepseek-flash')
        model = preferred if preferred in models else models[0]
        if requested_model and requested_model not in models:
            raise AuthError(403, 'MODEL_FORBIDDEN', '该凭据不能使用所选模型')
        fingerprint = hmac.new(secret.encode(), ('deepseek\0' + api_key).encode(), hashlib.sha256).hexdigest()
        service = self.service()
        issued, token = now(), secrets.token_urlsafe(32)
        expires = issued + min(service.token_ttl, timedelta(hours=8))
        ref = self.vault.put(api_key, expires)
        try:
            with service.database.transaction() as db, db.cursor() as cursor:
                # Insert-first avoids two missing-key SELECT gap locks deadlocking.
                candidate = uuid.uuid4().hex
                cursor.execute('INSERT INTO auth_principal VALUES(%s,%s,NULL,%s)', (candidate, 'api_key', issued))
                cursor.execute('INSERT INTO auth_key_identity VALUES(%s,%s,%s) ON DUPLICATE KEY UPDATE fingerprint=fingerprint', (fingerprint, candidate, 'deepseek'))
                cursor.execute('SELECT principal_id FROM auth_key_identity WHERE fingerprint=%s FOR UPDATE', (fingerprint,))
                pid = cursor.fetchone()['principal_id']
                if pid != candidate:
                    cursor.execute('DELETE FROM auth_principal WHERE id=%s', (candidate,))
                cursor.execute('DELETE FROM auth_app_session WHERE expires_at<=%s', (issued,))
                cursor.execute('INSERT INTO auth_app_session VALUES(%s,%s,%s,%s,%s,%s)', (token_hash(token), pid, ref, model, issued, expires))
        except BaseException:
            self.vault.remove(ref)
            raise
        access, row = self.resolve(token_hash(token))
        return dict(accessToken=token, tokenType='Bearer', expiresAt=expires.replace(tzinfo=timezone.utc), user=self.profile(access, row))

    def profile(self, access, row):
        return dict(id=row['user_id'] if row['kind'] == 'phone' else access.principal_id,
                    principalId=access.principal_id, phone=row['phone'],
                    createdAt=(row['user_created'] or row['principal_created']).replace(tzinfo=timezone.utc),
                    loginType=access.login_type, displayName=row['phone'] or 'DeepSeek 用户',
                    role='admin' if access.admin else 'user',
                    model=dict(provider=access.provider, id=access.model))

    def model_credential(self, access):
        # Recheck revocation before every call, including queued background jobs.
        fresh, _ = self.resolve(access.session_hash)
        if fresh.principal_id != access.principal_id or fresh.provider != access.provider or fresh.model != access.model:
            raise AuthError(403, 'MODEL_FORBIDDEN', '任务模型授权已变化，请重新提交')
        if access.login_type == 'api_key':
            return self.vault.get(access.credential_ref)
        return os.getenv('LOCAL_API_KEY', '')

    def restore(self, snapshot):
        access, _ = self.resolve(snapshot['session_hash'])
        if access.snapshot() != snapshot:
            raise AuthError(403, 'MODEL_FORBIDDEN', '任务的原始授权已变化')
        return access

    def logout(self, access):
        with self.service().database.transaction() as db, db.cursor() as cursor:
            cursor.execute('DELETE FROM auth_app_session WHERE token_hash=%s', (access.session_hash,))
            cursor.execute('DELETE FROM auth_session WHERE token_hash=%s', (access.session_hash,))
        self.vault.remove(access.credential_ref)
