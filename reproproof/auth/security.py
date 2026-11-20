"""Spring Security defaultsForSpringSecurity_v5_8 PBKDF2 hex compatibility."""
import hashlib
import hmac
import secrets


def encode_password(password):
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 310000, dklen=32)
    return (salt + key).hex()


def matches_password(password, encoded):
    try:
        raw = bytes.fromhex(encoded)
    except (ValueError, TypeError):
        return False
    if len(raw) != 48:
        return False
    expected = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), raw[:16], 310000, dklen=32)
    return hmac.compare_digest(raw[16:], expected)


def token_hash(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()
