"""Create a new editable working copy of one verified official template."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

from download_official import BASE, validate


def prepare(profile_id, output, use_starter):
    catalog = json.loads((BASE / "catalog.json").read_text(encoding="utf-8"))
    profiles = {p["id"]: p for p in catalog["profiles"]}
    if profile_id not in profiles:
        raise ValueError("可选模板 ID：" + "、".join(profiles))
    profile = profiles[profile_id]
    source = next(s for s in catalog["sources"] if s["id"] == profile["source_id"])
    source_path = BASE / "originals" / source["filename"]
    if not source_path.is_file():
        raise ValueError(f"缺少 {source_path.name}。请先运行 python download_official.py --only {source['id']}")
    receipts_path = BASE / "originals/receipts.json"
    receipts = json.loads(receipts_path.read_text(encoding="utf-8")) if receipts_path.is_file() else {}
    checksum = validate(source_path, source, receipts.get(source["id"], {}).get("sha256"))
    if use_starter and (profile["format"] != "LaTeX" or not profile.get("local_entry")):
        raise ValueError("--starter 适用于随包提供 LaTeX 填稿骨架的配置。Word 可直接使用官方原件工作副本。")
    target = Path(output).absolute()
    if target.exists() or target.is_symlink():
        raise ValueError("目标已存在，请指定新的工作目录。")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        work = Path(tmp) / "project"
        work.mkdir()
        if profile["format"] == "Word":
            entry = work / source_path.name
            shutil.copy2(source_path, entry)
        else:
            with ZipFile(source_path) as archive:
                archive.extractall(work)
            entries = sorted(p for p in work.rglob(profile["official_entry"]) if p.is_file()
                             and "__MACOSX" not in p.relative_to(work).parts)
            if not entries:
                raise ValueError(f"核实原包后仍未定位到官方主文件 {profile['official_entry']}。")
            entry = min(entries, key=lambda p: (len(p.parts), p.as_posix()))
            if profile.get("official_example_generator"):
                use_starter = True
            if use_starter:
                starter = BASE / profile["local_entry"]
                manuscript = entry.parent / "kit-manuscript.tex"
                if manuscript.exists():
                    raise ValueError("原包与工作稿文件同名。请手动创建副本。")
                shutil.copy2(starter, manuscript)
                bib = starter.with_name("references.bib")
                if bib.is_file() and not (entry.parent / bib.name).exists():
                    shutil.copy2(bib, entry.parent / bib.name)
                entry = manuscript
        rel = entry.relative_to(work)
        record = {"profile": profile_id, "official_file": source_path.name, "official_sha256": checksum,
                  "editable_file": rel.as_posix(), "mode": "kit_starter" if use_starter else "official_example",
                  "official_instructions": profile["guidelines"]}
        (work / "template-origin.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.rename(work, target)
    print("工作稿：" + str(target / rel))
    print("原包来源与校验值：" + str(target / "template-origin.json"))
    if profile.get("official_example_generator"):
        print("这份 ACM 官方源码发行包在以下目录运行 latex acmart.ins 后生成 acmart.cls，然后编译 kit-manuscript.tex。")
        print((target / rel).parent)
        print("如需 ACM 原始示例，可另在 samples 子目录运行 latex samples.ins 生成 sigconf.tex。")
    if profile_id == "elsevier-elsarticle":
        ins = next(target.rglob("elsarticle.ins"), None)
        if ins and not ins.with_suffix(".cls").is_file():
            print("该官方发行包以源码分发文类；请在以下目录先运行 latex elsarticle.ins，再编译工作稿。")
            print(ins.parent)
    if profile["format"] == "LaTeX":
        print("请按官方说明编译，保留工作目录内附带的类、样式、图片与许可。需要匿名评审时按目标会议的要求核对模式。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从已校验的官方原件创建独立写作目录。")
    parser.add_argument("profile", help="catalog.json 中的 profiles.id")
    parser.add_argument("output", help="创建一个新的目录")
    parser.add_argument("--starter", action="store_true", help="将随包 LaTeX 骨架放在原示例旁，保留官方示例")
    args = parser.parse_args()
    try:
        prepare(args.profile, args.output, args.starter)
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
