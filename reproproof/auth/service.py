from datetime import datetime, timezone
import secrets
from pymysql.err import IntegrityError
from .mapper import SessionMapper, UserMapper
from .security import encode_password, matches_password, token_hash


class AuthError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def profile(user):
    return {'id': user['id'], 'phone': user['phone'],
            'createdAt': user['created_at'].replace(tzinfo=timezone.utc)}


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AuthService:
    def __init__(self, database, token_ttl):
        self.database, self.token_ttl = database, token_ttl
        self.dummy_hash = encode_password(secrets.token_urlsafe(32))

    def register(self, request):
        self.confirm(request.password, request.confirmPassword)
        encoded = encode_password(request.password)
        try:
            with self.database.transaction() as connection:
                users = UserMapper(connection)
                users.insert(request.phone, encoded, now())
                return profile(users.by_phone(request.phone))
        except IntegrityError as error:
            if error.args[0] != 1062:
                raise
            raise AuthError(409, 'PHONE_ALREADY_REGISTERED', '该手机号已注册') from None

    def login(self, request):
        with self.database.transaction() as connection:
            user = UserMapper(connection).by_phone(request.phone, lock=True)
            matches = matches_password(request.password, user['password_hash'] if user else self.dummy_hash)
            if not user or not matches:
                raise AuthError(401, 'INVALID_CREDENTIALS', '手机号或密码错误')
            issued = now()
            expires = issued + self.token_ttl
            token = secrets.token_urlsafe(32)
            sessions = SessionMapper(connection)
            sessions.delete_expired(user['id'], issued)
            sessions.insert(token_hash(token), user['id'], issued, expires)
            return {'accessToken': token, 'tokenType': 'Bearer',
                    'expiresAt': expires.replace(tzinfo=timezone.utc), 'user': profile(user)}

    def authenticate(self, digest):
        with self.database.transaction() as connection:
            user = SessionMapper(connection).active_user(digest, now())
            if not user:
                raise AuthError(401, 'UNAUTHENTICATED', '请登录或重新登录')
            return profile(user)

    def change_password(self, user_id, digest, request):
        self.confirm(request.newPassword, request.confirmPassword)
        with self.database.transaction() as connection:
            users, sessions = UserMapper(connection), SessionMapper(connection)
            user = users.by_id_for_update(user_id)
            active = sessions.active_user(digest, now())
            if not user or not active or active['id'] != user_id:
                raise AuthError(401, 'UNAUTHENTICATED', '登录状态已失效，请重新登录')
            if not matches_password(request.oldPassword, user['password_hash']):
                raise AuthError(400, 'OLD_PASSWORD_INCORRECT', '旧密码错误')
            if request.oldPassword == request.newPassword:
                raise AuthError(400, 'PASSWORD_UNCHANGED', '新密码应与旧密码不同')
            users.update_password(user_id, encode_password(request.newPassword), now())
            sessions.delete_user_sessions(user_id)

    def logout(self, user_id, digest):
        with self.database.transaction() as connection:
            SessionMapper(connection).delete_token(digest, user_id)

    @staticmethod
    def confirm(password, confirmation):
        if password != confirmation:
            raise AuthError(400, 'PASSWORD_CONFIRMATION_MISMATCH', '两次输入的密码不一致')
