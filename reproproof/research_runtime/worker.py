"""Internal worker. Wait for the parent to establish process-tree ownership first."""

from pathlib import Path
import sys
from .contracts import Fault, MIB, canonical, io_error_code, parse
from .native import execute


def main():
    if sys.stdin.buffer.read(1) != b"G":
        return 2
    work = Path(sys.argv[1])
    try:
        request = parse((work / "request.json").read_bytes(), MIB)
        result = {"ok": True, "proposal": execute(work, request)}
    except Fault as exc:
        result = {"ok": False, "error": exc.code}
    except OSError as exc:
        result = {"ok": False, "error": io_error_code(exc)}
    except Exception:
        result = {"ok": False, "error": "NATIVE_VALIDATION_FAILED"}
    with (work / "result.json").open("xb") as f:
        f.write(canonical(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
