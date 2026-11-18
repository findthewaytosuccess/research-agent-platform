"""Auditable finite-horizon reproduction of an explicitly registered paper case.

Execution and verification are different implementations: the worker updates
EMA recursively; the verifier computes its closed form for the periodic input.
"""
import csv
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path, PureWindowsPath
import platform
import shutil
import subprocess
import sys
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
RECIPE_ID = "adam_counterexample"
METHODS = ("sgd", "adam", "amsgrad", "amsgrad_without_max")
DEFAULTS = {"C": 3.0, "alpha": 0.5, "steps": 3000}
SOURCE_REFS = [
    {"page": 4, "section": "3 / Theorem 1", "quote": "minimum regret",
     "fact": "F=[-1,1]; periodic gradients C,-1,-1, C>2; beta1=0, beta2=1/(1+C^2); comparator x*=-1."},
    {"page": 10, "section": "Appendix A / Proof of Theorem 1", "quote": "assume that the initial point is",
     "fact": "x1=1; alpha_t=alpha/sqrt(t); alpha<sqrt(1-beta2); positive iterates and x_(3k+1)=1."},
    {"page": 3, "section": "Section 2 footnote 1", "quote": "remove the debiasing step",
     "fact": "Use the paper's analysis form without Adam bias correction or epsilon."},
    {"page": 5, "section": "Algorithm 2 AMSGRAD", "quote": "Algorithm 2 AMSG RAD",
     "fact": "AMSGRAD retains the maximum historical second moment before the projected update."},
]
LIMITATIONS = [
    "仅复现§3/附录A的指定一维在线凸反例及AMSGRAD对照，不是整篇论文、Figure 1或MNIST/CIFAR实证的完整复现。",
    "C=3、alpha=0.5、3000步是本项目预先固定的有限预算实例；作者给的是条件与渐近主张，不是这些默认数值。",
    "有限轨迹支持该实例的定性现象，不构成无穷步收敛定理的新证明，也不说明Adam在所有任务失败。",
    "实验确定性，无随机数据或随机种子；不将重复同一轨迹当作独立样本或置信区间。",
    "子进程只执行审核的本地worker、采用最小环境和超时；没有网络调用，但不是OS容器/网络沙箱。",
]


class ReproductionError(ValueError):
    pass


def list_recipes():
    return [{"id": RECIPE_ID, "recipe_id": RECIPE_ID,
             "paper_ids": ["arxiv:1904.09237"], "title": "On the Convergence of Adam and Beyond",
             "authors": ["Sashank J. Reddi", "Satyen Kale", "Sanjiv Kumar"], "year": 2018,
             "paper_url": "https://arxiv.org/abs/1904.09237",
             "paper_pdf_url": "https://arxiv.org/pdf/1904.09237",
             "scope": LIMITATIONS[0], "reproduction_level": "bounded_theorem_counterexample",
             "parameters": dict(DEFAULTS),
             "parameter_sources": {"C": "reviewed_design_choice satisfying paper C>2",
                                   "alpha": "reviewed_design_choice satisfying paper alpha<sqrt(1-beta2)",
                                   "steps": "reviewed_finite_budget; not an author-reported horizon"},
             "fixed_paper_parameters": {"beta1": 0, "beta2": "1/(1+C^2)", "x1": 1,
                                        "domain": [-1, 1], "gradient_cycle": ["C", -1, -1],
                                        "step_schedule": "alpha/sqrt(t)", "bias_correction": False, "epsilon": 0},
             "source_refs": deepcopy(SOURCE_REFS),
             "evidence_keywords": ["minimum regret", "initial point", "debiasing", "AMSGRAD"],
             "budget": {"cpu_only": True, "gpu_required": False, "wall_timeout_seconds": 60,
                        "maximum_steps": 12000, "maximum_output_bytes": 16 * 1024 * 1024},
             "experiments": [{"phase": "baseline", "method": "sgd"}, {"phase": "method", "method": "adam"},
                             {"phase": "method", "method": "amsgrad"}, {"phase": "ablation", "method": "amsgrad_without_max"}],
             "acceptance": ["完整轨迹与周期梯度EMA闭式及投影公式一致。",
                            "Adam每个三步周期末回到+1，所有迭代为正；长期记忆移除消融等价Adam。",
                            "在声明的有限默认预算中，SGD/AMSGRAD平均遗憾更低且末点更靠近-1。"],
             "limitations": list(LIMITATIONS)}]


def _json(path):
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ReproductionError("missing or oversized evidence file")
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parameters(parameters):
    if parameters is None:
        parameters = dict(DEFAULTS)
    if not isinstance(parameters, dict) or set(parameters) - set(DEFAULTS):
        raise ReproductionError("unknown recipe parameters")
    p = {**DEFAULTS, **parameters}
    if any(type(p[k]) not in (int, float) or not math.isfinite(p[k]) for k in ("C", "alpha")):
        raise ReproductionError("C and alpha must be finite numbers, not booleans")
    c, alpha, steps = p["C"], p["alpha"], p["steps"]
    if not 2 < c <= 10 or not 0 < alpha < math.sqrt(1 - 1 / (1 + c * c)):
        raise ReproductionError("require 2<C<=10 and 0<alpha<sqrt(1-beta2)")
    if type(steps) is not int or not 30 <= steps <= 12000 or steps % 3:
        raise ReproductionError("steps must be a multiple of three in [30,12000]")
    return p


def _path(bundle, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative or ".." in relative.split("/") or PureWindowsPath(relative).drive or Path(relative).is_absolute():
        raise ReproductionError("evidence path escapes bundle")
    candidate = bundle / relative
    if candidate.is_symlink():
        raise ReproductionError("evidence symlinks are forbidden")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(bundle.resolve()) or not resolved.is_file():
        raise ReproductionError("evidence path escapes bundle")
    return resolved


def _inventory(bundle):
    result = {}
    for path in sorted(bundle.rglob("*")):
        if path.is_symlink():
            raise ReproductionError("evidence symlinks are forbidden")
        if path.is_file() and path.name != "manifest.json":
            result[path.relative_to(bundle).as_posix()] = _sha(path)
    return result


def _verify(bundle, protocol):
    p = _parameters(protocol["parameters"])
    c, alpha, steps = p["C"], p["alpha"], p["steps"]
    beta = 1 / (1 + c * c)
    def second_moment(t):
        # Closed form of (1-beta)*sum(beta**(t-i)*g_i**2), g=(C,-1,-1,...).
        q, phase = divmod(t - 1, 3)
        spikes = beta ** phase * (-math.expm1(3 * (q + 1) * math.log(beta))) / (1 - beta ** 3)
        return -math.expm1(t * math.log(beta)) + (1 - beta) * (c * c - 1) * spikes
    metrics, compared = {}, 0
    raw = _path(bundle, "raw/trajectories.csv")
    if raw.stat().st_size > 16 * 1024 * 1024:
        raise ReproductionError("trajectory exceeds output budget")
    with raw.open(encoding="utf-8", newline="") as handle:
        rows = csv.DictReader(handle)
        expected_fields = {"method", "t", "gradient", "x_before", "x_after", "v", "normalizer", "step_size", "loss", "cumulative_regret"}
        if set(rows.fieldnames or []) != expected_fields:
            raise ReproductionError("trajectory columns differ from protocol")
        adam_points = []
        for method in METHODS:
            x, losses, grad_sum, minimum = 1.0, [], 0.0, 1.0
            cycle_ends = []
            for t in range(1, steps + 1):
                row = next(rows, None)
                if row is None or row["method"] != method or row["t"] != str(t):
                    raise ReproductionError("missing, reordered or wrongly labelled trajectory row")
                values = {k: float(row[k]) for k in expected_fields - {"method", "t"}}
                if not all(math.isfinite(v) for v in values.values()):
                    raise ReproductionError("trajectory contains nonfinite values")
                g = c if (t - 1) % 3 == 0 else -1.0
                v = second_moment(t)
                last_spike = t - (t - 1) % 3
                denominator = 1.0 if method == "sgd" else math.sqrt(second_moment(last_spike) if method == "amsgrad" else v)
                step = alpha / math.sqrt(t)
                unconstrained = x - step * g / denominator
                next_x = -1.0 if unconstrained < -1 else 1.0 if unconstrained > 1 else unconstrained
                losses.append(g * x)
                grad_sum += g
                regret = math.fsum(losses) + abs(grad_sum)
                expected = {"gradient": g, "x_before": x, "x_after": next_x, "v": v, "normalizer": denominator,
                            "step_size": step, "loss": g*x, "cumulative_regret": regret}
                for key, target in expected.items():
                    if not math.isclose(values[key], target, rel_tol=2e-10, abs_tol=2e-10):
                        raise ReproductionError(f"independent trajectory mismatch: {method} step {t} field {key}")
                if not -1 <= values["x_after"] <= 1:
                    raise ReproductionError("projection constraint violated")
                if method == "adam":
                    adam_points.append(values["x_after"])
                if method == "amsgrad_without_max" and not math.isclose(values["x_after"], adam_points[t-1], abs_tol=1e-12):
                    raise ReproductionError("remove-max ablation does not reproduce Adam")
                x = next_x
                minimum = min(minimum, expected["x_before"], x)
                if t % 3 == 0:
                    cycle_ends.append(x)
                compared += 1
            metrics[method] = {"endpoint": x, "average_regret": regret / steps, "cumulative_regret": regret,
                               "min_iterate": minimum, "cycle_endpoint_min": min(cycle_ends), "cycle_endpoint_max": max(cycle_ends)}
        if next(rows, None) is not None:
            raise ReproductionError("unexpected extra trajectory rows")
    claimed = _json(_path(bundle, "raw/worker-metrics.json"))
    if set(claimed) != set(metrics):
        raise ReproductionError("worker metrics inventory mismatch")
    for method, actual in metrics.items():
        if set(claimed[method]) != set(actual):
            raise ReproductionError("worker metric fields mismatch")
        for key, value in actual.items():
            if type(claimed[method][key]) not in (int,float) or not math.isclose(claimed[method][key], value, rel_tol=2e-10, abs_tol=2e-10):
                raise ReproductionError(f"reported metric differs from raw trajectory: {method}.{key}")
    checks = {"adam_positive_iterates": metrics["adam"]["min_iterate"] > 0,
              "adam_cycle_returns_to_one": math.isclose(metrics["adam"]["cycle_endpoint_min"], 1, abs_tol=1e-10),
              "adam_matches_remove_max_ablation": True,
              "sgd_lower_finite_average_regret": metrics["sgd"]["average_regret"] < metrics["adam"]["average_regret"],
              "amsgrad_lower_finite_average_regret": metrics["amsgrad"]["average_regret"] < metrics["adam"]["average_regret"],
              "amsgrad_closer_to_comparator": abs(metrics["amsgrad"]["endpoint"]+1) < abs(metrics["adam"]["endpoint"]+1)}
    return {"status": "supported" if all(checks.values()) else "mismatch", "verification_recomputed": True,
            "scope": list_recipes()[0]["scope"], "rows_checked": compared, "metrics": metrics, "checks": checks,
            "oracle": "periodic-gradient EMA closed form; independent projection and math.fsum loss/regret recomputation",
            "reason": "指定有限轨迹满足预注册反例及对照条件。" if all(checks.values()) else "轨迹计算一致，但至少一项有限预算对照主张不成立。"}


def _report(protocol, verification):
    rows = ["# Adam 凸反例：有限预算复现报告", "", list_recipes()[0]["scope"], "",
            f"结论：{verification['status']}；独立重算：{verification['verification_recomputed']}。", "",
            "## 预先固定的实验实例", "", "```json", json.dumps(protocol["parameters"], ensure_ascii=False, indent=2), "```", "",
            "C、alpha与步数是本项目设计选择；论文提供函数序列、约束和更新规则。", "",
            "## 独立核验指标", "", "| 方法 | 末点 | 平均遗憾 | 最小迭代值 |", "|---|---:|---:|---:|"]
    for name, m in verification.get("metrics", {}).items():
        rows += [f"| {name} | {m['endpoint']:.10g} | {m['average_regret']:.10g} | {m['min_iterate']:.10g} |"]
    rows += ["", "## 判定与限制", "", verification["reason"], ""] + ["- " + v for v in LIMITATIONS]
    rows += ["", "![有限步数迭代与平均遗憾](curves.png)", "",
             "[矢量曲线](curves.svg) · [原始轨迹](raw/trajectories.csv) · [核验](verification.json) · [回执](receipt.json) · [协议](protocol.json)", "",
             "来源：[原论文](https://arxiv.org/pdf/1904.09237)，物理页3–5与10（§2、§3、Algorithm 2、Appendix A）。", ""]
    return "\n".join(rows)


def _plot(bundle):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    data = {m: {"t": [], "x": [], "regret": []} for m in METHODS}
    with (bundle / "raw/trajectories.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            t = int(row["t"])
            # Every complete cycle, keeping a fixed phase, removes plot aliasing.
            if t % 3 == 0:
                values = data[row["method"]]
                values["t"].append(t)
                values["x"].append(float(row["x_after"]))
                values["regret"].append(float(row["cumulative_regret"])/t)
    colors = {"sgd": "#6b7280", "adam": "#d44c43", "amsgrad": "#17796f", "amsgrad_without_max": "#af81ba"}
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), layout="constrained")
    for method, values in data.items():
        kw = {"color": colors[method], "label": method.replace("_", " "), "linewidth": 1.7,
              "linestyle": "--" if method == "amsgrad_without_max" else "-"}
        axes[0].plot(values["t"], values["x"], **kw)
        axes[1].plot(values["t"], values["regret"], **kw)
    axes[0].axhline(-1, color="#333333", linestyle=":", linewidth=1, label="optimal fixed comparator")
    axes[0].set(ylabel="Cycle-end iterate x", xlabel="Update number", ylim=(-1.08, 1.08))
    axes[1].set(ylabel="Average regret R(T)/T", xlabel="Update number")
    for ax in axes:
        ax.grid(alpha=.18)
        ax.spines[["top", "right"]].set_visible(False)
    axes[1].legend(frameon=False, fontsize=8)
    fig.suptitle("Finite-horizon reproduction of the periodic convex counterexample", fontsize=11)
    fig.savefig(bundle / "curves.png", dpi=180)
    fig.savefig(bundle / "curves.svg")
    plt.close(fig)


def run_recipe(recipe_id, out: Path, parameters=None):
    if recipe_id != RECIPE_ID:
        raise ReproductionError("unknown or unaudited reproduction recipe")
    p = _parameters(parameters)
    bundle = Path(out).resolve() / ("reproduction-" + uuid.uuid4().hex)
    bundle.mkdir(parents=True)
    (bundle / "raw").mkdir()
    worker = Path(__file__).with_name("reproduction_worker.py")
    frozen = bundle / "worker-snapshot.py"
    shutil.copyfile(worker, frozen)
    protocol = {"schema_version": 1, "recipe_id": recipe_id, "parameters": p, "methods": list(METHODS),
                "paper_ids": ["arxiv:1904.09237"], "scope": list_recipes()[0]["scope"],
                "fixed_paper_parameters": list_recipes()[0]["fixed_paper_parameters"],
                "parameter_sources": list_recipes()[0]["parameter_sources"], "source_refs": SOURCE_REFS,
                "limitations": LIMITATIONS}
    _write(bundle / "protocol.json", protocol)
    environment = {"python": sys.version, "executable": sys.executable, "platform": platform.platform(),
                   "dependencies": {"worker": "Python standard library only", "plotting": {"matplotlib": importlib.metadata.version("matplotlib")}}, "worker_sha256": _sha(frozen),
                   "verifier_sha256": _sha(Path(__file__)), "isolation": "reviewed subprocess; not container",
                   "wall_timeout_seconds": 60, "max_steps": 12000, "credentials_inherited": False}
    _write(bundle / "environment.json", environment)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "PATH") if k in os.environ}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    command = [sys.executable, "-I", str(frozen), "--protocol", str(bundle / "protocol.json"), "--out", str(bundle / "raw")]
    tick = time.perf_counter()
    execution = {"command": command, "started_at": datetime.now(timezone.utc).isoformat(), "phase_order": ["baseline", "method", "ablation", "evaluate"]}
    try:
        completed = subprocess.run(command, cwd=bundle, env=env, capture_output=True, timeout=60,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        (bundle / "stdout.log").write_bytes(completed.stdout)
        (bundle / "stderr.log").write_bytes(completed.stderr)
        execution.update(exit_code=completed.returncode, elapsed_seconds=time.perf_counter()-tick)
        if completed.returncode:
            raise ReproductionError("reviewed worker exited unsuccessfully; see stderr.log")
        verification = _verify(bundle, protocol)
    except (subprocess.TimeoutExpired, OSError, ValueError, KeyError, ArithmeticError) as exc:
        execution.update(elapsed_seconds=time.perf_counter()-tick, error=f"{type(exc).__name__}: {exc}")
        verification = {"status": "blocked", "verification_recomputed": False, "metrics": {}, "reason": execution["error"]}
    _write(bundle / "execution.json", execution)
    _write(bundle / "verification.json", verification)
    if verification["verification_recomputed"]:
        _plot(bundle)
    receipt = {"format": 1, "recipe_id": recipe_id, "run_id": bundle.name, "status": verification["status"],
               "worker_sha256": _sha(frozen), "verifier_sha256": _sha(Path(__file__)),
               "protocol_sha256": _sha(bundle / "protocol.json"), "verification_sha256": _sha(bundle / "verification.json")}
    _write(bundle / "receipt.json", receipt)
    (bundle / "report.md").write_text(_report(protocol, verification), encoding="utf-8")
    _write(bundle / "manifest.json", {"format": 1, "recipe_id": recipe_id, "status": verification["status"], "files": _inventory(bundle)})
    return {"run_dir": str(bundle), "status": verification["status"], "metrics": verification["metrics"],
            "verification": verification, "artifacts": {p.relative_to(bundle).as_posix(): str(p) for p in bundle.rglob("*") if p.is_file()},
            "limitations": list(LIMITATIONS)}


def replay_recipe(run_dir):
    bundle = Path(run_dir).resolve()
    try:
        manifest = _json(_path(bundle, "manifest.json"))
        if manifest.get("format") != 1 or manifest.get("recipe_id") != RECIPE_ID or not isinstance(manifest.get("files"), dict):
            raise ReproductionError("invalid reproduction manifest")
        for name, expected in manifest["files"].items():
            if _sha(_path(bundle, name)) != expected:
                raise ReproductionError("evidence hash mismatch: " + name)
        if manifest["files"] != _inventory(bundle):
            raise ReproductionError("evidence inventory changed")
        protocol = _json(_path(bundle, "protocol.json"))
        if protocol.get("recipe_id") != RECIPE_ID or protocol.get("methods") != list(METHODS) or protocol.get("fixed_paper_parameters") != list_recipes()[0]["fixed_paper_parameters"]:
            raise ReproductionError("protocol identity or algorithm semantics changed")
        metadata = {"schema_version": 1, "paper_ids": ["arxiv:1904.09237"], "scope": list_recipes()[0]["scope"],
                    "parameter_sources": list_recipes()[0]["parameter_sources"], "source_refs": SOURCE_REFS,
                    "limitations": LIMITATIONS}
        if any(protocol.get(k) != v for k, v in metadata.items()):
            raise ReproductionError("protocol paper/scope/evidence binding changed")
        receipt = _json(_path(bundle, "receipt.json"))
        if receipt.get("run_id") != bundle.name or receipt.get("recipe_id") != RECIPE_ID:
            raise ReproductionError("receipt binding mismatch")
        if receipt["worker_sha256"] != _sha(_path(bundle, "worker-snapshot.py")) or receipt["worker_sha256"] != _sha(Path(__file__).with_name("reproduction_worker.py")) or receipt["verifier_sha256"] != _sha(Path(__file__)):
            raise ReproductionError("reviewed implementation version changed")
        if receipt["protocol_sha256"] != _sha(bundle / "protocol.json") or receipt["verification_sha256"] != _sha(bundle / "verification.json"):
            raise ReproductionError("receipt hashes disagree")
        expected = _json(_path(bundle, "verification.json"))
        if manifest["status"] != expected["status"] or receipt["status"] != expected["status"]:
            raise ReproductionError("status binding mismatch")
        if expected["status"] == "blocked":
            return {"run_dir": str(bundle), **expected}
        actual = _verify(bundle, protocol)
        if actual != expected or (bundle / "report.md").read_text(encoding="utf-8") != _report(protocol, actual):
            raise ReproductionError("independent replay disagrees with saved verification/report")
        return {"run_dir": str(bundle), **actual}
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        return {"run_dir": str(bundle), "status": "integrity_error", "verification_recomputed": False,
                "metrics": {}, "reason": f"{type(exc).__name__}: {exc}"}
