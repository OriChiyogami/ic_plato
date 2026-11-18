"""PAM-3/PAM-4 测量：参考符号、门限、逐眼高度/宽度、RLM。

这里只做测量，不生成/选择三模式拓扑。输入是已经采到的差分波形。
"""
from __future__ import annotations

import math
from typing import Any

from .postproc import _interp_at


def _levels(mode: str, levels: list[float] | None) -> list[float]:
    if levels:
        return sorted(float(x) for x in levels)
    m = mode.upper().replace("-", "")
    if m == "PAM3":
        return [-1.0, 0.0, 1.0]
    if m == "PAM4":
        return [-3.0, -1.0, 1.0, 3.0]
    raise ValueError("mode 必须是 PAM3 或 PAM4；也可显式给 levels")


def _nearest(v: float, levels: list[float]) -> int:
    return min(range(len(levels)), key=lambda i: abs(v - levels[i]))


def pam_metrics(scale: list[float], values: list[float], *,
                mode: str = "PAM4", baud: float | None = None,
                levels: list[float] | None = None,
                thresholds: list[float] | None = None,
                reference_symbols: list[int] | None = None,
                sample_phase_ui: float = 0.5,
                start: float | None = None, stop: float | None = None,
                valid_symbols: int | None = None,
                include_width: bool = True,
                phases: int = 32) -> dict[str, Any]:
    """PAM 眼图/RLM 指标。

    - `levels`/采集波形必须使用同一差分电压单位（V）。
    - 有 `reference_symbols` 时按参考标签分组；否则按最近电平判决。
    - 眼高 = min(高一级采样)-max(低一级采样)，不是整段峰峰值。
    - RLM 采用常见定义：最小眼高 / 平均理想眼间距（0..1，越大越好）；
      同时返回每个眼和电平，便于论文明确口径。
    """
    if baud is None or baud <= 0:
        raise ValueError("baud 必须大于 0（符号率）")
    ui = 1.0 / float(baud)
    if len(scale) != len(values) or len(scale) < 8:
        raise ValueError("scale/values 长度不一致或数据点太少")
    lv = _levels(mode, levels)
    m = len(lv)
    if m < 3:
        raise ValueError("PAM3/PAM4 至少需要 3 个电平")
    t = [float(x) for x in scale]
    v = [float(y) for y in values]
    lo = t[0] if start is None else max(t[0], float(start))
    hi = t[-1] if stop is None else min(t[-1], float(stop))
    if hi <= lo:
        raise ValueError("start/stop 后没有有效窗口")
    if valid_symbols is None:
        valid_symbols = int(math.floor((hi - lo) / ui))
    n = max(3, min(int(valid_symbols), 8192))
    base = lo + float(sample_phase_ui) * ui
    if base + (n - 1) * ui > hi + 1e-15:
        n = max(3, int(math.floor((hi - base) / ui)) + 1)
    if reference_symbols is not None:
        if len(reference_symbols) < n:
            raise ValueError(f"reference_symbols 至少需要 {n} 个符号")
        ref = [int(x) for x in reference_symbols[:n]]
        if any(x < 0 or x >= m for x in ref):
            raise ValueError(f"reference_symbols 必须在 0..{m-1}")
    else:
        ref = None
    # 固定相位采样
    def sample(phase: float) -> dict[str, Any]:
        ys = [_interp_at(t, v, base + (phase - sample_phase_ui + k) * ui) for k in range(n)]
        if ref is not None:
            sym = ref
        else:
            sym = [_nearest(y, lv) for y in ys]
        groups = {i: [y for y, s in zip(ys, sym) if s == i] for i in range(m)}
        measured = {i: (sum(g) / len(g) if g else None) for i, g in groups.items()}
        eyes = []
        for i in range(m - 1):
            high = groups[i + 1]
            low = groups[i]
            h = (min(high) - max(low)) if high and low else 0.0
            eyes.append({"low_index": i, "high_index": i + 1,
                         "low": lv[i], "high": lv[i + 1],
                         "eye_height": h, "height_mV": h * 1e3})
        # 宽度：扫过相位，眼高仍为正的连续相位比例
        widths = []
        if include_width:
            for i in range(m - 1):
                good = []
                for j in range(max(8, int(phases))):
                    ph = (j + 0.5) / max(8, phases)
                    yy = [_interp_at(t, v, base + (ph - sample_phase_ui + k) * ui)
                          for k in range(n)]
                    if ref is not None:
                        ss = ref
                    else:
                        ss = [_nearest(y, lv) for y in yy]
                    hh = [y for y, s in zip(yy, ss) if s == i + 1]
                    ll = [y for y, s in zip(yy, ss) if s == i]
                    good.append(bool(hh and ll and min(hh) - max(ll) > 0))
                widths.append(sum(good) / len(good) if good else 0.0)
        vpp = max(ys) - min(ys)
        ideal = (max(lv) - min(lv)) / max(1, m - 1)
        min_eye = min((e["eye_height"] for e in eyes), default=0.0)
        return {"symbols": sym, "samples": ys, "groups": groups,
                "levels_measured": measured, "eyes": eyes,
                "width_ui": widths, "swing": vpp,
                "rlm": (min_eye / ideal) if ideal else 0.0}

    fixed = sample(sample_phase_ui)
    best = fixed
    if include_width:
        for j in range(max(8, int(phases))):
            ph = (j + 0.5) / max(8, phases)
            c = sample(ph)
            if c["rlm"] > best["rlm"]:
                best = c
    matched = None
    if ref is not None:
        matched = sum(a == b for a, b in zip([_nearest(y, lv) for y in fixed["samples"]], ref))
    return {
        "mode": mode.upper().replace("-", ""), "baud": baud, "ui": ui,
        "levels": lv, "valid_symbols": n,
        "sample_phase_ui": sample_phase_ui,
        "levels_measured": fixed["levels_measured"],
        "eyes": fixed["eyes"], "eye_width_ui": fixed["width_ui"],
        "swing": fixed["swing"], "vpp": fixed["swing"],
        "rlm": fixed["rlm"], "matched_symbols": matched,
        "best": {"sample_phase_ui": best.get("sample_phase_ui", sample_phase_ui),
                 "eyes": best["eyes"], "rlm": best["rlm"]},
        "definition": {
            "eye_height": "min(samples at high level)-max(samples at low level)",
            "rlm": "min adjacent eye height / ((max(level)-min(level))/(nlevels-1))",
            "eye_width_ui": "fraction of scanned phases with positive eye opening",
        },
        "thresholds": thresholds,
    }
