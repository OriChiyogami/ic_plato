"""DAC 静态/阻抗/闭环测量（纯分析，不依赖具体 DAC 拓扑）。"""
from __future__ import annotations

import math
from typing import Any


def dac_static_metrics(codes: list[int], values: list[float], *,
                       bits: int | None = None,
                       ideal_step: float | None = None,
                       method: str = "endpoint") -> dict[str, Any]:
    """逐码 DNL/INL、单调性、失码。

    method=endpoint 用首尾码连线作为理想直线；method=fit 用最小二乘直线。
    DNL 只对相邻且都存在输出的码计算；失码单独列出。
    """
    if len(codes) != len(values) or len(codes) < 2:
        raise ValueError("codes/values 长度不一致或太少")
    pairs = sorted((int(c), float(v)) for c, v in zip(codes, values))
    cs = [p[0] for p in pairs]
    vs = [p[1] for p in pairs]
    if len(set(cs)) != len(cs):
        raise ValueError("codes 不能重复")
    step = ideal_step
    if step is None:
        if bits:
            step = (max(vs) - min(vs)) / ((1 << int(bits)) - 1)
        else:
            step = (vs[-1] - vs[0]) / max(1, cs[-1] - cs[0])
    if step <= 0:
        raise ValueError("ideal_step 必须大于 0")
    method = method.lower()
    if method not in ("endpoint", "fit"):
        raise ValueError("method 必须是 endpoint 或 fit")
    if method == "endpoint":
        m = (vs[-1] - vs[0]) / max(1, cs[-1] - cs[0])
        b = vs[0] - m * cs[0]
    else:
        n = len(cs)
        sx, sy = sum(cs), sum(vs)
        sxx = sum(c * c for c in cs)
        sxy = sum(c * v for c, v in zip(cs, vs))
        den = n * sxx - sx * sx
        if den == 0:
            raise ValueError("无法拟合，码值没有跨度")
        m = (n * sxy - sx * sy) / den
        b = (sy - m * sx) / n
    ideal = [b + m * c for c in cs]
    dnl = []
    for i in range(1, len(cs)):
        if cs[i] - cs[i - 1] == 1:
            dnl.append((vs[i] - vs[i - 1]) / step - 1.0)
    inl = [(v - iv) / step for v, iv in zip(vs, ideal)]
    missing = []
    if bits:
        present = set(cs)
        missing = [c for c in range(1 << int(bits)) if c not in present]
    diffs = [vs[i] - vs[i - 1] for i in range(1, len(vs))]
    monotonic = all(d >= -1e-15 for d in diffs)
    return {
        "kind": "dac_static", "bits": bits, "method": method,
        "codes": cs, "values": vs, "ideal_step": step,
        "dnl": dnl, "dnl_max_lsb": max((abs(x) for x in dnl), default=0.0),
        "inl": inl, "inl_max_lsb": max((abs(x) for x in inl), default=0.0),
        "monotonic": monotonic,
        "missing_codes": missing, "missing_count": len(missing),
        "fit": {"slope": m, "intercept": b},
        "definition": "DNL=(V[n]-V[n-1])/LSB-1; INL=(V-Videal)/LSB",
    }


def impedance_metrics(voltages: list[float], currents: list[float],
                      *, label: str = "") -> dict[str, Any]:
    """静态 V/I 或小信号增量阻抗。电流单位 A；输入必须同长。"""
    if len(voltages) != len(currents) or len(voltages) < 2:
        raise ValueError("voltages/currents 长度不一致或太少")
    r = []
    for v, i in zip(voltages, currents):
        r.append(abs(v / i) if abs(i) > 1e-18 else None)
    inc = []
    for k in range(1, len(voltages)):
        dv = voltages[k] - voltages[k - 1]
        di = currents[k] - currents[k - 1]
        inc.append(abs(dv / di) if abs(di) > 1e-18 else None)
    vals = [x for x in r if x is not None]
    return {"kind": "impedance", "label": label,
            "resistance": r, "incremental_resistance": inc,
            "mean_resistance": sum(vals) / len(vals) if vals else None,
            "max_resistance": max(vals) if vals else None,
            "min_resistance": min(vals) if vals else None,
            "definition": "static R=|V/I|; incremental R=|dV/dI|"}


def closed_loop_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """校验并汇总二分/逐码闭环记录，不生成码字。

    records: [{code:int, decision:0|1, converged:bool, error:float, iteration:int}]
    """
    if not records:
        raise ValueError("records 不能为空")
    converged = [r for r in records if bool(r.get("converged"))]
    errors = [float(r.get("error", 0.0)) for r in converged]
    return {"kind": "dac_closed_loop", "trials": len(records),
            "converged": len(converged),
            "not_converged": len(records) - len(converged),
            "max_iterations": max((int(r.get("iteration", 0)) for r in records), default=0),
            "final_error_max": max((abs(x) for x in errors), default=0.0),
            "records": records,
            "note": "final code 必须来自实际比较器判决/闭环记录，不能由脚本直接写死"}
