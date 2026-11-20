"""Copy one consistent SQLite chat snapshot into an empty MySQL chat store.

Run as python -m reproproof.migrate_chat_mysql --source runs/chat-history.sqlite.
The source is read-only. All target data and verification share one transaction.
Existing MySQL accounts/sessions are never changed.
"""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from .auth.config import Settings
from .mysql_chat_store import COLUMNS, ORDERED, TABLES, MySQLChatStore


def digest(rows):
    encoded = sorted(json.dumps(list(row), ensure_ascii=False, separators=(',', ':'),
                                allow_nan=False) for row in rows)
    return hashlib.sha256('\n'.join(encoded).encode()).hexdigest()


def migrate(source, settings, *, dry_run=False, principal_id=None):
    source = Path(source).resolve(strict=True)
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original, \
            closing(sqlite3.connect(':memory:')) as snapshot:
        original.backup(snapshot)
        if snapshot.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('SQLite integrity check failed')
        if snapshot.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('SQLite contains broken chat references')
        present = {r[0] for r in snapshot.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'chat_settings', 'chats', 'messages'} <= present:
            raise ValueError('Source is not a chat-history database')
        unknown = {t for t in present if t.startswith(('cm_', 'chat_'))} - TABLES.keys()
        if unknown:
            raise ValueError('Unsupported source tables: ' + ', '.join(sorted(unknown)))
        versions = dict(snapshot.execute('SELECT key,value FROM chat_settings'))
        if versions.get('schema_version') != '1' or versions.get('conversation_memory_version', '1') != '1':
            raise ValueError('Unsupported source schema version')
        manifest = {}
        for table in TABLES.keys() & present:
            columns = COLUMNS[table] + (('_storage_order',) if table in ORDERED else ())
            select = ','.join('rowid' if c == '_storage_order' else '"' + c + '"' for c in columns)
            rows = snapshot.execute(f'SELECT {select} FROM "{table}"').fetchall()
            manifest[table] = dict(columns=columns, rows=rows)
        report = {table: {'rows': len(data['rows']), 'sha256': digest(data['rows'])}
                  for table, data in manifest.items()}
        if dry_run:
            return {'mode': 'dry-run', 'source': str(source), 'tables': report}
        if principal_id is not None:
            from .auth.database import Database
            with Database(settings).transaction() as connection, connection.cursor() as cursor:
                cursor.execute('SELECT id FROM auth_principal WHERE id=%s', (principal_id,))
                if not cursor.fetchone():
                    raise ValueError('Target application principal does not exist; log in first')
        store = MySQLChatStore(settings, principal_id=principal_id)
        with closing(store._connect()) as target, target:
            target.execute('BEGIN IMMEDIATE')
            for table in TABLES:
                if table != 'chat_settings' and target.execute(f'SELECT 1 FROM `{table}` LIMIT 1').fetchone():
                    raise ValueError('Target chat store is not empty; refusing to overwrite ' + table)
            target.execute('DELETE FROM chat_settings')
            for table in TABLES:
                if table not in manifest:
                    continue
                data = manifest[table]
                columns = ','.join('`' + c + '`' for c in data['columns'])
                placeholders = ','.join('?' for _ in data['columns'])
                sql = f'INSERT INTO `{table}` ({columns}) VALUES ({placeholders})'
                # Backup is stable; stream inserts without changing identifiers/order.
                for row in data['rows']:
                    target.execute(sql, row)
                copied = target.execute(f'SELECT {columns} FROM `{table}`').fetchall()
                if len(copied) != len(data['rows']) or digest(copied) != report[table]['sha256']:
                    raise ValueError('Target verification failed: ' + table)
            # Message and context references have no cascading rewrites on import.
            for table, column in (('messages', 'chat_id'), ('cm_head', 'chat'),
                                  ('cm_turn', 'chat'), ('cm_item', 'chat'),
                                  ('cm_summary', 'chat'), ('cm_task', 'chat')):
                if target.execute(f'SELECT 1 FROM `{table}` t LEFT JOIN chats c ON t.`{column}`=c.id WHERE c.id IS NULL LIMIT 1').fetchone():
                    raise ValueError('Orphan conversation record: ' + table)
        return {'mode': 'imported', 'source': str(source), 'tables': report}


def main():
    parser = argparse.ArgumentParser(description='迁移聊天记录与会话上下文到 MySQL（保留账号表）')
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--dry-run', action='store_true', help='仅检查 SQLite 并输出数量和摘要，不连接或修改 MySQL')
    parser.add_argument('--owner-id', help='目标账号的 principalId，从登录响应或 /api/auth/me 获取')
    args = parser.parse_args()
    if not args.dry_run and not args.owner_id:
        parser.error('实际导入必须通过 --owner-id 指定历史聊天的接管账号')
    result = migrate(args.source, None if args.dry_run else Settings.from_env(), dry_run=args.dry_run, principal_id=args.owner_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
