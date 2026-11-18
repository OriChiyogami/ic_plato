"""外部 PSS/Pnoise 曲线注册、积分抖动与 FoM；不冒充求解器。"""
from __future__ import annotations

import math
from typing import Any


def pnoise_metrics(offset_hz: list[float], dbc_hz: list[float], *,
                   carrier_hz: float, fmin: float, fmax: float,
                   single_sideband: bool = True,
                   power_mw: float | None = None,
                   method: str = "trapezoid") -> dict[str, Any]:
    """对 L(f) 积分：phase_rms=sqrt(2∫L df)（单边口径），jitter=phase_rms/(2π f0)。"""
    if len(offset_hz) != len(dbc_hz) or len(offset_hz) < 2:
        raise ValueError("offset_hz/dbc_hz 长度不一致或太少")
    if carrier_hz <= 0:
        raise ValueError("carrier_hz 必须大于 0")
    if fmin < 0 or fmax <= fmin:
        raise ValueError("需要 0 <= fmin < fmax")
    pts = sorted((float(f), float(l)) for f, l in zip(offset_hz, dbc_hz)
                 if fmin <= f <= fmax)
    if len(pts) < 2:
        raise ValueError(f"积分区间内少于 2 个相噪点（{fmin}..{fmax} Hz）")
    if method != "trapezoid":
        raise ValueError("当前只支持 trapezoid 积分")
    integ = 0.0
    for (f0, l0), (f1, l1) in zip(pts, pts[1:]):
        p0 = 10 ** (l0 / 10.0)
        p1 = 10 ** (l1 / 10.0)
        integ += (p0 + p1) * 0.5 * (f1 - f0)
    phase_rms = math.sqrt(max(0.0, 2.0 * integ) if single_sideband else max(0.0, integ))
    jitter_s = phase_rms / (2 * math.pi * carrier_hz)
    fom = None
    if power_mw and power_mw > 0:
        f_center = math.sqrt(pts[0][0] * pts[-1][0]) if pts[0][0] > 0 else pts[-1][0]
        # 以积分区间几何中心作为 FoM 的 offset 报告
        fom = (pts[-1][1] if pts else 0) - 20 * math.log10(max(f_center, 1e-12) / carrier_hz) \
              + 10 * math.log10(power_mw)
    return {"kind": "pnoise", "carrier_hz": carrier_hz,
            "fmin": fmin, "fmax": fmax, "points": len(pts),
            "integrated_phase_rms_rad": phase_rms,
            "integrated_jitter_fs": jitter_s * 1e15,
            "single_sideband": single_sideband,
            "fom_db": fom,
            "note": "输入必须来自 PSS/Pnoise 或明确标注的导出曲线；"
                    "普通 .noise/无噪声 FFT 不能标成 Pnoise"}
