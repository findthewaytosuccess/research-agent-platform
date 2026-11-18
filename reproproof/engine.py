"""A local evidence runner for registered Python adapters; requires Python 3.10+."""
import hashlib
import json
import platform
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

from . import __version__
from .registry import ADAPTERS, load_adapter


class EvidenceError(ValueError):
    """Invalid case or invalid evidence record."""


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value):
    with path.open("xb") as output:
        output.write(canonical(value) + b"\n")


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 18), b""):
            hasher.update(block)
    return hasher.hexdigest()


def safe_file(root: Path, name: str) -> Path:
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        raise EvidenceError("Expected a relative file path using / separators")
    parts = name.split("/")
    if Path(name).is_absolute() or PureWindowsPath(name).drive or ".." in parts:
        raise EvidenceError(f"Path outside case or evidence bundle is forbidden: {name!r}")
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise EvidenceError(f"Expected a file within the bundle: {name!r}")
    return path


def normalize_case(case):
    if not isinstance(case, dict):
        raise EvidenceError("Case must be a JSON object")
    for key in ("id", "title", "adapter", "mode", "source"):
        if not isinstance(case.get(key), str) or not case[key].strip():
            raise EvidenceError(f"Missing or invalid case field: {key}")
    for key in ("inputs", "parameters", "claim"):
        if not isinstance(case.get(key), dict):
            raise EvidenceError(f"Expected an object in case field: {key}")
    if any(not isinstance(value, str) or not value for value in case["inputs"].values()):
        raise EvidenceError("Each input must reference a relative file")
    if case["mode"] not in ("audit", "execute"):
        raise EvidenceError("mode must be audit or execute")
    return case


def snapshot_inputs(run_dir, root, case):
    files = {}
    def snapshot(source_name, target_stem):
        source = safe_file(root, source_name)
        extension = source.suffix if source.suffix.isascii() and source.suffix[1:].isalnum() else ""
        relative = f"snapshots/{target_stem}{extension}"
        with source.open("rb") as src, (run_dir / relative).open("xb") as dest:
            shutil.copyfileobj(src, dest)
        return relative

    (run_dir / "snapshots").mkdir()
    source = snapshot(case["source"], "source")
    for idx, (key, value) in enumerate(sorted(case["inputs"].items())):
        files[key] = snapshot(value, f"input-{idx:03d}")
    return {"source": source, "inputs": files}


def verdict(value):
    allowed = {"supported", "mismatch", "insufficient_evidence"}
    if not isinstance(value, dict) or value.get("status") not in allowed:
        raise EvidenceError("Adapter returned an invalid verification status")
    if not isinstance(value.get("metrics"), dict) or not isinstance(value.get("reason"), str):
        raise EvidenceError("Adapter verification must include a reason and metrics")
    canonical(value)
    return value


def report_text(case, receipt, result):
    if case["adapter"] == "paired_comparison":
        from .adapters.paired_comparison import comparison_report
        return comparison_report(case, receipt, result)
    input_label = "本轮调用适配器计算" if case["mode"] == "execute" else "本轮核验已有产物"
    return "\n".join([
        f"# {case['title']}", "",
        f"- 任务：{case['id']}",
        f"- 运行：{receipt['run_id']}",
        f"- 适配器：{case['adapter']}",
        f"- 模式：{case['mode']}（{input_label}）",
        f"- 结论：{result['status']}",
        f"- 核验说明：{result['reason']}", "",
        "## 独立核验所得指标", "",
        "```json", json.dumps(result["metrics"], ensure_ascii=False, indent=2, allow_nan=False), "```", "",
        "协议见 protocol.json，输入快照映射见 snapshot.json。"
        "observation.json 记录本轮使用的原始产物，verification.json 保存适配器的核验结果。", "",
    ])


def now():
    return datetime.now(timezone.utc).isoformat()


def index_files(run_dir):
    hashes = {}
    for path in sorted(run_dir.rglob("*")):
        if path.is_symlink():
            raise EvidenceError("Evidence bundles must not contain symbolic links")
        if path.is_file() and path != run_dir / "manifest.json":
            relative = path.relative_to(run_dir).as_posix()
            hashes[relative] = digest(path)
    return hashes


def run_case(case_path: Path, output: Path):
    run_id = uuid.uuid4().hex
    output.mkdir(parents=True, exist_ok=True)
    bundle = output.resolve() / run_id
    bundle.mkdir(exist_ok=False)
    trace = []
    def event(kind, **fields):
        trace.append({"event": kind, "time_utc": now(), **fields})
    def finalize(status, reason=""):
        write_json(bundle / "trace.json", trace)
        write_json(bundle / "manifest.json", {"format": 1, "run_id": run_id,
                   "status": status, "reason": reason, "sha256": index_files(bundle)})
        return {"run_id": run_id, "run_dir": str(bundle), "status": status, "reason": reason}

    event("run_started", run_id=run_id)
    try:
        case = normalize_case(read_json(case_path))
        write_json(bundle / "protocol.json", case)
        name = case["adapter"]
        if name not in ADAPTERS:
            event("unsupported_adapter", adapter=name)
            return finalize("unsupported", f"没有注册领域适配器：{name}")
        adapter, expected_mode = load_adapter(name)
        if case["mode"] != expected_mode:
            raise EvidenceError(f"{name} supports mode={expected_mode}; requested {case['mode']}")
        mapping = snapshot_inputs(bundle, case_path.parent, case)
        write_json(bundle / "snapshot.json", mapping)
        paths = {key: safe_file(bundle, relative) for key, relative in mapping["inputs"].items()}
        pinned = {rel: digest(safe_file(bundle, rel)) for rel in
                  [mapping["source"], *mapping["inputs"].values()]}
        event("input_snapshots_ready", mode=case["mode"])
        observation = adapter.produce(paths, dict(case["parameters"]))
        if not isinstance(observation, dict):
            raise EvidenceError("Observation must be a JSON object")
        write_json(bundle / "observation.json", observation)
        event("experiment_executed" if case["mode"] == "execute" else "existing_artifact_loaded")
        result = verdict(adapter.verify(paths, case["parameters"], case["claim"], read_json(bundle / "observation.json")))
        if any(digest(safe_file(bundle, rel)) != sha for rel, sha in pinned.items()):
            raise EvidenceError("An input snapshot changed during execution")
        write_json(bundle / "verification.json", result)
        receipt = {"run_id": run_id, "adapter": name, "adapter_sha256": digest(Path(adapter.__file__)),
                   "engine_version": __version__, "python_version": platform.python_version(),
                   "protocol_sha256": digest(bundle / "protocol.json"),
                   "observation_sha256": digest(bundle / "observation.json"),
                   "verification_sha256": digest(bundle / "verification.json"), "status": result["status"]}
        write_json(bundle / "receipt.json", receipt)
        (bundle / "report.md").write_text(report_text(case, receipt, result), encoding="utf-8")
        event("verification_finished", status=result["status"])
        return finalize(result["status"], result["reason"])
    except (OSError, ValueError, KeyError, RuntimeError, TypeError, ArithmeticError, ImportError) as error:
        reason = f"{type(error).__name__}: {error}"
        event("run_blocked", reason=reason)
        return finalize("blocked", reason)


def _replay(bundle):
    manifest = read_json(safe_file(bundle, "manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("format") != 1:
        raise EvidenceError("Unsupported manifest format")
    checksums = manifest.get("sha256")
    if not isinstance(checksums, dict) or "trace.json" not in checksums:
        raise EvidenceError("Missing checksum index")
    for relative, value in checksums.items():
        if digest(safe_file(bundle, relative)) != value:
            raise EvidenceError(f"SHA-256 mismatch: {relative}")
    if checksums != index_files(bundle):
        raise EvidenceError("Evidence file inventory differs from the manifest")
    run_id = manifest["run_id"]
    trace = read_json(bundle / "trace.json")
    if not trace or trace[0].get("run_id") != run_id:
        raise EvidenceError("Trace run ID mismatch")
    if manifest["status"] in {"unsupported", "blocked"}:
        required_event = {"unsupported": "unsupported_adapter", "blocked": "run_blocked"}[manifest["status"]]
        if trace[-1].get("event") != required_event:
            raise EvidenceError("Invalid terminal event for incomplete run")
        return {"run_id": run_id, "run_dir": str(bundle), "status": manifest["status"],
                "reason": manifest["reason"], "verification_recomputed": False}
    case = normalize_case(read_json(bundle / "protocol.json"))
    receipt = read_json(bundle / "receipt.json")
    adapter, mode = load_adapter(case["adapter"])
    if receipt["run_id"] != run_id or receipt["adapter"] != case["adapter"] or mode != case["mode"]:
        raise EvidenceError("Receipt binding mismatch")
    if receipt["adapter_sha256"] != digest(Path(adapter.__file__)):
        raise EvidenceError("Adapter version differs from the recorded version")
    for stem in ("protocol", "observation", "verification"):
        if checksums[stem + ".json"] != receipt[stem + "_sha256"]:
            raise EvidenceError(f"Receipt hash mismatch: {stem}")
    snapshot = read_json(bundle / "snapshot.json")
    if set(snapshot["inputs"]) != set(case["inputs"]):
        raise EvidenceError("Protocol and input snapshot names differ")
    safe_file(bundle, snapshot["source"])
    inputs = {k: safe_file(bundle, name) for k, name in snapshot["inputs"].items()}
    observation = read_json(bundle / "observation.json")
    expected = verdict(read_json(bundle / "verification.json"))
    actual = verdict(adapter.verify(inputs, case["parameters"], case["claim"], observation))
    if canonical(actual) != canonical(expected) or expected["status"] != manifest["status"] or receipt["status"] != expected["status"]:
        raise EvidenceError("Verification replay differs from the recorded result")
    if trace[-1].get("status") != actual["status"] or manifest["reason"] != actual["reason"]:
        raise EvidenceError("Verdict is inconsistent with the run trace or manifest")
    if (bundle / "report.md").read_text(encoding="utf-8") != report_text(case, receipt, actual):
        raise EvidenceError("Human-readable report disagrees with the verification")
    return {"run_id": run_id, "run_dir": str(bundle), "status": actual["status"],
            "reason": actual["reason"], "verification_recomputed": True, "metrics": actual["metrics"]}


def replay(bundle: Path):
    try:
        return _replay(bundle.resolve())
    except (OSError, ValueError, KeyError, RuntimeError, TypeError, ArithmeticError, ImportError, IndexError, AttributeError) as error:
        return {"run_dir": str(bundle), "status": "integrity_error",
                "verification_recomputed": False, "reason": f"{type(error).__name__}: {error}"}
