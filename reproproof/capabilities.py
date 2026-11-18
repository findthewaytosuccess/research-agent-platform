"""Reviewed capability declarations and non-executing protocol preflight.

Readiness means that a bounded, registered computation can be attempted. It is
not a scientific verdict, nor a substitute for the adapter's independent check.
Existing adapters are intentionally unchanged so version-1 receipts replay.
"""
import csv
import json
import math
from copy import deepcopy
from pathlib import Path

from .engine import normalize_case, read_json, safe_file
from .registry import ADAPTERS


MAX_PROTOCOL_BYTES = 1024 * 1024
MAX_INPUT_BYTES = 12 * 1024 * 1024


CAPABILITIES = {
    "ode_decay": {
        "name": "ode_decay", "mode": "execute",
        "description": "执行线性衰减初值问题的前向欧拉积分，以离散闭式递推与连续解析解独立核验。",
        "required_evidence": ["初值 y0、衰减率 k、终止时间 end_time、步数 steps", "预先给定终点绝对误差容限", "协议来源文件"],
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "parameters_schema": {
            "type": "object", "required": ["method", "y0", "k", "end_time", "steps"],
            "properties": {"method": {"const": "forward_euler"}, "y0": {"type": "number"},
                           "k": {"type": "number", "exclusiveMinimum": 0},
                           "end_time": {"type": "number", "exclusiveMinimum": 0},
                           "steps": {"type": "integer", "minimum": 1, "maximum": 20000}},
            "additionalProperties": False,
        },
        "claim_schema": {"type": "object", "required": ["metric", "absolute_tolerance"],
                         "properties": {"metric": {"const": "endpoint_absolute_error"},
                                        "absolute_tolerance": {"type": "number", "minimum": 0}},
                         "additionalProperties": False},
        "limitations": "只核验指定线性初值问题及步数，不能推出任意微分方程的精度。",
        "next_experiment": "保持初值、衰减率和终止时间不变，将步数加倍（仍不超过 20000），比较独立核验的终点误差，以区分离散误差与递推实现错误。",
    },
    "table_summary": {
        "name": "table_summary", "mode": "execute",
        "description": "执行 CSV 的 count/mean/min/max；验证端以 Decimal 从冻结 CSV 重新计算。",
        "required_evidence": ["含目标数值列的 UTF-8 CSV", "统计操作、等值筛选规则", "预先给定目标值及绝对容差", "协议来源文件"],
        "input_schema": {"type": "object", "required": ["table"],
                         "properties": {"table": {"type": "string"}}, "additionalProperties": False},
        "parameters_schema": {
            "type": "object", "required": ["operation", "column"],
            "properties": {"operation": {"enum": ["count", "mean", "min", "max"]},
                           "column": {"type": "string", "minLength": 1},
                           "where": {"type": "object", "additionalProperties": {"type": "string"}}},
            "additionalProperties": False,
        },
        "claim_schema": {"type": "object", "required": ["expected", "absolute_tolerance"],
                         "properties": {"expected": {"type": "number"},
                                        "absolute_tolerance": {"type": "number", "minimum": 0}},
                         "additionalProperties": False},
        "limitations": "只证明指定行、列和筛选规则的算术一致性；单位、独立样品、校准和因果解释需另外取证。",
        "next_experiment": "取得带独立样品编号、单位及采集条件的新批次原始记录；冻结同一列与筛选规则后再计算，并比较批次差异与批次内重复测量差异。",
    },
    "paired_comparison": {
        "name": "paired_comparison", "mode": "execute",
        "description": "按相同实例/轨迹配对，比较候选平均值与各基线重复的均值、最好值，独立核算两种口径下的胜平负。",
        "required_evidence": ["长表 CSV，一行一个单位、方法、重复编号、有限指标值", "目标方法、基线、指标方向、缺失策略、胜率阈值"],
        "input_schema": {"type": "object", "required": ["table"], "properties": {"table": {"type": "string"}}, "additionalProperties": False},
        "parameters_schema": {
            "type": "object", "required": ["unit_column", "method_column", "repeat_column", "value_column",
                                          "candidate", "baselines", "direction", "missing", "candidate_repeats"],
            "properties": {
                **{k: {"type": "string", "minLength": 1} for k in ("unit_column", "method_column", "repeat_column", "value_column", "candidate")},
                "baselines": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"type": "string", "minLength": 1}},
                "direction": {"enum": ["lower", "higher"]}, "missing": {"enum": ["reject", "complete"]},
                **{k: {"type": "integer", "minimum": 1, "maximum": 100000} for k in ("candidate_repeats", "baseline_repeats")}},
            "additionalProperties": False},
        "claim_schema": {"type": "object", "required": ["rule", "min_win_rate"], "additionalProperties": False,
                         "properties": {"rule": {"enum": ["mean", "best"]}, "min_win_rate": {"type": "number", "minimum": 0, "maximum": 1}}},
        "limitations": "描述冻结输入中完整配对的胜率；未观测单位、其他预算与显著性需要额外论证。",
        "next_experiment": "在新实例或独立噪声轨迹上固定口径、重复次数和评价指标，检查相同结论是否保持。",
    },
    "jssp_schedule": {
        "name": "jssp_schedule", "mode": "audit",
        "description": "核验已有标准不可抢占排程的工序、先后顺序、机器互斥与工期；不运行求解器。",
        "required_evidence": ["原始 jobs 实例", "逐工序完整排程与存档工期", "预先给定目标工期", "协议来源文件"],
        "input_schema": {"type": "object", "required": ["instance", "schedule"],
                         "properties": {"instance": {"type": "string"}, "schedule": {"type": "string"}},
                         "additionalProperties": False},
        "parameters_schema": {"type": "object", "required": ["semantics"],
                              "properties": {"semantics": {"const": "standard_nonpreemptive_jssp"}},
                              "additionalProperties": False},
        "claim_schema": {"type": "object", "required": ["metric", "expected"],
                         "properties": {"metric": {"const": "feasible_makespan"},
                                        "expected": {"type": "integer", "minimum": 0}},
                         "additionalProperties": False},
        "limitations": "只审计已有排程的可行性及目标工期，不证明求解器已重跑或全局最优性。",
        "next_experiment": "保持原始实例不变，提供第二份独立生成的逐工序排程；在比较工期前逐项复核机器互斥和工序先后，以区分标量工期吻合与真实可行性。",
    },
}


def _check(value, schema, label, gaps):
    """Small explicit validator for the schema subset used by reviewed tools."""
    kind = schema.get("type")
    matches = {
        "object": isinstance(value, dict),
        "string": isinstance(value, str),
        "array": isinstance(value, list),
        "number": type(value) in (int, float) and _finite(value),
        "integer": type(value) is int,
    }
    if kind and not matches[kind]:
        gaps.append(f"{label} 必须是 {kind}（数值必须有限且不能是布尔值）。")
        return
    if "const" in schema and value != schema["const"]:
        gaps.append(f"{label} 必须为 {schema['const']!r}。")
    if "enum" in schema and value not in schema["enum"]:
        gaps.append(f"{label} 不在允许值 {schema['enum']} 中。")
    if kind in {"number", "integer"}:
        if "minimum" in schema and value < schema["minimum"]:
            gaps.append(f"{label} 不得小于 {schema['minimum']}。")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            gaps.append(f"{label} 必须大于 {schema['exclusiveMinimum']}。")
        if "maximum" in schema and value > schema["maximum"]:
            gaps.append(f"{label} 超出执行预算上限 {schema['maximum']}。")
    if kind == "string" and ("minLength" in schema and not value.strip()):
        gaps.append(f"{label} 不得为空。")
    if kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            gaps.append(f"{label} 元素数量超出范围。")
        for index, item in enumerate(value):
            _check(item, schema["items"], f"{label}.{index}", gaps)
    if kind == "object":
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                gaps.append(f"缺少 {label}.{key}。")
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                gaps.append(f"{label} 的字段名必须是非空字符串。")
            elif key in props:
                _check(item, props[key], f"{label}.{key}", gaps)
            elif schema.get("additionalProperties") is False:
                gaps.append(f"未支持的协议字段 {label}.{key}。")
            elif isinstance(schema.get("additionalProperties"), dict):
                _check(item, schema["additionalProperties"], f"{label}.{key}", gaps)


def _finite(value):
    try:
        return math.isfinite(value)
    except (TypeError, OverflowError):
        return False


def list_capabilities():
    """Return detached metadata for only allow-listed, declared tools."""
    return [deepcopy(value) for name, value in CAPABILITIES.items() if name in ADAPTERS]


def inspect_case(path: Path, question: str | None = None) -> dict:
    """Check supplied protocol and resource existence without producing results.

    CSV checks read the header only: malformed rows and failed computations
    remain explicit execution failures, never claimed as successful experiments.
    """
    result = {"adapter": None, "mode": None, "title": Path(path).name,
              "ready": False, "gaps": [], "protocol": {}, "capability": {}}
    gaps = result["gaps"]
    try:
        path = Path(path).resolve()
        if not path.is_file() or path.stat().st_size > MAX_PROTOCOL_BYTES:
            raise ValueError("协议文件不存在或超过 1 MiB。")
        protocol = read_json(path)
        if isinstance(protocol, dict):
            result["protocol"] = protocol
            result.update({k: protocol.get(k, result[k]) for k in ("adapter", "mode", "title")})
        normalize_case(protocol)
        name = protocol["adapter"]
        if name not in ADAPTERS or name not in CAPABILITIES:
            gaps.append(f"没有注册且声明能力的领域适配器：{name}；需要提供方法、输入 schema 和独立核验器。")
            return result
        capability = deepcopy(CAPABILITIES[name])
        result["capability"] = capability
        if protocol["mode"] != ADAPTERS[name][1] or protocol["mode"] != capability["mode"]:
            gaps.append(f"协议模式不匹配：{name} 只允许 {capability['mode']}。")
        for key, schema_name in (("inputs", "input_schema"), ("parameters", "parameters_schema"), ("claim", "claim_schema")):
            _check(protocol[key], capability[schema_name], key, gaps)
        available = {}
        for key, filename in [("source", protocol["source"]), *protocol["inputs"].items()]:
            try:
                target = safe_file(path.parent, filename)
                if target.stat().st_size > MAX_INPUT_BYTES:
                    raise ValueError("单个文件超出 12 MiB 读取预算")
                if target.stat().st_size == 0:
                    raise ValueError("文件为空")
                available[key] = target
            except (OSError, ValueError, RuntimeError) as exc:
                gaps.append(f"缺少可用证据 {key} ({filename})：{type(exc).__name__}: {exc}")
        if not gaps and name == "table_summary":
            with available["table"].open(encoding="utf-8-sig", newline="") as handle:
                headers = next(csv.reader(handle), [])
            wanted = [protocol["parameters"]["column"], *protocol["parameters"].get("where", {})]
            if len(set(headers)) != len(headers) or any(column not in headers for column in wanted):
                gaps.append("CSV 缺少协议要求的目标列或筛选列，或者表头存在重复列名。")
        if not gaps and name == "paired_comparison":
            from .adapters.paired_comparison import COLUMNS, validate_parameters, validate_claim
            p = protocol["parameters"]
            validate_parameters(p)
            validate_claim(protocol["claim"])
            with available["table"].open(encoding="utf-8-sig", newline="") as handle:
                header = next(csv.reader(handle), [])
            if len(header) != len(set(header)) or any(p[k] not in header for k in COLUMNS):
                gaps.append("配对比较 CSV 必须具备协议要求的四个不同列，表头不能重复。")
        if not gaps and question is not None:
            from .protocol_scope import protocol_alignment
            applicable, reason = protocol_alignment(question, protocol)
            result["alignment"] = {"applicable": applicable, "reason": reason}
            if not applicable:
                gaps.append(reason)
        result["ready"] = not gaps
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ArithmeticError, csv.Error) as exc:
        gaps.append(f"协议预检失败：{type(exc).__name__}: {exc}")
    return result


def hypothesis_for(protocol: dict) -> dict | None:
    """Form a falsifiable, scoped hypothesis from a declared protocol only.

    This does not invent missing scientific conditions or claim execution.
    Domain-specific follow-ups are supplied by the capability declaration.
    """
    if not isinstance(protocol, dict):
        return None
    name = protocol.get("adapter")
    capability = CAPABILITIES.get(name) if isinstance(name, str) else None
    if not capability or not isinstance(protocol.get("claim"), dict):
        return None
    gaps = []
    _check(protocol["claim"], capability["claim_schema"], "claim", gaps)
    if gaps:
        return None
    claim = json.dumps(protocol["claim"], ensure_ascii=False, allow_nan=False, sort_keys=True)
    return {
        "statement": f"在协议 {protocol.get('id', '未命名')} 及其冻结输入范围内，预先声明的可检验主张为 {claim}。",
        "prediction": f"独立核验所得指标及必需约束应满足 {claim}。尚未观测。",
        "falsification": "独立核验产生 mismatch，或任何必需约束不成立即可反驳此协议主张；证据不足、执行失败不等于科学反证。",
        "next_experiment": capability["next_experiment"],
        "unknown_conditions": {"units": None, "control_variables": None, "independent_samples": None,
                               "measurement_uncertainty": None, "external_validity": None},
        "scope": capability["limitations"],
        "status": "proposed",
    }
