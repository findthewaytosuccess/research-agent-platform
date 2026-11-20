"""Private user workspaces share one bounded research executor."""
from pathlib import Path
import threading

from .access import ContextExecutor, SharedExecutor


class Workspaces:
    def __init__(self, root, out):
        self.root, self.out = Path(root).resolve(), Path(out).resolve()
        self.items = {}
        self.lock = threading.Lock()
        self.pool = ContextExecutor(max_workers=2, thread_name_prefix='research')

    def get(self, access):
        import re
        from ..web import Workbench
        if not re.fullmatch(r'[0-9a-f]{32}', access.principal_id):
            raise ValueError('Invalid application principal')
        with self.lock:
            if access.principal_id not in self.items:
                target = self.out / 'users' / access.principal_id
                self.items[access.principal_id] = Workbench(self.root, target, executor=SharedExecutor(self.pool))
            return self.items[access.principal_id]

    def close(self):
        with self.lock:
            items = list(self.items.values())
        for workspace in items:
            workspace.closing.set()
        self.pool.shutdown(wait=True, cancel_futures=True)
        for workspace in items:
            workspace.close()
