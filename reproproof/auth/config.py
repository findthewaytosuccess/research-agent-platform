"""Environment-only connection configuration compatible with the Java service."""
from dataclasses import dataclass, field
from datetime import timedelta
import os
import re
from urllib.parse import unquote, urlsplit


@dataclass(frozen=True)
class Settings:
    host: str = '127.0.0.1'
    port: int = 3307
    database: str = 'reproproof_auth'
    username: str = 'reproproof_auth'
    password: str = field(default='', repr=False)
    token_ttl: timedelta = timedelta(days=7)

    @classmethod
    def from_env(cls):
        url = os.environ.get('AUTH_DB_URL', 'jdbc:mysql://127.0.0.1:3307/reproproof_auth')
        parsed = urlsplit(url.removeprefix('jdbc:'))
        if parsed.scheme != 'mysql' or not parsed.hostname or not parsed.path.strip('/') or parsed.username:
            raise ValueError('AUTH_DB_URL must identify a MySQL host and database, without credentials')
        if 'AUTH_DB_PASSWORD' not in os.environ:
            raise ValueError('Set AUTH_DB_PASSWORD before starting the account API')
        match = re.fullmatch(r'([1-9][0-9]*)(s|m|h|d)', os.environ.get('AUTH_TOKEN_TTL', '7d'))
        if not match:
            raise ValueError('AUTH_TOKEN_TTL must use seconds, minutes, hours or days, e.g. 7d')
        seconds = int(match[1]) * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[match[2]]
        if seconds > 30 * 86400:
            raise ValueError('AUTH_TOKEN_TTL must be at most 30 days')
        return cls(host=parsed.hostname, port=parsed.port or 3306, database=unquote(parsed.path[1:]),
                   username=os.environ.get('AUTH_DB_USERNAME', 'reproproof_auth'),
                   password=os.environ['AUTH_DB_PASSWORD'], token_ttl=timedelta(seconds=seconds))
