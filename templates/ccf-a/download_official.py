"""Install or verify original template archives from catalog.json (Python 3.8+).

Run from any directory:
    python download_official.py
    python download_official.py --only icml-2026
    python download_official.py --import-dir /path/to/Downloads
    python download_official.py --verify-only
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

BASE = Path(__file__).resolve().parent
MAX_DOWNLOAD = 128 * 1024**2
MAX_EXPANDED = 512 * 1024**2
CHUNK = 256 * 1024
MAX_MEMBERS = 20000


def safe_basename(name):
    return (isinstance(name, str) and name not in {"", ".", ".."}
            and not any(ch in name for ch in "/\\:\x00"))


def validate(path, entry, recorded_hash=None):
    if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= MAX_DOWNLOAD:
        raise ValueError("文件不存在、为空、超过限额或为符号链接。")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    for expected in (entry.get("sha256"), recorded_hash):
        if expected and actual.lower() != expected.lower():
            raise ValueError("文件与已记录的 SHA-256 不一致。")
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_MEMBERS or sum(item.file_size for item in entries) > MAX_EXPANDED:
            raise ValueError("压缩包超过条目或展开大小限额。")
        names, basenames = set(), set()
        for item in entries:
            name = item.filename.replace("\\", "/")
            member = PurePosixPath(name)
            if (member.is_absolute() or ".." in member.parts or re.match(r"^[A-Za-z]:", name)
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError("压缩包包含不可移植的文件路径或符号链接。")
            if not item.is_dir():
                if name in names:
                    raise ValueError("压缩包包含重复条目。")
                names.add(name)
                basenames.add(member.name)
        for alternatives in entry.get("members", []):
            if not any(key in names or key in basenames for key in alternatives):
                raise ValueError("未找到预期成员：" + " 或 ".join(alternatives))
        if entry["filename"].lower().endswith(".docx"):
            if not {"[Content_Types].xml", "word/document.xml"} <= names:
                raise ValueError("文件缺少 Word OPC 必需成员。")
        if archive.testzip() is not None:
            raise ValueError("压缩包 CRC 校验失败。")
    return actual


def copy_bounded(source, dest):
    size = 0
    with dest.open("wb") as out:
        for block in iter(lambda: source.read(CHUNK), b""):
            size += len(block)
            if size > MAX_DOWNLOAD:
                raise ValueError("文件超过 128 MiB 限额。")
            out.write(block)
        out.flush()
        os.fsync(out.fileno())


def fetch(url, dest, timeout):
    req = Request(url, headers={"User-Agent": "AcademicTemplateKit/1.0"})
    for attempt in range(3):
        try:
            with urlopen(req, timeout=timeout) as response:
                final = response.geturl()
                if urlsplit(final).scheme != "https":
                    raise ValueError("最终下载地址须使用 HTTPS。")
                copy_bounded(response, dest)
            return final
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def require_entry(entry):
    if not isinstance(entry, dict) or not safe_basename(entry.get("filename")) or not safe_basename(entry.get("id")):
        raise ValueError("模板标识或文件名无效。")
    if not entry["filename"].lower().endswith((".zip", ".docx")):
        raise ValueError("仅支持 ZIP 或 DOCX 官包。")
    url = urlsplit(entry.get("url", ""))
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("官方地址须为不含凭据的 HTTPS URL。")
    members = entry.get("members", [])
    if not isinstance(members, list) or not all(isinstance(m, list) and m and
                             all(isinstance(n, str) and n for n in m) for m in members):
        raise ValueError("members 必须列出必需成员的备选文件名。")
    if entry.get("sha256") and not re.fullmatch(r"[0-9a-fA-F]{64}", entry["sha256"]):
        raise ValueError("目录中的 SHA-256 格式无效。")


def process(entry, originals, args, receipts):
    filename, ident = entry["filename"], entry["id"]
    target = originals / filename
    recorded = receipts.get(ident, {}).get("sha256")
    if target.is_symlink():
        raise ValueError("拒绝写入符号链接。")
    if target.exists():
        actual = validate(target, entry, recorded)
        mode = "existing"
        location = receipts.get(ident, {}).get("download_url")
    else:
        if args.verify_only:
            raise ValueError("原包尚未存在。")
        fd, tmp_name = tempfile.mkstemp(prefix="template-", suffix=".part", dir=originals)
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            if args.import_dir:
                candidate = args.import_dir / filename
                if not candidate.is_file() or candidate.stat().st_size > MAX_DOWNLOAD:
                    raise ValueError("导入目录找不到符合限额的 " + filename)
                with candidate.open("rb") as stream:
                    copy_bounded(stream, tmp)
                mode, location = "local_import", None
            else:
                location = fetch(entry["url"], tmp, args.timeout)
                mode = "https_download"
            actual = validate(tmp, entry, recorded)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    if not args.verify_only and (ident not in receipts or mode != "existing"):
        receipts[ident] = {"filename": filename, "sha256": actual, "size_bytes": target.stat().st_size,
                           "catalog_url": entry["url"], "acquisition": mode, "download_url": location,
                           "recorded_utc": datetime.now(timezone.utc).isoformat()}
        fd, tmp_name = tempfile.mkstemp(prefix="receipt-", suffix=".tmp", dir=originals)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(receipts, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_name, originals / "receipts.json")
        finally:
            Path(tmp_name).unlink(missing_ok=True)
    print(f"[OK] {ident}  {filename}  sha256={actual}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--verify-only", action="store_true", help="验证本地文件与已记录哈希，完全离线")
    modes.add_argument("--import-dir", type=Path, help="从此目录按目录清单的文件名导入，不联网")
    ap.add_argument("--only", nargs="+", metavar="ID", help="仅处理给定的模板 ID")
    ap.add_argument("--timeout", type=float, default=20, help="每次网络 I/O 的超时秒数")
    args = ap.parse_args()
    if not 0 < args.timeout <= 300:
        ap.error("--timeout 须在 (0, 300] 秒内。")
    data = json.loads((BASE / "catalog.json").read_text(encoding="utf-8-sig"))
    sources = data["sources"]
    for item in sources:
        require_entry(item)
    ids = [x["id"] for x in sources]
    if len(set(ids)) != len(ids) or len({x["filename"].casefold() for x in sources}) != len(sources):
        raise ValueError("模板目录有重复 ID 或文件名。")
    if args.only and set(args.only) - set(ids):
        ap.error("未知 ID：" + ", ".join(sorted(set(args.only) - set(ids))))
    chosen = [x for x in sources if not args.only or x["id"] in args.only]
    originals = BASE / "originals"
    if originals.is_symlink():
        raise ValueError("originals 须为真实目录。")
    originals.mkdir(exist_ok=True)
    lock = originals / ".updating"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("另一次处理正在运行；若上次进程异常终止，确认无人运行后可移除 originals/.updating。")
    try:
        file = originals / "receipts.json"
        if file.is_symlink():
            raise ValueError("回执路径无效。")
        receipts = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
        if not isinstance(receipts, dict):
            raise ValueError("回执格式损坏。")
        failed = 0
        for item in chosen:
            try:
                process(item, originals, args, receipts)
            except (ValueError, OSError, BadZipFile, RuntimeError, EOFError) as exc:
                print(f"[ERROR] {item['id']}: {exc}", file=sys.stderr)
                failed += 1
        return 1 if failed else 0
    finally:
        lock.rmdir()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(2)

