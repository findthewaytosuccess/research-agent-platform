"""Exact immutable member inventories; reconstruction accepts no archive input."""

from pathlib import Path
import re
from .contracts import MIB, fields, integer, parse, relative, require, safe_path, sha, stable

BAD = "NATIVE_VALIDATION_FAILED"


def validate_names(names):
    seen = set()
    directories = {}
    files = set()
    for name in names:
        parts = relative(name).split("/")
        fold = name.casefold()
        require(fold not in seen and fold not in directories, "UNSAFE_PATH")
        seen.add(fold)
        files.add(fold)
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            f = d.casefold()
            require(f not in files and directories.setdefault(f, d) == d, "UNSAFE_PATH")


def collect(folder, names=None):
    safe_path(folder)
    if names is None:
        names = []
        for path in folder.rglob("*"):
            safe_path(path)
            if path.is_file():
                names.append(path.relative_to(folder).as_posix())
            else:
                require(path.is_dir(), "UNSAFE_PATH")
    names = sorted(names)
    validate_names(names)
    require(1 <= len(names) <= 64, "SOURCE_TOO_LARGE")
    result = {}
    total = 0
    for name in names:
        data, _ = stable(folder / name, 32 * MIB)
        total += len(data)
        require(total <= 128 * MIB, "SOURCE_TOO_LARGE")
        result[name] = data
    return result


def inventory(engine, files):
    manifest = parse(files["manifest.json"])
    require(
        manifest["run_id"] == engine
        and manifest["sha256"] == {k: sha(v) for k, v in files.items() if k != "manifest.json"},
        BAD,
    )
    for name in ("protocol", "snapshot", "observation", "verification", "receipt", "trace"):
        require(name + ".json" in files, BAD)
    require("report.md" in files, BAD)
    receipt = parse(files["receipt.json"])
    for name in ("protocol", "observation", "verification"):
        require(receipt[name + "_sha256"] == sha(files[name + ".json"]), BAD)
    require(
        receipt["run_id"] == engine
        and receipt["adapter"] == "table_summary"
        and receipt["status"] == manifest["status"] == parse(files["verification.json"])["status"],
        BAD,
    )
    return receipt


def members(reg, db, bundle_ref, kind):
    index = parse(reg.read(db, bundle_ref), MIB)
    fields(index, "bundle_schema_version native_kind native_id members", BAD)
    require(integer(index["bundle_schema_version"], 1, 1) and index["native_kind"] == kind, BAD)
    entries = index["members"]
    require(type(entries) is list and 1 <= len(entries) <= 64, BAD)
    names = []
    total = 0
    for item in entries:
        fields(item, "relative_path artifact_ref sha256 size_bytes", BAD)
        names.append(item["relative_path"])
        record = reg.record(db, item["artifact_ref"])
        require(
            integer(item["size_bytes"], 0, 32 * MIB)
            and record["sha256"] == item["sha256"]
            and record["size_bytes"] == item["size_bytes"],
            BAD,
        )
        total += item["size_bytes"]
    require(total <= 128 * MIB, BAD)
    validate_names(names)
    return index, {item["relative_path"]: item["artifact_ref"] for item in entries}


def rebuild(reg, db, bundle_ref, folder):
    index, refs = members(reg, db, bundle_ref, "reproproof.engine")
    files = {k: reg.read(db, v) for k, v in refs.items()}
    inventory(index["native_id"], files)
    safe_path(folder).mkdir()
    for name, data in files.items():
        dest = safe_path(folder / name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as f:
            f.write(data)
    return refs


def figure_files(folder, table_sha):
    from ..paper_figures.contracts import inspect_exports

    pub = parse(stable(folder / "published.json", MIB)[0])
    candidate = safe_path(Path(pub["candidate"]))
    require(candidate.parent == folder and re.fullmatch(r"candidate-[0-9a-f]{12}", candidate.name), BAD)
    manifest = parse(stable(candidate / "candidate-manifest.json", MIB)[0])
    require(
        pub["files"] == manifest["files"]
        and manifest["run_id"] == candidate.name
        and pub["cache_key"] == manifest["cache_key"]
        and pub["policy"] == manifest["policy"],
        BAD,
    )
    require(all(relative(n) == Path(n).name for n in pub["files"]), BAD)
    names = ["published.json", "request.json", "result.json", candidate.name + "/candidate-manifest.json"]
    names.extend(candidate.name + "/" + n for n in pub["files"])
    files = collect(folder, names)
    required = {
        "figure.png",
        "figure.svg",
        "figure.pdf",
        "plot_data.csv",
        "numeric-checks.json",
        "input-identity.json",
    }
    require(
        required <= pub["files"].keys()
        and all(sha(files[candidate.name + "/" + n]) == v for n, v in pub["files"].items()),
        BAD,
    )
    r = parse(files["result.json"])
    identity = parse(files[candidate.name + "/input-identity.json"])
    require(
        r["published_version"] == candidate.name
        and r["status"] == "completed"
        and r["scientific_status"] == "technical_checks_only"
        and identity["input_sha256"] == table_sha
        and parse(files[candidate.name + "/numeric-checks.json"])["status"] == "passed",
        BAD,
    )
    require(
        pub["artifacts"] == r["artifacts"]
        and all(
            safe_path(Path(path)).parent == candidate and Path(path).name in pub["files"]
            for path in pub["artifacts"].values()
        ),
        BAD,
    )
    require(inspect_exports(candidate)["status"] == "passed", BAD)
    return candidate.name, files
