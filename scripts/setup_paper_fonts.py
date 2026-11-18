"""Fetch official static Noto CJK SC fonts and install them for this Windows user.

Uses fixed upstream release tags. Never replaces a differing existing font.
The cache manifest records origin URLs and the bytes actually downloaded.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import urllib.request
import uuid
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
SOURCES = []
for kind, tag in (("Serif", "Serif2.003"), ("Sans", "Sans2.004")):
    for weight in ("Regular", "Bold"):
        name = f"Noto{kind}CJKsc-{weight}.otf"
        SOURCES.append({"name": name, "kind": "font", "release_tag": tag,
                        "url": f"https://raw.githubusercontent.com/notofonts/noto-cjk/{tag}/{kind}/OTF/SimplifiedChinese/{name}"})
    license_path = "Serif/LICENSE" if kind == "Serif" else "LICENSE"
    SOURCES.append({"name": f"Noto{kind}CJK-LICENSE.txt", "kind": "license", "release_tag": tag,
                    "url": f"https://raw.githubusercontent.com/notofonts/noto-cjk/{tag}/{license_path}"})


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def font_metadata(path):
    """Read the SFNT name and OS/2 tables without an extra Python dependency."""
    data = Path(path).read_bytes()
    if data[:4] != b"OTTO":
        raise ValueError(f"not a static OpenType CFF font: {Path(path).name}")
    tables = {}
    count = struct.unpack_from(">H", data, 4)[0]
    for i in range(count):
        tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if offset + length > len(data):
            raise ValueError("invalid SFNT table bounds")
        tables[tag] = data[offset:offset + length]
    if b"fvar" in tables:
        raise ValueError("expected static font, found variable font")
    name = tables[b"name"]
    _, count, strings = struct.unpack_from(">HHH", name)
    values = {}
    for i in range(count):
        platform, encoding, language, name_id, length, offset = struct.unpack_from(">HHHHHH", name, 6 + 12 * i)
        if platform == 3 and language == 0x409:
            values[name_id] = name[strings + offset:strings + offset + length].decode("utf-16-be")
    family, full_name, postscript = (values.get(k) for k in (1, 4, 6))
    if not family or not full_name or not postscript or "CJK SC" not in family:
        raise ValueError("downloaded font is not the expected Simplified Chinese Noto family")
    fs_type = struct.unpack_from(">H", tables[b"OS/2"], 8)[0]
    if fs_type & 0x0002:
        raise ValueError("font reports restricted embedding rights")
    return {"family": family, "full_name": full_name, "postscript_name": postscript,
            "subfamily": values.get(2), "version": values.get(5), "embedding_fs_type": fs_type,
            "static": True}


def fetch(source, cache, previous):
    target = cache / source["name"]
    known = previous.get(source["name"])
    if target.exists():
        if not known or known.get("url") != source["url"] or digest(target) != known.get("sha256"):
            raise ValueError(f"untracked or changed cached file preserved: {target}")
    else:
        temporary = cache / ("." + source["name"] + "." + uuid.uuid4().hex + ".download")
        try:
            request = urllib.request.Request(source["url"], headers={"User-Agent": "ReproProof-font-setup/1.0"})
            with urllib.request.urlopen(request, timeout=90) as response, temporary.open("xb") as output:
                if response.status != 200:
                    raise ValueError("font download did not return HTTP 200")
                total = 0
                while chunk := response.read(256 * 1024):
                    total += len(chunk)
                    if total > 40 * 1024 * 1024:
                        raise ValueError("font download exceeds expected size bound")
                    output.write(chunk)
            if source["kind"] == "font":
                font_metadata(temporary)
            elif "SIL OPEN FONT LICENSE" not in temporary.read_text(encoding="utf-8"):
                raise ValueError("upstream license does not contain the expected OFL text")
            # Each target belongs to this task cache; still refuse an intervening file.
            if target.exists():
                raise ValueError(f"destination appeared during download, preserved: {target}")
            temporary.rename(target)
        finally:
            if temporary.exists():
                temporary.unlink()
    result = {**source, "path": str(target), "sha256": digest(target), "bytes": target.stat().st_size}
    if source["kind"] == "font":
        result.update(font_metadata(target))
    return result


def install_for_user(fonts):
    if os.name != "nt":
        raise RuntimeError("automatic per-user font installation is only supported on Windows")
    import winreg
    user_fonts = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts"
    user_fonts.mkdir(parents=True, exist_ok=True)
    installed = []
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi.AddFontResourceExW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p)
    gdi.AddFontResourceExW.restype = ctypes.c_int
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Fonts", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        for record in fonts:
            target = user_fonts / Path(record["path"]).name
            if target.exists() and digest(target) != record["sha256"]:
                raise ValueError(f"different existing user font preserved: {target}")
            if not target.exists():
                # Exclusive creation prevents replacing a font used by another workflow.
                with target.open("xb") as dest, Path(record["path"]).open("rb") as source:
                    shutil.copyfileobj(source, dest)
            registry_name = record["full_name"] + " (OpenType)"
            try:
                existing, _ = winreg.QueryValueEx(key, registry_name)
            except FileNotFoundError:
                existing = None
            if existing and Path(existing).resolve() != target.resolve():
                raise ValueError(f"existing font registration preserved: {registry_name}")
            winreg.SetValueEx(key, registry_name, 0, winreg.REG_SZ, str(target))
            loaded = gdi.AddFontResourceExW(str(target), 0, None)
            if loaded == 0:
                raise OSError(f"Windows could not load font: {target.name}")
            installed.append({"family": record["family"], "subfamily": record["subfamily"],
                              "path": str(target), "registry_name": registry_name, "loaded_faces": loaded})
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageTimeoutW.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                         ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t))
    result = ctypes.c_size_t()
    user32.SendMessageTimeoutW(0xFFFF, 0x001D, 0, 0, 2, 1000, ctypes.byref(result))
    return user_fonts, installed


def update_fontconfig(path, directories):
    if path.exists():
        original = path.read_text(encoding="utf-8")
        root = ET.fromstring(original)
        if root.tag != "fontconfig":
            raise ValueError("unexpected existing fontconfig root")
        known = {element.text for element in root.findall("dir")}
        additions = [str(directory).replace("\\", "/") for directory in directories
                     if str(directory).replace("\\", "/") not in known]
        if not additions:
            return
        if "</fontconfig>" not in original:
            raise ValueError("cannot conservatively append to this fontconfig")
        import html
        # Preserve all pre-existing configuration and only add explicit directories.
        updated = original.replace("</fontconfig>", "".join("<dir>" + html.escape(value) + "</dir>" for value in additions) + "</fontconfig>")
    else:
        import html
        updated = '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd"><fontconfig>'
        updated += "".join("<dir>" + html.escape(str(directory).replace("\\", "/")) + "</dir>" for directory in directories)
        updated += "</fontconfig>"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(updated, encoding="utf-8")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".tools/fonts")
    parser.add_argument("--download-only", action="store_true", help="do not install or update fontconfig")
    args = parser.parse_args()
    cache = args.cache.resolve(); cache.mkdir(parents=True, exist_ok=True)
    manifest = cache / "font-manifest.json"
    previous = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    known = {f["name"]: f for f in previous.get("files", [])}
    files, failures = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fetch, source, cache, known): source for source in SOURCES}
        for future in as_completed(futures):
            try:
                files.append(future.result())
            except Exception as exc:
                failures.append({"name": futures[future]["name"], "error": str(exc)})
            partial = {"schema_version": 1, "files": files, "failures": failures, "installation": "not_requested"}
            manifest.write_text(json.dumps(partial, ensure_ascii=False, indent=2), encoding="utf-8")
    if failures:
        raise RuntimeError("some font downloads failed; successful cache records retained: " + json.dumps(failures))
    files.sort(key=lambda record: record["name"])
    result = {"schema_version": 1, "updated_at": datetime.now(timezone.utc).isoformat(),
              "files": files, "installation": "not_requested"}
    # Save origin/hash records before installation, so an installation failure can be retried.
    manifest.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.download_only:
        user_fonts, installed = install_for_user([f for f in files if f["kind"] == "font"])
        result.update(installation="current_user", installed=installed)
        update_fontconfig(ROOT / ".tools/tectonic/fonts.conf", [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", user_fonts, cache])
        manifest.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ready", "manifest": str(manifest), "installation": result["installation"],
                      "fonts": [{k: f[k] for k in ("family", "subfamily", "postscript_name", "sha256")} for f in files if f["kind"] == "font"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
