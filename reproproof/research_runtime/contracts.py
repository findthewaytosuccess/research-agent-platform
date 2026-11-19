"""Shared wire types, bounded parsing and local-path rules."""

from datetime import datetime, timezone
import hashlib
import errno
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import uuid

MIB = 1024 * 1024
POLICY = "research-workflow-v1"
MARKERS = {
    "manifest.json",
    "candidate-manifest.json",
    "render-manifest.json",
    "input-identity.json",
    "published.json",
    "project-tasks.json",
    "plan.json",
}
UUID = r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"


class Fault(ValueError):
    def __init__(self, code, detail=""):
        self.code = code
        super().__init__(code + (" " + detail if detail else ""))


def require(condition, code, detail=""):
    if not condition:
        raise Fault(code, detail)


def io_error_code(exc):
    transient = {errno.EAGAIN, errno.EBUSY, errno.EINTR, errno.ETIMEDOUT}
    if exc.errno in transient or getattr(exc, "winerror", None) in (32, 33, 121):
        return "TEMPORARY_IO"
    return "STORAGE_ERROR"


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return str(uuid.uuid4())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def parse(data, limit=32 * MIB, code="INVALID_SOURCE"):
    def pairs(items):
        obj = dict(items)
        require(len(obj) == len(items), code)
        return obj

    def depth(obj, level):
        if isinstance(obj, (list, dict)):
            require(level <= 64, code)
            for v in (obj.values() if isinstance(obj, dict) else obj):
                depth(v, level + 1)
        elif type(obj) is float:
            require(math.isfinite(obj), code)

    require(len(data) <= limit, "SOURCE_TOO_LARGE")
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=pairs)
        depth(obj, 1)
        canonical(obj)  # Reject lone surrogate escapes too.
        return obj
    except (ValueError, UnicodeError, RecursionError):
        raise Fault(code) from None


def fields(obj, names, code):
    require(type(obj) is dict and obj.keys() == set(names.split()), code)


def integer(n, low, high):
    return type(n) is int and low <= n <= high


def key(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value), "INVALID_KEY")
    return value


def ref(value):
    require(
        type(value) is str
        and re.fullmatch(UUID + r"@[1-9][0-9]{0,18}", value)
        and int(value.split("@")[1]) <= 2**63 - 1,
        "INVALID_REFERENCE",
    )
    return value


def redirected(p):
    try:
        s = p.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, "st_file_attributes", 0) & 0x400)


def safe_path(p):
    p = Path(p).absolute()
    require(not str(p).startswith(("\\\\", "//")), "UNSAFE_PATH")
    require(".." not in p.parts and not any(redirected(q) for q in (p, *p.parents)), "UNSAFE_PATH")
    return p


def unprotected(p):
    p = safe_path(p)
    require(not any(os.path.lexists(q / name) for q in (p, *p.parents) for name in MARKERS), "UNSAFE_PATH")
    return p


def relative(name):
    require(type(name) is str and 0 < len(name) <= 512, "UNSAFE_PATH")
    parts = name.split("/")
    for part in parts:
        require(
            part not in ("", ".", "..")
            and not part.endswith((".", " "))
            and not re.search(r'[\\:*?"<>|\x00-\x1f]', part)
            and not PureWindowsPath(part).is_reserved(),
            "UNSAFE_PATH",
        )
    return name


def stable(path, maximum, outside=None):
    path = safe_path(path)
    require(outside is None or not path.is_relative_to(outside), "INVALID_SOURCE")
    require(path.is_file(), "INVALID_SOURCE")

    def identity(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns

    initial = path.stat()
    require(initial.st_size <= maximum, "SOURCE_TOO_LARGE")
    buf = bytearray()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        require(identity(os.fstat(stream.fileno())) == identity(initial), "SOURCE_CHANGED")
        while chunk := stream.read(65536):
            require(len(buf) + len(chunk) <= maximum, "SOURCE_TOO_LARGE")
            buf.extend(chunk)
            digest.update(chunk)
        require(identity(os.fstat(stream.fileno())) == identity(initial), "SOURCE_CHANGED")
    require(identity(path.stat()) == identity(initial) and len(buf) == initial.st_size, "SOURCE_CHANGED")
    return bytes(buf), digest.hexdigest()
