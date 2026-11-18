"""Strict numeric CSV summaries. No imputation, causal inference or unit conversion."""
import csv
import math
import statistics
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

ALLOWED = ("count", "mean", "min", "max")


def _select(inputs: dict[str, Path], parameters: dict):
    operation = parameters.get("operation")
    column = parameters.get("column")
    where = parameters.get("where", {})
    if operation not in ALLOWED or not isinstance(column, str) or not isinstance(where, dict):
        raise ValueError("请指定 count/mean/min/max、数值列和可选字符串等值筛选条件。")
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in where.items()):
        raise ValueError("筛选字段和值须为字符串。")
    with inputs["table"].open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        if len(set(headers)) != len(headers) or any(x not in headers for x in [column, *where]):
            raise ValueError("缺少列或存在重复列名。")
        for row in reader:
            if None in row or any(x is None for x in row.values()):
                raise ValueError("CSV 行与表头不一致。")
            if all(row[key] == value for key, value in where.items()):
                yield row[column]


def produce(inputs: dict, parameters: dict) -> dict:
    values = [float(v) for v in _select(inputs, parameters)]
    if not values or not all(map(math.isfinite, values)):
        raise ValueError("严格数值分析需要至少一条匹配记录，每条记录须为有限数值。")
    ops = {"mean": statistics.fmean, "count": len, "max": max, "min": min}
    return {"operation": parameters["operation"], "row_count": len(values),
            "value": ops[parameters["operation"]](values)}


def verify(inputs: dict, parameters: dict, claim: dict, observation: dict) -> dict:
    def result(status, reason, metrics):
        return {"status": status, "reason": reason, "metrics": metrics}
    if "expected" not in claim or "absolute_tolerance" not in claim:
        return result("insufficient_evidence", "缺少预先声明的目标值或允许的绝对误差。", {})
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            values = [Decimal(v.strip()) for v in _select(inputs, parameters)]
            if not values or any(not v.is_finite() for v in values):
                return result("insufficient_evidence", "无有效数据或有非有限值。", {})
            expected = Decimal(str(claim["expected"]))
            tolerance = Decimal(str(claim["absolute_tolerance"]))
            if not expected.is_finite() or not tolerance.is_finite() or tolerance < 0:
                raise ValueError("目标或容差无效。")
            values.sort()
            op = parameters["operation"]
            if op == "mean":
                value = sum(values, Decimal(0)) / len(values)
            else:
                value = {"count": Decimal(len(values)), "min": values[0], "max": values[-1]}[op]
            metrics = {"checked_value": str(value), "selected_rows": len(values),
                       "operation": op, "absolute_tolerance": str(tolerance)}
            observed = Decimal(str(observation["value"]))
            if (not observed.is_finite() or observation.get("operation") != op
                    or type(observation.get("row_count")) is not int
                    or observation["row_count"] != len(values)
                    or abs(value - observed) > tolerance):
                return result("mismatch", "原始观测与重新读取 CSV 后的核算不一致。", metrics)
            agrees = abs(value - expected) <= tolerance
            return result("supported" if agrees else "mismatch",
                          "在给定筛选规则和容差内与预设数值一致。" if agrees else "原始 CSV 重算值超出主张容差。", metrics)
    except (InvalidOperation, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        return result("insufficient_evidence", f"无法完成数表核验：{type(exc).__name__}", {})
