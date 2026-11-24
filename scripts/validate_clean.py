"""Copy only project source/examples/tests to a fresh folder and run acceptance."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=root/"runs")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per acceptance command")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    dest = args.out.resolve() / ("clean-validation-" + uuid.uuid4().hex)
    workspace = dest / "workspace"
    workspace.mkdir(parents=True)
    for name in ("reproproof", "tests", "examples", "docs", "scripts", "skills", "templates", "verified_examples"):
        shutil.copytree(root / name, workspace / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if (root / '.github').is_dir():
        shutil.copytree(root / '.github', workspace / '.github')
    for name in ("start.py", "README.md", "CODEX_PROMPT.md", "requirements.in", "requirements-auth.txt", "requirements.lock.txt", "requirements-authoring.txt", "mcp.servers.example.json", "mcp.figures.example.json"):
        shutil.copyfile(root / name, workspace / name)
    # Repository safety tests need the same ignore policy and reviewed-fixture hashes.
    for name in ('.gitignore','.gitattributes','.env.example','.artifact-runtime.example.json','CONTRIBUTING.md'):
        if (root/name).is_file():shutil.copyfile(root/name,workspace/name)
    env = {**os.environ, "PYTHONUTF8": "1"}
    commands = {
        "tests": ["-m", "unittest", "discover", "-s", "tests", "-v"],
        "demo": ["start.py", "demo"],
        "branches": ["start.py", "demo-branches"],
        "evaluation": ["start.py", "evaluate"],
        "project_demo": ["scripts/demo_research_project.py"],
        "transfer": ["scripts/benchmark_transfer.py"],
        "adapters": ["-m", "reproproof", "list"],
        "agent_offline": ["start.py", "ask", "--question", "比较现有资料的证据缺口", "--provider", "offline",
                          "--no-network", "--embedding", "lexical", "--source", "examples/open_question/field_note.md",
                          "--source", "examples/open_question/review_note.md"],
    }
    result = {"python": sys.version, "workspace": str(workspace), "commands": {}}
    for label, command_args in commands.items():
        completed = subprocess.run([sys.executable, *command_args], cwd=workspace, env=env,
                                   capture_output=True, timeout=args.timeout)
        (dest / (label + ".stdout.log")).write_bytes(completed.stdout)
        (dest / (label + ".stderr.log")).write_bytes(completed.stderr)
        item = {"command": [sys.executable, *command_args], "exit_code": completed.returncode,
                "stdout": str(dest / (label + ".stdout.log")),
                "stderr": str(dest / (label + ".stderr.log"))}
        if completed.returncode == 0 and label != "tests":
            item["result"] = json.loads(completed.stdout.decode("utf-8"))
        result["commands"][label] = item
    replays = []
    for manifest in sorted((workspace / "verified_examples").rglob("manifest.json")):
        completed = subprocess.run([sys.executable, "-m", "reproproof", "replay", str(manifest.parent)],
                                   cwd=workspace, env=env, capture_output=True, timeout=30)
        replays.append(json.loads(completed.stdout.decode("utf-8")))
    result["old_bundle_replays"] = replays
    result["passed"] = (all(r["exit_code"] == 0 for r in result["commands"].values())
                        and len(replays) == 6 and all(r.get("verification_recomputed") for r in replays)
                        and result["commands"]["project_demo"].get("result", {}).get("passed") is True
                        and result["commands"]["transfer"].get("result", {}).get("summary", {}).get("revised", {}).get("correct") == 8)
    output = dest / "acceptance.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": result["passed"], "acceptance": str(output),
                      "workspace": str(workspace), "old_replays": len(replays)}, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
