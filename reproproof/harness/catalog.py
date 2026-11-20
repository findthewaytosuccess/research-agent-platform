"""Immutable local plugin snapshots and workspace configuration."""

import asyncio
import csv
from contextlib import closing, contextmanager
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from ..analyst.model import save
from ..mcp_client import MCPHub
from ..rag import _tokens

PKG = re.compile(r"[a-z][a-z0-9.-]{0,62}")
SKILL = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
BASE = Path(__file__).resolve().parents[2]
SKILLS = BASE / "skills" / "research-harness"
PERMISSIONS = {"artifacts.read", "artifacts.write"}
MAX_BYTES = 4 * 1024**2


def skill_metadata(path):
    body = path.read_text(encoding="utf-8-sig")
    parts = body.split("---", 2)
    if len(parts) != 3 or parts[0].strip() or len(body) > 32000:
        raise ValueError("Invalid SKILL.md frontmatter or size")
    meta = yaml.safe_load(parts[1])
    if (
        not isinstance(meta, dict)
        or not SKILL.fullmatch(str(meta.get("name", "")))
        or not isinstance(meta.get("description"), str)
    ):
        raise ValueError("Skill requires a name and description")
    if (
        len(meta["name"]) > 64
        or not 1 <= len(meta["description"].strip()) <= 1024
        or not parts[2].strip()
    ):
        raise ValueError("Invalid skill size or empty steps")
    return meta, parts[2].strip()


def plugin_process(base, req, work, timeout=25):
    work.mkdir(parents=True, exist_ok=True)
    save(work / "call.json", req)
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"SYSTEMROOT", "TEMP", "TMP", "WINDIR", "PATH", "LANG"}
    }
    cmd = [
        sys.executable,
        "-I",
        str(Path(__file__).with_name("plugin_worker.py")),
        str(base.resolve()),
        str((work / "call.json").resolve()),
        str((work / "result.json").resolve()),
    ]
    save(work / "command.json", cmd)
    with (
        (work / "stdout.log").open("wb") as stdout,
        (work / "stderr.log").open("wb") as stderr,
    ):
        run = subprocess.run(
            cmd,
            env=env,
            cwd=work,
            timeout=max(1, timeout),
            stdout=stdout,
            stderr=stderr,
        )
    if run.returncode:
        msg = (work / "stderr.log").read_text(errors="replace").splitlines()
        raise ValueError(
            "Plugin failed: " + (msg[-1][:350] if msg else str(run.returncode))
        )
    path = work / "result.json"
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Plugin produced no bounded JSON result")
    return json.loads(path.read_bytes())


class Catalog:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.base = self.root / "research-capabilities"
        self.base.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS packages(id TEXT PRIMARY KEY, digest TEXT, enabled INT, spec TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY, digest TEXT, public INT, meta TEXT)"
            )

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.base / "catalog.sqlite", timeout=20)) as db, db:
            yield db

    def install(self, src, enabled=True):
        src = Path(src).resolve(strict=True)
        with tempfile.TemporaryDirectory(dir=self.base) as tmp:
            stage = Path(tmp) / "pkg"
            stage.mkdir()
            if src.is_file() and src.name == "SKILL.md":
                meta, _ = skill_metadata(src)
                shutil.copyfile(src, stage / "SKILL.md")
                save(
                    stage / "reproproof.plugin.json",
                    dict(
                        id="skill." + meta["name"],
                        schema_version=1,
                        version="1.0.0",
                        name=meta["name"],
                        description=meta["description"],
                        skills=["."],
                    ),
                )
            elif src.is_dir() and (src / "reproproof.plugin.json").is_file():
                size = 0
                for p in src.rglob("*"):
                    rel = p.relative_to(src)
                    if any(x.startswith(".") or x == "__pycache__" for x in rel.parts):
                        continue
                    if p.is_symlink() or p.resolve() != src / rel:
                        raise ValueError("Linked plugin members are unsupported")
                    if not p.is_file():
                        continue
                    size += p.stat().st_size
                    if size > MAX_BYTES or len(rel.parts) > 8:
                        raise ValueError("Package exceeds limit")
                    if not p.name.lower().startswith(("license","notice","copying")) and p.suffix.lower() not in {
                        ".py",
                        ".js",
                        ".md",
                        ".json",
                        ".txt",
                        ".csv",
                        ".yaml",
                        ".yml",
                    }:
                        raise ValueError("Unsupported package member")
                    target = stage / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(p, target)
            else:
                raise ValueError("Select a plugin folder or SKILL.md")
            m = json.loads((stage / "reproproof.plugin.json").read_bytes())
            if (
                m.get("schema_version") != 1
                or not PKG.fullmatch(m["id"])
                or not isinstance(m.get("name"), str)
                or not isinstance(m.get("description"), str)
                or set(m.get("requires_capabilities", [])) - PERMISSIONS
            ):
                raise ValueError("Unsupported plugin manifest or permissions")
            Version(m["version"])
            if not SpecifierSet(m.get("python_requires", "")).contains(
                ".".join(map(str, sys.version_info[:3]))
            ):
                raise ValueError("Python version incompatible")
            h = hashlib.sha256()
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    h.update(
                        p.relative_to(stage).as_posix().encode()
                        + b"\0"
                        + hashlib.sha256(p.read_bytes()).digest()
                    )
            digest = h.hexdigest()
            tools = (
                plugin_process(stage, {"action": "inspect"}, Path(tmp) / "inspect")
                if m.get("entry_point")
                else []
            )
            skills = []
            for rel in m.get("skills", []):
                path = (stage / rel / "SKILL.md").resolve()
                if not path.is_relative_to(stage):
                    raise ValueError("Skill outside plugin")
                meta, _ = skill_metadata(path)
                skills.append(
                    dict(
                        name=meta["name"],
                        description=meta["description"],
                        path=path.relative_to(stage).as_posix(),
                        requires=meta.get("metadata", {}).get("requires", []),
                    )
                )
            from ..orchestration.tasks import declarations
            spec = dict(manifest=m, tools=tools, skills=skills, research_tasks=declarations(stage,m))
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                immutable = self.base / digest
                if not immutable.exists():
                    stage.rename(immutable)
                db.execute(
                    "INSERT OR REPLACE INTO packages VALUES(?,?,?,?)",
                    (m["id"], digest, int(enabled), json.dumps(spec)),
                )
        return m["id"]

    def enable(self, ident, on):
        with self.db() as db:
            if not db.execute(
                "UPDATE packages SET enabled=? WHERE id=?", (int(on), ident)
            ).rowcount:
                raise ValueError("Unknown plugin")

    def dataset(self, path, public=False):
        raw = Path(path).read_bytes()
        if len(raw) > MAX_BYTES:
            raise ValueError("CSV exceeds limit")
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        rows = list(reader)
        if (
            not rows
            or len(rows) > 50000
            or not reader.fieldnames
            or len(set(reader.fieldnames)) != len(reader.fieldnames)
            or any(None in r or None in r.values() for r in rows)
        ):
            raise ValueError("Require nonempty rectangular CSV with unique headers")
        h = hashlib.sha256(raw).hexdigest()
        ident = "csv-" + h[:20]
        meta = dict(
            name=Path(path).name, columns=reader.fieldnames, count=len(rows), sha256=h
        )
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            target = self.base / (h + ".csv")
            if not target.exists():
                target.write_bytes(raw)
            db.execute(
                "INSERT OR REPLACE INTO datasets VALUES(?,?,?,?)",
                (ident, h, int(public), json.dumps(meta)),
            )
        return ident

    def datasets(self):
        with self.db() as db:
            return {
                k: dict(**json.loads(v), public=bool(pub))
                for k, pub, v in db.execute("SELECT id,public,meta FROM datasets")
            }

    def rows(self, meta):
        raw = (self.base / (meta["sha256"] + ".csv")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
            raise ValueError("Dataset digest changed")
        return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))

    def packages(self):
        with self.db() as db:
            return [
                dict(id=k, digest=d, enabled=bool(on), **json.loads(s))
                for k, d, on, s in db.execute("SELECT * FROM packages ORDER BY id")
            ]

    def entries(self, servers=()):
        result = {}
        for p in sorted(SKILLS.glob("*/SKILL.md")):
            m, _ = skill_metadata(p)
            result["skill." + m["name"]] = dict(
                kind="skill", description=m["description"], path=str(p), requires=[]
            )
        for pkg in self.packages():
            if not pkg["enabled"]:
                continue
            for task in pkg.get("research_tasks",[]):
                from ..orchestration.tasks import capability
                result[pkg["id"]+"."+task["name"]]=capability(task,pkg["digest"],self.base/pkg["digest"])
            for tool in pkg["tools"]:
                result[pkg["id"] + "." + tool["name"]] = dict(
                    **tool,
                    kind="python",
                    base=str(self.base / pkg["digest"]),
                    digest=pkg["digest"],
                )
            for skill in pkg["skills"]:
                result[pkg["id"] + "/" + skill["name"]] = {
                    **skill,
                    "kind": "skill",
                    "path": str(self.base / pkg["digest"] / skill["path"]),
                }
        hub = MCPHub(self.root / "mcp.servers.json", BASE)
        for name in servers:
            snap = asyncio.run(hub.inspect(name))
            for tool in snap["tools"]:
                if tool["allowed"] and tool["automatic_allowed"]:
                    result["mcp." + name + "." + tool["name"]] = dict(
                        kind="mcp",
                        description=tool.get("description", ""),
                        server=name,
                        name=tool["name"],
                        input_schema=tool["inputSchema"],
                        version=snap["protocol_version"],
                    )
            for item in snap["resources"]:
                key = (
                    "resource."
                    + name
                    + "."
                    + hashlib.sha256(item["uri"].encode()).hexdigest()[:12]
                )
                result[key] = dict(
                    kind="resource",
                    description=item.get("description") or item["name"],
                    server=name,
                    uri=item["uri"],
                    input_schema={
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                )
        return result


def discover(entries, query, limit=12):
    query = set(_tokens(query))
    return sorted(
        entries,
        key=lambda k: (
            -len(query & set(_tokens(k + " " + entries[k]["description"]))),
            k,
        ),
    )[:limit]
