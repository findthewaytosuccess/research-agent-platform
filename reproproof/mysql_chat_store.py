"""MySQL persistence for the existing chat and conversation repositories.

The small dialect bridge is private to these repositories. It accepts their
parameterized SQL, not arbitrary user SQL. Writers retain SQLite's database-wide
serialization using a MySQL advisory lock; model calls never hold this lock.
"""

from contextlib import closing
from decimal import Decimal
import hashlib
from pathlib import Path
import re

import pymysql
from pymysql.constants import CLIENT

from .chat_store import ChatStore, ChatStoreError, SCHEMA_VERSION


class StorageSetupError(ChatStoreError):
    """An administrator must provision the selected storage schema."""


# Keep original column order explicit: SQLite positional INSERTs must not include
# MySQL's additional ordering column. Text payloads remain byte-for-byte JSON.
TABLES = {
    'chat_settings': ('key VARCHAR(80) PRIMARY KEY,value LONGTEXT NOT NULL', ''),
    'chats': ('id CHAR(32) PRIMARY KEY,title VARCHAR(120) NOT NULL,created_at VARCHAR(40) NOT NULL,updated_at VARCHAR(40) NOT NULL', 'INDEX chats_recency(updated_at)'),
    'messages': ('sequence BIGINT AUTO_INCREMENT PRIMARY KEY,id CHAR(32) NOT NULL,chat_id CHAR(32) NOT NULL,role VARCHAR(16) NOT NULL,content LONGTEXT NOT NULL,metadata_json LONGTEXT NOT NULL,created_at VARCHAR(40) NOT NULL,updated_at VARCHAR(40) NOT NULL', 'UNIQUE(id),INDEX messages_chat_sequence(chat_id,sequence),FOREIGN KEY(chat_id) REFERENCES chats(id)'),
    'chat_placement': ('chat_id CHAR(32) PRIMARY KEY,project_id CHAR(32),trashed_at VARCHAR(40)', 'INDEX chat_project(project_id,trashed_at),FOREIGN KEY(chat_id) REFERENCES chats(id)'),
    'chat_privacy': ('chat_id CHAR(32) PRIMARY KEY,private_input INT NOT NULL', ''),
    'cm_owner': ('id VARCHAR(128) PRIMARY KEY,pid BIGINT', ''),
    'cm_event': ('seq BIGINT AUTO_INCREMENT PRIMARY KEY,chat CHAR(32) NOT NULL,owner VARCHAR(128) NOT NULL,kind VARCHAR(80) NOT NULL,at VARCHAR(40) NOT NULL,payload LONGTEXT NOT NULL', 'INDEX cm_event_run(chat,owner,seq)'),
    'cm_head': ('chat CHAR(32) PRIMARY KEY,version BIGINT NOT NULL', 'FOREIGN KEY(chat) REFERENCES chats(id)'),
    'cm_turn': ('chat CHAR(32),request CHAR(32),body_hash VARCHAR(64),user_id CHAR(32),assistant_id CHAR(32),status VARCHAR(40),receipt LONGTEXT', 'PRIMARY KEY(chat,request)'),
    'cm_item': ('id CHAR(32) PRIMARY KEY,chat CHAR(32),kind VARCHAR(40),body LONGTEXT,source CHAR(32),born BIGINT,ended BIGINT,ending VARCHAR(40),replaces CHAR(32)', 'INDEX cm_item_chat(chat,born)'),
    'cm_summary': ('chat CHAR(32),version BIGINT,cursor BIGINT,state_version BIGINT,data LONGTEXT', 'PRIMARY KEY(chat,version)'),
    'cm_task': ('id CHAR(32) PRIMARY KEY,chat CHAR(32),sid VARCHAR(128),state_version BIGINT,status VARCHAR(40),progress LONGTEXT,revision VARCHAR(128),request CHAR(32),assistant_id CHAR(32),config LONGTEXT,created DOUBLE', 'INDEX cm_task_chat(chat)'),
    'cm_usage': ('chat CHAR(32),request CHAR(32),role VARCHAR(40),body LONGTEXT', ''),
    'cm_charge': ('chat CHAR(32),call_id VARCHAR(128) PRIMARY KEY,owner VARCHAR(128),calls BIGINT,tokens BIGINT', ''),
    'cm_observation': ('chat CHAR(32),task CHAR(32),sid VARCHAR(128),revision VARCHAR(128),state_version BIGINT,ref LONGTEXT,step BIGINT', 'PRIMARY KEY(task,step)'),
    'cm_reserve': ('chat CHAR(32),owner VARCHAR(128),cap BIGINT,tokens BIGINT', 'PRIMARY KEY(chat,owner)'),
    'cm_inflight_detail': ('ticket CHAR(32) PRIMARY KEY,pid BIGINT,run VARCHAR(128),input_bound BIGINT', ''),
}
ORDERED = frozenset({'cm_item', 'cm_task', 'cm_observation'})
COLUMNS = {table: tuple(part.split()[0] for part in fields.split(','))
           for table, (fields, _) in TABLES.items()}


def schema_statements(*, tenant=False):
    for table, (fields, indexes) in TABLES.items():
        fields = re.sub(r'\b(key|cursor)\b', r'`\1`', fields)
        extra = ',_storage_order BIGINT NOT NULL AUTO_INCREMENT UNIQUE' if table in ORDERED else ''
        constraints = ',' + indexes if indexes else ''
        physical = ('tenant_' if tenant else '') + table
        if tenant:
            if table in {'messages', 'cm_event'}:
                sequence = 'sequence' if table == 'messages' else 'seq'
                fields = fields.replace(sequence + ' BIGINT AUTO_INCREMENT PRIMARY KEY', sequence + ' BIGINT AUTO_INCREMENT')
                constraints += f',PRIMARY KEY(principal_id,{sequence}),INDEX({sequence})'
            if table in ORDERED:
                extra = ',_storage_order BIGINT NOT NULL AUTO_INCREMENT'
                constraints += ',UNIQUE(principal_id,_storage_order),INDEX(_storage_order)'
            extra += ',principal_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,INDEX(principal_id)'
            if table == 'chat_settings':
                fields = fields.replace('`key` VARCHAR(80) PRIMARY KEY', '`key` VARCHAR(80)')
                constraints += ',PRIMARY KEY(principal_id,`key`)'
            constraints = constraints.replace('REFERENCES chats(', 'REFERENCES tenant_chats(')
        yield f'CREATE TABLE IF NOT EXISTS `{physical}` ({fields}{extra}{constraints}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin'
    prefix = 'tenant_' if tenant else ''
    yield f'CREATE OR REPLACE VIEW {prefix}active_chats AS SELECT c.*,p.project_id FROM {prefix}chats c LEFT JOIN {prefix}chat_placement p ON c.id=p.chat_id WHERE p.trashed_at IS NULL'
    if not tenant:
        yield "INSERT INTO chat_settings (`key`,value) VALUES ('schema_version','1') ON DUPLICATE KEY UPDATE `key`=`key`"


def connect(settings):
    return pymysql.connect(host=settings.host, port=settings.port, user=settings.username,
                           password=settings.password, database=settings.database,
                           charset='utf8mb4', autocommit=False, connect_timeout=5,
                           read_timeout=30, write_timeout=30, client_flag=CLIENT.FOUND_ROWS)


class Row:
    """SQLite Row contract: numeric indexing, keys(), dict(row), value iteration."""
    def __init__(self, names, values):
        self.names = names
        self.values = tuple(
            (int(v) if v == v.to_integral_value() else float(v)) if isinstance(v, Decimal) else v
            for v in values)

    def keys(self):
        return self.names

    def __getitem__(self, key):
        return self.values[key if isinstance(key, int) else self.names.index(key)]

    def __iter__(self):
        return iter(self.values)

    def __len__(self):
        return len(self.values)


class Result:
    def __init__(self, rows=(), rowcount=0, lastrowid=None):
        self.rows, self.rowcount, self.lastrowid = iter(rows), rowcount, lastrowid

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)

    def __iter__(self):
        return self.rows


def dialect(sql):
    """Translate only the repository's finite set of SQLite SQL conventions."""
    # JSON_UNQUOTE also preserves the scalar comparisons used for privacy/status.
    def scalar(match):
        expression = f"JSON_EXTRACT({match[1]},'{match[2]}')"
        return (f"(CASE JSON_TYPE({expression}) WHEN 'NULL' THEN NULL "
                f"WHEN 'BOOLEAN' THEN IF(JSON_UNQUOTE({expression})='true',1,0) "
                f"ELSE JSON_UNQUOTE({expression}) END)")
    sql = re.sub(r"json_extract\(((?:\w+\.)?\w+),'([^']+)'\)", scalar, sql, flags=re.I)
    sql = re.sub(r'\browid\b', '_storage_order', sql, flags=re.I)
    sql = re.sub(r'ON CONFLICT\(chat_id\) DO UPDATE SET (\w+)=excluded\.\1',
                 r'ON DUPLICATE KEY UPDATE \1=VALUES(\1)', sql, flags=re.I)
    ignore = bool(re.match(r'\s*INSERT OR IGNORE', sql, re.I))
    sql = re.sub(r'INSERT OR IGNORE', 'INSERT', sql, flags=re.I)
    sql = re.sub(r'INSERT OR REPLACE', 'REPLACE', sql, flags=re.I)
    match = re.match(r'\s*(?:INSERT|REPLACE) INTO (\w+)\s+VALUES', sql, re.I)
    if match and match[1] in TABLES:
        columns = ','.join('`' + c + '`' for c in COLUMNS[match[1]])
        sql = sql[:match.end() - 6] + '(' + columns + ') VALUES' + sql[match.end():]
    if ignore:
        # Unlike INSERT IGNORE this does not silently truncate bad data or ignore
        # missing parents. All original callers mean "ignore duplicate key".
        table = re.search(r'INSERT INTO (\w+)', sql, re.I)[1]
        key = COLUMNS[table][0]
        sql += f' ON DUPLICATE KEY UPDATE `{key}`=`{key}`'
    # Do not rewrite placeholders or reserved identifiers inside quoted literals.
    parts = re.split(r"('(?:''|[^'])*')", sql)
    for index in range(0, len(parts), 2):
        part = parts[index].replace('?', '%s')
        part = re.sub(r'(?<!`)\b(key|cursor)\b(?!`)', r'`\1`', part, flags=re.I)
        # SQL keywords KEY (in ON DUPLICATE KEY) must remain unquoted.
        part = re.sub(r'DUPLICATE `KEY`', 'DUPLICATE KEY', part, flags=re.I)
        parts[index] = part
    return ''.join(parts)


def tenant_sql(sql, principal_id):
    """Scope the repositories' SQL at the connection boundary, including Memory.

    The principal is server-generated and validated by Connection. Derived table
    reads also scope joins/subqueries; writes cannot change another user's rows.
    """
    tables = set(TABLES) | {'active_chats'}
    insert = re.match(r'\s*((?:INSERT|REPLACE) INTO)\s+`?(\w+)`?\s*\(([^)]+)\)\s*VALUES\s*\(([^)]+)\)', sql, re.I | re.S)
    if insert and insert[2] in tables:
        head = f"{insert[1]} `tenant_{insert[2]}` ({insert[3]},principal_id) VALUES ({insert[4]},'{principal_id}')"
        return head + sql[insert.end():]
    mutation = re.match(r'\s*(UPDATE|DELETE FROM)\s+`?(\w+)`?', sql, re.I)
    if mutation and mutation[2] in tables:
        table = mutation[2]
        sql = sql[:mutation.start(2)] + 'tenant_' + table + sql[mutation.end(2):]
        # Qualified target names are preserved in correlated subqueries.
        sql = re.sub(r'\b' + table + r'\.', 'tenant_' + table + '.', sql)
        sql += (' AND ' if re.search(r'\bWHERE\b', sql, re.I) else ' WHERE ') + f"tenant_{table}.principal_id='{principal_id}'"
    keywords = r'WHERE|LEFT|RIGHT|INNER|OUTER|JOIN|ON|GROUP|ORDER|LIMIT|UNION|HAVING|SET|FOR|AND|OR'
    sources = re.compile(r'\b(FROM|JOIN)\s+`?(' + '|'.join(sorted(tables, key=len, reverse=True)) + r')\b`?(?:\s+(?:AS\s+)?((?!(?:' + keywords + r')\b)[a-zA-Z_]\w*))?', re.I)
    def replace_source(match):
        operation, table, alias = match.groups()
        return f"{operation} (SELECT * FROM tenant_{table} WHERE principal_id='{principal_id}') AS {alias or table}"
    # Mutating targets were renamed above and thus are not treated as reads.
    return sources.sub(replace_source, sql)


class Connection:
    def __init__(self, settings, principal_id=None):
        if principal_id is not None and not re.fullmatch(r'[0-9a-f]{32}', principal_id):
            raise ValueError('Invalid server-side principal identifier')
        self.principal_id = principal_id
        self.raw = connect(settings)
        self.lock_name = 'reproproof-chat:' + hashlib.sha256((settings.database + ':' + (principal_id or 'legacy')).encode()).hexdigest()[:40]
        self.locked = False

    def _write_lock(self):
        if not self.locked:
            with self.raw.cursor() as cursor:
                cursor.execute('SELECT GET_LOCK(%s,20)', (self.lock_name,))
                if cursor.fetchone()[0] != 1:
                    raise ChatStoreError('会话存储繁忙，请稍后重试。')
            self.locked = True

    def execute(self, sql, params=()):
        normalized = sql.strip()
        upper = normalized.upper()
        if upper.startswith('CREATE TABLE IF NOT EXISTS '):
            table = re.match(r'CREATE TABLE IF NOT EXISTS (\w+)', normalized, re.I)[1]
            if table not in TABLES:
                raise ValueError('Unsupported conversation table: ' + table)
            return Result()  # All known schemas were installed before use; no DDL commit here.
        if upper in ('BEGIN', 'BEGIN IMMEDIATE'):
            if upper.endswith('IMMEDIATE'):
                self._write_lock()
            self.raw.begin()
            return Result()
        if upper.startswith(('INSERT ', 'UPDATE ', 'DELETE ', 'REPLACE ')):
            self._write_lock()
        if "FROM sqlite_master WHERE name='cm_task'" in normalized:
            physical = 'tenant_cm_task' if self.principal_id else 'cm_task'
            sql = f"SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='{physical}'"
        else:
            sql = dialect(sql)
            if self.principal_id:
                sql = tenant_sql(sql, self.principal_id)
        with self.raw.cursor() as cursor:
            cursor.execute(sql, params or None)
            names = tuple(c[0] for c in cursor.description) if cursor.description else ()
            visible = [i for i, name in enumerate(names) if name != 'principal_id']
            rows = [Row(tuple(names[i] for i in visible), tuple(r[i] for i in visible)) for r in cursor.fetchall()] if names else []
            return Result(rows, cursor.rowcount, cursor.lastrowid)

    def executescript(self, script):
        # Memory's script contains only known DDL, installed by MySQLChatStore.
        for statement in script.split(';'):
            if statement.strip().upper().startswith('CREATE INDEX IF NOT EXISTS '):
                continue
            if statement.strip():
                self.execute(statement)

    def _unlock(self):
        if self.locked:
            with self.raw.cursor() as cursor:
                cursor.execute('SELECT RELEASE_LOCK(%s)', (self.lock_name,))
            self.locked = False

    def commit(self):
        self.raw.commit()
        self._unlock()

    def rollback(self):
        self.raw.rollback()
        self._unlock()

    def close(self):
        # Closing the socket also releases advisory locks, even after DB errors.
        self.raw.close()

    def __enter__(self):
        return self

    def __exit__(self, typ, value, traceback):
        self.rollback() if typ else self.commit()


class MySQLChatStore(ChatStore):
    backend = 'mysql'

    def __init__(self, settings, *, path=None, principal_id=None):
        self.settings = settings
        self.principal_id = principal_id
        # Compatibility label only; callers must use _connect(), not sqlite3.connect(path).
        self.path = Path(path or 'chat-history.sqlite').resolve()
        with closing(Connection(settings, principal_id)) as db:
            db._write_lock()
            try:
                with db.raw.cursor() as cursor:
                    cursor.execute('SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()')
                    present = {row[0] for row in cursor.fetchall()}
                    prefix = 'tenant_' if principal_id else ''
                    expected = {prefix + name for name in set(TABLES) | {'active_chats'}}
                    if not expected <= present:
                        try:
                            for statement in schema_statements(tenant=bool(principal_id)):
                                cursor.execute(statement)
                        except pymysql.err.OperationalError as error:
                            if error.args[0] == 1142:
                                script = 'mysql_tenant_schema.sql' if principal_id else 'mysql_chat_schema.sql'
                                raise StorageSetupError('请先由数据库管理员在目标库执行 reproproof/' + script + '，日常账号仅需增删改查权限。') from None
                            raise
                version = db.execute("SELECT value FROM chat_settings WHERE key='schema_version'").fetchone()
                if version and version[0] != str(SCHEMA_VERSION):
                    raise ChatStoreError('unsupported chat database schema version')
                db.execute("INSERT OR IGNORE INTO chat_settings VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def _connect(self):
        return Connection(self.settings, self.principal_id)


def configured_store(path):
    import os
    from .auth.access import active_access
    access = active_access.get()
    backend = os.environ.get('REPROPROOF_CHAT_BACKEND', 'mysql' if access else 'sqlite').lower()
    if backend == 'sqlite':
        return ChatStore(path)
    if backend == 'mysql':
        from .auth.config import Settings
        return MySQLChatStore(Settings.from_env(), path=path, principal_id=access.principal_id if access else None)
    raise ValueError('REPROPROOF_CHAT_BACKEND must be sqlite or mysql')
