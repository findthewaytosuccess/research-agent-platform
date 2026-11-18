"""Run python -m reproproof --help to inspect the available commands."""
import argparse
import json
import sys
from pathlib import Path

from .engine import replay, run_case
from .registry import ADAPTERS


def main():
    parser = argparse.ArgumentParser(prog="python -m reproproof")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List registered offline adapters")
    run = commands.add_parser("run", help="Execute a case or verify a supplied artifact")
    run.add_argument("case", type=Path)
    run.add_argument("--out", type=Path, default=Path("runs"))
    check = commands.add_parser("replay", help="Check a bundle and recompute the scientific verdict")
    check.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    if args.command == "list":
        result = {"adapters": [{"name": name, "mode": value[1]} for name, value in ADAPTERS.items()]}
    elif args.command == "replay":
        result = replay(args.run_dir)
    else:
        try:
            result = run_case(args.case, args.out)
        except (OSError, ValueError) as error:
            result = {"status": "blocked", "reason": str(error)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result.get("status") in {"unsupported", "blocked", "integrity_error"} else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
