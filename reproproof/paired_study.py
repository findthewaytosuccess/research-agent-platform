"""Freeze a user-selected paired-comparison design and CSV into a portable protocol."""
from pathlib import Path
import uuid

from .adapters.paired_comparison import validate_claim, validate_parameters
from .engine import replay, run_case, write_json


def prepare_paired_case(csv_path, dest, parameters, claim):
    validate_parameters(parameters)
    validate_claim(claim)
    with Path(csv_path).open("rb") as source:
        data = source.read(12 * 1024 * 1024 + 1)
    if len(data) > 12 * 1024 * 1024 or not data:
        raise ValueError("CSV must be nonempty and no larger than 12 MiB.")
    folder = Path(dest).resolve() / ("paired-protocol-" + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    (folder / "observations.csv").write_bytes(data)
    title = f"配对比较 {parameters['candidate']} 与 {', '.join(parameters['baselines'])} 的严格胜率"
    (folder / "design.md").write_text(
        f"# {title}\n\n指标列 {parameters['value_column']}，方向 {parameters['direction']}，"
        f"配对单位列 {parameters['unit_column']}，主张口径 {claim['rule']}，胜率阈值 {claim['min_win_rate']}。\n"
        "研究选择由提交者指定。重复次数、缺失规则和方法的标识见冻结协议。\n", encoding="utf-8")
    path = folder / "case.json"
    write_json(path, {"id": folder.name, "title": title, "mode": "execute", "adapter": "paired_comparison",
                      "inputs": {"table": "observations.csv"}, "source": "design.md",
                      "parameters": parameters, "claim": claim})
    return path


def run_paired(csv_path, dest, parameters, claim):
    path = prepare_paired_case(csv_path, dest, parameters, claim)
    run = run_case(path, Path(dest))
    bundle = Path(run["run_dir"])
    result = {"case_path": str(path), **replay(bundle)}
    if (bundle / "report.md").is_file():
        result["report"] = str(bundle / "report.md")
    return result
