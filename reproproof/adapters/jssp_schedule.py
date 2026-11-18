"""Audit a recorded, classical job-shop schedule using the original instance."""
import json
from collections import defaultdict
from pathlib import Path


def produce(inputs: dict[str, Path], parameters: dict) -> dict:
    # A recorded witness is an input. This path does not run the original solver.
    return json.loads(inputs["schedule"].read_text(encoding="utf-8"))


def verify(inputs: dict[str, Path], parameters: dict, claim: dict, observation: dict) -> dict:
    if parameters.get("semantics") != "standard_nonpreemptive_jssp":
        return {"status": "insufficient_evidence", "reason": "此检查器未定义所请求的排程语义。", "metrics": {}}
    if claim.get("metric") != "feasible_makespan" or type(claim.get("expected")) is not int:
        return {"status": "insufficient_evidence", "reason": "需要可行性与工期的明确目标。", "metrics": {}}
    jobs = json.loads(inputs["instance"].read_text(encoding="utf-8"))["jobs"]
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("Invalid instance: no jobs.")
    expected = {}
    for job, route in enumerate(jobs):
        if not isinstance(route, list) or not route:
            raise ValueError("Invalid empty job route.")
        for operation, pair in enumerate(route):
            if (not isinstance(pair, list) or len(pair) != 2 or
                    not all(type(v) is int for v in pair) or pair[0] < 0 or pair[1] <= 0):
                raise ValueError("Invalid machine/duration pair.")
            expected[job, operation] = tuple(pair)

    rows = observation.get("rows")
    if not isinstance(rows, list):
        return {"status": "insufficient_evidence", "reason": "缺少逐工序时间表。", "metrics": {}}
    metrics = {"operations": len(rows), "expected_operations": len(expected)}

    def mismatch(reason):
        return {"status": "mismatch", "reason": reason, "metrics": metrics}

    intervals = {}
    by_machine = defaultdict(list)
    for row in rows:
        if not isinstance(row, list) or len(row) != 5 or not all(type(x) is int for x in row):
            return mismatch("工序记录应由五个整数构成。")
        job, op, machine, start, end = row
        key = (job, op)
        if key in intervals:
            return mismatch(f"工序重复 J{job}/op{op}。")
        if expected.get(key) != (machine, end - start) or start < 0:
            return mismatch(f"工序 J{job}/op{op} 的身份、加工时长、时间或机器与实例冲突。")
        intervals[key] = start, end
        by_machine[machine].append((start, end, job, op))
    if intervals.keys() != expected.keys():
        return mismatch("工序集合与原始实例不一致。")
    # This is merely the largest endpoint until all feasibility checks pass.
    metrics["max_end"] = max(end for _, end in intervals.values())
    for job, route in enumerate(jobs):
        for op in range(1, len(route)):
            if intervals[job, op - 1][1] > intervals[job, op][0]:
                return mismatch(f"作业 J{job} 的前后工序发生冲突。")
    for machine, schedule in by_machine.items():
        ordered = sorted(schedule)
        for first, second in zip(ordered, ordered[1:]):
            if first[1] > second[0]:
                metrics["conflict_machine"] = machine
                metrics["overlap_interval"] = [second[0], min(first[1], second[1])]
                return mismatch(f"M{machine} 上 J{first[2]}/op{first[3]} 与 J{second[2]}/op{second[3]} 重叠。")
    metrics["makespan"] = metrics["max_end"]
    reported = observation.get("solver_makespan")
    if type(reported) is not int:
        return {"status": "insufficient_evidence", "reason": "缺少求解器报告的整数工期。", "metrics": metrics}
    if metrics["makespan"] != reported or metrics["makespan"] != claim["expected"]:
        return mismatch("重算工期、存档声明和目标数值未全部吻合。")
    return {"status": "supported", "reason": "记录的标准 JSSP 排程满足约束，重算工期与声明吻合。", "metrics": metrics}
