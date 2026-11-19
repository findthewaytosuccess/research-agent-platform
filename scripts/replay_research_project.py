"""Recreate an exported numerical project in a fresh directory and check its predictions."""

import argparse, json, sys, tempfile, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reproproof.orchestration.runtime import replay


def check(package, rerun=True):
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(package) as z:
        root = Path(tmp).resolve()
        if sum(f.file_size for f in z.infolist()) > 24 * 1024**2:
            raise ValueError("Research package too large")
        for f in z.infolist():
            p = (root / f.filename).resolve()
            if not p.is_relative_to(root):
                raise ValueError("Invalid package path")
            if not f.is_dir():
                p.parent.mkdir(exist_ok=True, parents=True)
                p.write_bytes(z.read(f))
        return replay(root, rerun)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--rerun", action="store_true")
    a = p.parse_args()
    print(json.dumps(check(a.package, a.rerun), ensure_ascii=False, indent=2))
