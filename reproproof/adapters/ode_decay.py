"""Generate an Euler trajectory and independently check it against closed forms."""
import math
from pathlib import Path


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _protocol(parameters):
    if parameters.get("method") != "forward_euler":
        raise ValueError("This adapter requires the forward_euler method.")
    y0 = parameters["y0"]
    k = parameters["k"]
    end = parameters["end_time"]
    steps = parameters["steps"]
    if not all(_finite(v) for v in (y0, k, end)) or min(k, end) <= 0:
        raise ValueError("Require finite y0, k > 0 and end_time > 0.")
    if type(steps) is not int or not 1 <= steps <= 20000:
        raise ValueError("steps must be an integer in [1, 20000].")
    return y0, k, end, steps


def produce(inputs: dict[str, Path], parameters: dict) -> dict:
    y, k, end, steps = _protocol(parameters)
    dt = end / steps
    trajectory = [y]
    for _ in range(steps):
        y += dt * (-k * y)
        if not math.isfinite(y):
            raise ValueError("Integration produced a nonfinite value.")
        trajectory.append(y)
    return {"method": "forward_euler", "dt": dt, "values": trajectory}


def verify(inputs: dict[str, Path], parameters: dict, claim: dict, observation: dict) -> dict:
    y0, k, end, steps = _protocol(parameters)
    tolerance = claim.get("absolute_tolerance")
    if claim.get("metric") != "endpoint_absolute_error" or not _finite(tolerance) or tolerance < 0:
        return {"status": "insufficient_evidence", "reason": "未知指标或缺少有效的绝对误差容限。", "metrics": {}}
    values = observation.get("values")
    if not isinstance(values, list) or len(values) != steps + 1 or not all(_finite(y) for y in values):
        return {"status": "insufficient_evidence", "reason": "缺少完整的有限数值轨迹。", "metrics": {}}

    dt = end / steps
    metrics = {"steps": steps, "absolute_tolerance": tolerance, "endpoint": values[-1]}
    if observation.get("method") != "forward_euler" or observation.get("dt") != dt:
        return {"status": "mismatch", "reason": "观测与冻结的方法或步长不一致。", "metrics": metrics}
    # For this linear IVP the discrete Euler solution is a geometric sequence.
    # This independent expression detects substituted endpoints or a different solver.
    for i, y in enumerate(values):
        reference = y0 * (1.0 - k * dt) ** i
        if not math.isclose(y, reference, rel_tol=1e-10, abs_tol=1e-12):
            return {"status": "mismatch", "reason": f"轨迹第 {i} 步与指定离散方法不符。", "metrics": metrics}

    exact = y0 * math.exp(-k * end)
    error = abs(values[-1] - exact)
    metrics.update({"analytic_endpoint": exact, "absolute_error": error})
    if error > tolerance:
        return {"status": "mismatch", "reason": "实际运行的终点误差超过预设容限。", "metrics": metrics}
    return {"status": "supported", "reason": "轨迹符合前向欧拉递推，终点的绝对误差在容限内。", "metrics": metrics}
