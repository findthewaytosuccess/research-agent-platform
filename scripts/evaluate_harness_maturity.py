"""Run the original eight V6 long conversations through an exact product checkout."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--suite", type=Path, required=True)
    p.add_argument("--checkout", type=Path, default=ROOT)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--tokens", type=int, choices=(128000, 256000), required=True)
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    dest = a.out.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    freeze = json.loads((a.suite / "freeze.json").read_bytes())
    rows = [
        {**s, "tokens": a.tokens, "cap": 100}
        for s in freeze["scenarios"]
        if s["kind"] == "long"
    ]
    if len(rows) != 8 or any(len(s["turns"]) != 20 for s in rows):
        raise ValueError("The eight 20-turn scenarios are required")
    for n, digest in freeze["sources"].items():
        if Path(n).name != n:
            raise ValueError("Unexpected input name")
        src = a.suite / n
        if hashlib.sha256(src.read_bytes()).hexdigest() != digest:
            raise ValueError("Material version mismatch")
        shutil.copy2(src, dest / n)
    checkout = a.checkout.resolve()
    spec = dict(
        scenarios=rows,
        original_suite_hash=hashlib.sha256(
            (a.suite / "freeze.json").read_bytes()
        ).hexdigest(),
        working_window_bytes=64000,
        cumulative_tokens=a.tokens,
        calls_per_scenario=100,
        source_files={
            p.relative_to(checkout).as_posix(): hashlib.sha256(
                p.read_bytes()
            ).hexdigest()
            for p in (checkout / "reproproof").rglob("*.py")
        },
        scoring="Original mechanisms and independent blinded semantic rubric. Report the original queue-only view and an additional audit including eventual assistant responses. Missing control/old-row evidence fails.",
    )
    (dest / "freeze.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf8"
    )
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "REPROPROOF_CONTEXT_BYTES": "64000",
        "REPROPROOF_PI_HOME": str(ROOT / ".tools/pi-1.5.2"),
    }
    return subprocess.call(
        [
            sys.executable,
            str(checkout / "scripts/evaluate_conversation_memory.py"),
            "--arm",
            "B1",
            "--out",
            str(dest),
            "--workers",
            str(a.workers),
        ],
        cwd=checkout,
        env=env,
    )


if __name__ == "__main__":
    raise SystemExit(main())
