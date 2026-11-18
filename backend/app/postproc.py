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


# ---------------------------------------------------------------------------
# SerDes 眼图指标（采样眼高 / 参考码型 / 最佳相位）
# ---------------------------------------------------------------------------
def _interp_at(t: list[float], v: list[float], x: float) -> float:
    """线性插值；数据量只有几万点，二分即可。"""
    import bisect
    if x <= t[0]:
        return v[0]
    if x >= t[-1]:
        return v[-1]
    i = bisect.bisect_right(t, x) - 1
    i = max(0, min(len(t) - 2, i))
    a, b = t[i], t[i + 1]
    f = (x - a) / (b - a) if b != a else 0.0
    return v[i] + (v[i + 1] - v[i]) * f


def _prbs7(n: int = 127, seed: int = 0x7F) -> str:
    """标准 PRBS7：x^7 + x^6 + 1，返回 1/0 字符串。"""
    s = seed & 0x7F
    out = []
    for _ in range(n):
        out.append("1" if (s >> 6) & 1 else "0")
        fb = ((s >> 6) ^ (s >> 5)) & 1
        s = ((s << 1) | fb) & 0x7F
    return "".join(out)


def _reference_bits(text: str | None, valid: int) -> tuple[str, str]:
    if not text or str(text).strip().upper() in ("PRBS7", "PRBS-7"):
        bits = _prbs7(max(127, valid))
        return bits[:valid], "PRBS7"
    raw = "".join(ch for ch in str(text) if ch in "01")
    if len(raw) < 8:
        raise ValueError("reference_pattern 需要至少 8 个 0/1 位，或写 PRBS7")
    return (raw * (valid // len(raw) + 1))[:valid], "custom"


def eye_metrics(scale: list[float], values: list[float], *,
                ui: float | None = None, bit_rate: float | None = None,
                fixed_phase_ui: float = 0.0, best_phase: bool = True,
                offset: float = 0.0, start: float | None = None,
                stop: float | None = None, exclude_start: float | None = None,
                reference_pattern: str | None = "PRBS7",
                phases: int = 64, reference_align: bool = True) -> dict[str, Any]:
    """按 UI 采样并给出固定相位/最佳相位眼图指标。

    眼高定义：同一相位下 ``min(高电平采样) - max(低电平采样)``，
    这正是 SerDes 接收机最关心的采样眼张开量；峰峰摆幅单独报告。
    """
    if ui is None:
        if not bit_rate or bit_rate <= 0:
            raise ValueError("必须提供 ui（单位间隔，秒）或 bit_rate")
        ui = 1.0 / float(bit_rate)
    if ui <= 0:
        raise ValueError("ui 必须大于 0")
    if len(scale) != len(values) or len(scale) < 8:
        raise ValueError("scale/values 长度不一致或数据点太少")
    t = [float(x) for x in scale]
    v = [float(y) for y in values]
    lo_t = t[0] if start is None else max(t[0], float(start))
    hi_t = t[-1] if stop is None else min(t[-1], float(stop))
    if exclude_start:
        lo_t = max(lo_t, t[0] + float(exclude_start))
    if hi_t <= lo_t:
        raise ValueError("start/stop/exclude_start 后没有有效时间窗口")
    # 计算可采样的完整 UI 数；宁可少一个，也不采样窗口外的点。
    n_bits = int(math.floor((hi_t - lo_t - max(0.0, fixed_phase_ui) * ui) / ui)) + 1
    if n_bits < 8:
        raise ValueError(f"有效窗口内只有 {n_bits} 个 UI，至少需要 8 个")
    n_bits = min(n_bits, 4096)
    # 峰峰摆幅看完整窗口，不受采样相位影响；眼高则看采样后的高/低分类。
    window_vals = [y for x, y in zip(t, v) if lo_t <= x <= hi_t]
    full_swing = max(window_vals) - min(window_vals) if window_vals else 0.0
    t0 = lo_t + float(offset)
    ref, ref_kind = _reference_bits(reference_pattern, n_bits)

    def one_phase(phase_ui: float) -> dict[str, Any]:
        # phase_ui 是 UI 内的相位（0=起点，0.5=眼中心）
        samples = [_interp_at(t, v, t0 + (k + phase_ui) * ui) for k in range(n_bits)]
        lo = min(samples)
        hi = max(samples)
        mid = (lo + hi) / 2.0
        bits = ["1" if x >= mid else "0" for x in samples]
        highs = [x for x, b in zip(samples, bits) if b == "1"]
        lows = [x for x, b in zip(samples, bits) if b == "0"]
        if highs and lows:
            eye_h = min(highs) - max(lows)
            high_mean = sum(highs) / len(highs)
            low_mean = sum(lows) / len(lows)
        else:
            eye_h = 0.0
            high_mean = hi
            low_mean = lo
        # 参考码型：允许循环移位和整体极性反转，取最大匹配位数。
        matched, shift, invert = 0, 0, False
        if reference_align:
            sbits = bits
            for inv in (False, True):
                cand = ["1" if (b == "0") == inv else "0" for b in sbits] if inv else sbits
                for sh in range(n_bits):
                    m = sum(cand[i] == ref[(i + sh) % n_bits] for i in range(n_bits))
                    if m > matched:
                        matched, shift, invert = m, sh, inv
        else:
            matched = sum(b == r for b, r in zip(bits, ref))
        return {
            "phase_ui": phase_ui,
            "eye_height": eye_h,
            "high_mean": high_mean,
            "low_mean": low_mean,
            "high_min": min(highs) if highs else None,
            "low_max": max(lows) if lows else None,
            "swing": hi - lo,
            "levels": {"low": lo, "high": hi, "mid": mid},
            "matched_bits": matched,
            "valid_bits": n_bits,
            "pattern_shift": shift,
            "inverted": invert,
            "samples": samples,
            "bits": bits,
        }

    fixed = one_phase(float(fixed_phase_ui))
    best = None
    best_phase_value = None
    if best_phase:
        for i in range(max(8, int(phases))):
            ph = (i + 0.5) / max(8, phases)
            cand = one_phase(ph)
            if best is None or cand["eye_height"] > best["eye_height"]:
                best = cand
                best_phase_value = ph
    else:
        best = fixed
        best_phase_value = fixed_phase_ui
    # 不应把几百个采样点全部回传；只给摘要。需要波形窗口时走 window 接口。
    def summary(d):
        return {k: d[k] for k in (
            "phase_ui", "eye_height", "high_mean", "low_mean", "high_min",
            "low_max", "swing", "levels", "matched_bits", "valid_bits",
            "pattern_shift", "inverted")}
    return {
        "ui": ui, "bit_rate": 1.0 / ui, "start": lo_t, "stop": hi_t,
        "exclude_start": exclude_start or 0.0, "offset": offset,
        "n_bits": n_bits, "reference": ref_kind,
        "reference_bits": ref if n_bits <= 64 else ref[:64] + "…",
        "fixed": summary(fixed), "best": summary(best),
        "best_phase_ui": best_phase_value,
        "eye_height": best["eye_height"],
        "swing": full_swing,
        "matched_bits": best["matched_bits"],
        "valid_bits": best["valid_bits"],
        "units": {"time": "s", "voltage": "V"},
        "definition": "eye_height = min(high samples) - max(low samples); swing = max-min",
    }
