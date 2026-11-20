"""Parameterized MySQL access. Each mapper shares the service transaction."""


class UserMapper:
    def __init__(self, connection):
        self.connection = connection

    def by_phone(self, phone, *, lock=False):
        with self.connection.cursor() as cursor:
            cursor.execute('SELECT id, phone, password_hash, created_at FROM app_user WHERE phone=%s'
                           + (' FOR UPDATE' if lock else ''), (phone,))
            return cursor.fetchone()

    def by_id_for_update(self, user_id):
        with self.connection.cursor() as cursor:
            cursor.execute('SELECT id, phone, password_hash, created_at FROM app_user WHERE id=%s FOR UPDATE', (user_id,))
            return cursor.fetchone()

    def insert(self, phone, password_hash, now):
        with self.connection.cursor() as cursor:
            cursor.execute('INSERT INTO app_user (phone,password_hash,created_at,updated_at) VALUES (%s,%s,%s,%s)',
                           (phone, password_hash, now, now))
            return cursor.lastrowid

    def update_password(self, user_id, password_hash, now):
        with self.connection.cursor() as cursor:
            cursor.execute('UPDATE app_user SET password_hash=%s,updated_at=%s WHERE id=%s',
                           (password_hash, now, user_id))


class SessionMapper:
    def __init__(self, connection):
        self.connection = connection

    def active_user(self, token_hash, now):
        with self.connection.cursor() as cursor:
            cursor.execute('SELECT u.id,u.phone,u.created_at FROM auth_session s JOIN app_user u ON u.id=s.user_id '
                           'WHERE s.token_hash=%s AND s.expires_at>%s', (token_hash, now))
            return cursor.fetchone()

    def insert(self, token_hash, user_id, created_at, expires_at):
        with self.connection.cursor() as cursor:
            cursor.execute('INSERT INTO auth_session (token_hash,user_id,created_at,expires_at) VALUES (%s,%s,%s,%s)',
                           (token_hash, user_id, created_at, expires_at))

    def delete_expired(self, user_id, now):
        with self.connection.cursor() as cursor:
            cursor.execute('DELETE FROM auth_session WHERE user_id=%s AND expires_at<=%s', (user_id, now))

    def delete_token(self, token_hash, user_id):
        with self.connection.cursor() as cursor:
            cursor.execute('DELETE FROM auth_session WHERE token_hash=%s AND user_id=%s', (token_hash, user_id))

    def delete_user_sessions(self, user_id):
        with self.connection.cursor() as cursor:
            cursor.execute('DELETE FROM auth_session WHERE user_id=%s', (user_id,))
