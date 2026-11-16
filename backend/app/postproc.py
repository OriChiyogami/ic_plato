"""结果后处理：眼图、FFT、统计测量、直方图（纯 Python，无 numpy 依赖）。"""
from __future__ import annotations

import cmath
import math
from typing import Any

MAX_POINTS = 200_000


def _pairs(scale: list[float], values: list[float]) -> list[tuple[float, float]]:
    n = min(len(scale), len(values))
    step = max(1, n // MAX_POINTS)
    return [(scale[i], values[i]) for i in range(0, n, step)]


def eye(scale: list[float], values: list[float], period: float,
        offset: float = 0.0, count: int = 120) -> dict[str, Any]:
    """把时域波形按周期折叠成眼图，返回若干条折线（x 为 0..period 内的相位）。"""
    if period <= 0:
        raise ValueError("period 必须大于 0")
    data = _pairs(scale, values)
    traces: list[list[list[float]]] = []
    cur: list[list[float]] = []
    prev_cycle: int | None = None
    for t, v in data:
        x = (t - offset) % period
        cyc = math.floor((t - offset) / period)
        if prev_cycle is not None and cyc != prev_cycle:
            if len(cur) > 1:
                traces.append(cur)
            cur = []
            if len(traces) >= count:
                break
        cur.append([x, round(v, 9)])   # 时间量级可能是 1e-11，不能四舍五入到 9 位
        prev_cycle = cyc
    if len(cur) > 1 and len(traces) < count:
        traces.append(cur)

    # 交叉点（用于抖动/眼宽粗估）
    lo = min((p[1] for p in data), default=0.0)
    hi = max((p[1] for p in data), default=1.0)
    mid = (lo + hi) / 2
    crossings = []
    for i in range(1, len(data)):
        a, b = data[i - 1][1], data[i][1]
        if (a - mid) * (b - mid) < 0:
            t0, t1 = data[i - 1][0], data[i][0]
            f = (mid - a) / (b - a) if b != a else 0
            crossings.append(((t0 + f * (t1 - t0)) - offset) % period)
    return {
        "period": period, "offset": offset,
        "levels": {"low": lo, "high": hi, "mid": mid},
        "traces": traces, "crossings": sorted(crossings)[:500],
    }


def _fft(a: list[complex]) -> list[complex]:
    n = len(a)
    if n <= 1:
        return a
    even = _fft(a[0::2])
    odd = _fft(a[1::2])
    out = [0j] * n
    for k in range(n // 2):
        t = cmath.exp(-2j * math.pi * k / n) * odd[k]
        out[k] = even[k] + t
        out[k + n // 2] = even[k] - t
    return out


def fft(scale: list[float], values: list[float], window: str = "hann") -> dict[str, Any]:
    data = _pairs(scale, values)
    if len(data) < 8:
        raise ValueError("数据点太少，无法做 FFT")
    n = len(data)
    t0, t1 = data[0][0], data[-1][0]
    dt = (t1 - t0) / max(1, n - 1)
    xs = [v for _t, v in data]
    mean = sum(xs) / n
    xs = [v - mean for v in xs]
    if window == "hann":
        xs = [v * (0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1))) for i, v in enumerate(xs)]
    size = 1
    while size < n:
        size <<= 1
    xs += [0.0] * (size - n)
    spec = _fft([complex(v, 0) for v in xs])
    half = size // 2
    freqs = [k / (size * dt) for k in range(half)]
    mags = [abs(spec[k]) * 2 / size for k in range(half)]
    ref = max(mags) if mags else 1.0
    db = [20 * math.log10(max(m, 1e-15) / max(ref, 1e-15)) for m in mags]

    # 以幅度最大的谱线为基波，粗算 THD（2~5 次谐波）
    if mags:
        k0 = max(range(1, half), key=lambda i: mags[i])
        f0 = freqs[k0]
        harm = []
        for h in range(2, 6):
            target = f0 * h
            k = min(range(len(freqs)), key=lambda i: abs(freqs[i] - target))
            harm.append(mags[k])
        fund = max(mags[k0], 1e-15)
        thd = math.sqrt(sum((x / fund) ** 2 for x in harm)) * 100
    else:
        f0, thd = 0.0, 0.0
    return {"freq": freqs, "mag": mags, "mag_db": db, "f0": f0, "thd": thd, "nfft": size}


def stats(scale: list[float], values: list[float]) -> dict[str, Any]:
    data = _pairs(scale, values)
    if not data:
        return {}
    xs = [v for _t, v in data]
    n = len(xs)
    vmin, vmax = min(xs), max(xs)
    mean = sum(xs) / n
    rms = math.sqrt(sum(v * v for v in xs) / n)
    lo, hi = vmin, vmax
    mid = (lo + hi) / 2

    def cross(idx_range, rising: bool) -> list[float]:
        out = []
        for i in idx_range:
            a, b = xs[i - 1], xs[i]
            if rising and a < mid <= b:
                t0, t1 = data[i - 1][0], data[i][0]
                f = (mid - a) / (b - a) if b != a else 0
                out.append(t0 + f * (t1 - t0))
            if not rising and a > mid >= b:
                t0, t1 = data[i - 1][0], data[i][0]
                f = (mid - a) / (b - a) if b != a else 0
                out.append(t0 + f * (t1 - t0))
        return out

    rise_x = cross(range(1, n), True)
    fall_x = cross(range(1, n), False)

    def edge_time(t_cross: float, rising: bool) -> float | None:
        k = min(range(n), key=lambda i: abs(data[i][0] - t_cross))
        lo_lv, hi_lv = lo + 0.1 * (hi - lo), lo + 0.9 * (hi - lo)
        if rising:
            i0 = next((i for i in range(k, n) if xs[i] >= lo_lv), None)
            i1 = next((i for i in range(k, n) if xs[i] >= hi_lv), None)
        else:
            i0 = next((i for i in range(k, n) if xs[i] <= hi_lv), None)
            i1 = next((i for i in range(k, n) if xs[i] <= lo_lv), None)
        if i0 is None or i1 is None or i0 == i1:
            return None
        return abs(data[i1][0] - data[i0][0])

    rise_t = edge_time(rise_x[0], True) if rise_x else None
    fall_t = edge_time(fall_x[0], False) if fall_x else None
    overshoot = (max(0.0, vmax - (hi if hi else 1.0)) / max(1e-12, hi - lo)) * 100 if hi > lo else 0.0
    return {
        "min": vmin, "max": vmax, "mean": mean, "rms": rms, "pp": vmax - vmin,
        "rise": rise_t, "fall": fall_t,
        "delay": (rise_x[0] - data[0][0]) if rise_x else None,
        "overshoot_pct": overshoot,
        "n_cross": len(rise_x) + len(fall_x),
    }


def histogram(values: list[float], bins: int = 40) -> dict[str, Any]:
    xs = [v for v in values if math.isfinite(v)]
    if not xs:
        return {"edges": [], "counts": []}
    lo, hi = min(xs), max(xs)
    if hi - lo < 1e-15:
        hi = lo + 1e-12
    w = (hi - lo) / bins
    counts = [0] * bins
    for v in xs:
        k = min(bins - 1, int((v - lo) / w))
        counts[k] += 1
    edges = [lo + w * i for i in range(bins + 1)]
    return {"edges": edges, "counts": counts}
