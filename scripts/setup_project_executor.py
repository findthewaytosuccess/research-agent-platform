"""Verify the pinned project-local Pi installation, optionally install from npm lockfile."""

import argparse, json, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.orchestration.pi_rpc import INSTALL, installation


def setup(install=False):
    node = shutil.which("node")
    if not node:
        raise ValueError("Node 22.19+ required")
    version = subprocess.check_output([node, "--version"], text=True).strip()
    if tuple(map(int, version.lstrip("v").split(".")[:2])) < (22, 19):
        raise ValueError("Node 22.19+ required")
    if install:
        INSTALL.mkdir(parents=True, exist_ok=True)
        for name in ("package.json", "package-lock.json"):
            src = ROOT / "integrations/pi" / name
            dest = INSTALL / name
            if dest.exists() and dest.read_bytes() != src.read_bytes():
                raise ValueError(
                    "Existing dependency lock differs; choose a fresh tools directory"
                )
            if not dest.exists():
                shutil.copyfile(src, dest)
        if not (INSTALL / "node_modules").exists():
            subprocess.run(
                [
                    shutil.which("npm.cmd") or shutil.which("npm"),
                    "ci",
                    "--ignore-scripts",
                    "--no-audit",
                    "--no-fund",
                ],
                cwd=INSTALL,
                check=True,
                timeout=240,
            )
    base, cli = installation()
    return dict(
        node=version,
        pi=subprocess.check_output([node, str(cli), "--version"], text=True).strip(),
        home=str(base),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--install", action="store_true")
    print(json.dumps(setup(p.parse_args().install)))
