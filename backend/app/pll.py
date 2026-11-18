"""PLL 瞬态/调谐/杂散测量（不提供 PSS/Pnoise 求解器）。"""
from __future__ import annotations

import math
from typing import Any

from . import postproc


def tuning_metrics(vctrl: list[float], freq: list[float]) -> dict[str, Any]:
    if len(vctrl) != len(freq) or len(vctrl) < 2:
        raise ValueError("vctrl/freq 长度不一致或太少")
    n = len(vctrl)
    sx, sy = sum(vctrl), sum(freq)
    sxx = sum(v * v for v in vctrl)
    sxy = sum(v * f for v, f in zip(vctrl, freq))
    den = n * sxx - sx * sx
    if den == 0:
        raise ValueError("vctrl 没有跨度")
    slope = (n * sxy - sx * sy) / den
    intercept = (sy - slope * sx) / n
    return {"kind": "pll_tuning", "kvco_hz_per_v": slope,
            "range_hz": max(freq) - min(freq),
            "freq_min": min(freq), "freq_max": max(freq),
            "fit": {"slope": slope, "intercept": intercept}}


def _lock_index(t: list[float], freq: list[float], ref: float,
                lock_ppm: float, hold_s: float) -> int | None:
    tol = abs(ref) * lock_ppm * 1e-6
    for i in range(len(freq)):
        if abs(freq[i] - ref) > tol:
            continue
        j = i
        while j + 1 < len(freq) and abs(freq[j + 1] - ref) <= tol:
            j += 1
        if t[j] - t[i] >= hold_s:
            return i
        i = j
    return None


def transient_metrics(t: list[float], freq: list[float], *,
                      reference_freq: float,
                      lock_ppm: float = 100.0, hold_s: float = 1e-6,
                      vctrl: list[float] | None = None,
                      vco: list[float] | None = None,
                      phase_error: list[float] | None = None,
                      vdd: list[float] | None = None,
                      idd: list[float] | None = None,
                      spur_span_hz: float = 100e6) -> dict[str, Any]:
    """瞬态锁定与锁定后指标；未锁定绝不返回伪“锁定后”杂散。"""
    if len(t) != len(freq) or len(t) < 8:
        raise ValueError("t/freq 长度不一致或太少")
    if reference_freq <= 0:
        raise ValueError("reference_freq 必须大于 0")
    if lock_ppm <= 0:
        raise ValueError("lock_ppm 必须大于 0")
    if hold_s <= 0:
        raise ValueError("hold_s 必须大于 0")
    idx = _lock_index(t, freq, reference_freq, lock_ppm, hold_s)
    out: dict[str, Any] = {
        "kind": "pll_transient", "reference_freq": reference_freq,
        "lock_ppm": lock_ppm, "hold_s": hold_s,
        "locked": idx is not None,
        "lock_time": t[idx] if idx is not None else None,
        "definition": "frequency remains within lock_ppm for hold_s; "
                      "if phase_error supplied it must also stay bounded",
    }
    if idx is None:
        out["post_lock_metrics_available"] = False
        out["note"] = "未锁定，不报告锁定后杂散/相噪/谐波"
        return out
    sl = slice(idx, len(t))
    f_after = freq[idx:]
    out.update({
        "post_lock_metrics_available": True,
        "freq_mean": sum(f_after) / len(f_after),
        "freq_error_hz": (sum(f_after) / len(f_after)) - reference_freq,
        "freq_error_ppm": ((sum(f_after) / len(f_after)) - reference_freq)
                          / reference_freq * 1e6,
    })
    if vctrl:
        vv = vctrl[idx:]
        out["vctrl"] = {"mean": sum(vv) / len(vv), "min": min(vv), "max": max(vv)}
    if phase_error:
        pe = [abs(float(x)) for x in phase_error[idx:]]
        out["phase_error_deg"] = {"max": max(pe), "mean": sum(pe) / len(pe)}
    if vdd and idd and len(vdd) == len(idd) == len(t):
        p = [a * b for a, b in zip(vdd[idx:], idd[idx:])]
        out["power_w"] = sum(p) / len(p)
    if vco and len(vco) == len(t):
        vv = vco[idx:]
        out["vco"] = {"swing": max(vv) - min(vv),
                      "common_mode": (max(vv) + min(vv)) / 2}
        try:
            sp = _spur_from_fft(t[sl], vv, spur_span_hz)
            out.update(sp)
        except Exception as e:  # noqa: BLE001
            out["spur_error"] = f"{type(e).__name__}: {e}"
    return out


def _spur_from_fft(t: list[float], v: list[float], span: float) -> dict[str, Any]:
    if len(t) < 64:
        raise ValueError("VCO 波形太短")
    d = postproc.fft(t, v, "hann")
    freqs, mags = d["freq"], d["mag_db"]
    if not freqs:
        raise ValueError("FFT 没有频点")
    k0 = max(range(1, len(mags)), key=lambda i: mags[i])
    f0 = freqs[k0]
    # 左右 ±span 内的最大非载波谱线
    side = [(m, i) for i, m in enumerate(mags)
            if i != k0 and abs(freqs[i] - f0) <= span and freqs[i] > 0]
    if not side:
        return {"carrier_hz": f0, "spur_dbc": None, "spur_offset_hz": None}
    m, i = max(side)
    return {"carrier_hz": f0, "spur_dbc": m - mags[k0],
            "spur_offset_hz": freqs[i] - f0,
            "spur_span_hz": span,
            "fft_resolution_hz": (freqs[1] - freqs[0]) if len(freqs) > 1 else None}


def harmonic_metrics(t: list[float], vco: list[float], *, fundamental: float | None = None) -> dict[str, Any]:
    d = postproc.fft(t, vco, "hann")
    freqs, mags = d["freq"], d["mag_db"]
    if not freqs:
        raise ValueError("FFT 没有频点")
    k0 = max(range(1, len(mags)), key=lambda i: mags[i])
    f0 = fundamental or freqs[k0]
    def peak_near(f: float):
        i = min(range(len(freqs)), key=lambda j: abs(freqs[j] - f))
        return freqs[i], mags[i]
    f1, m1 = peak_near(f0)
    f3, m3 = peak_near(3 * f0)
    return {"fundamental_hz": f1, "third_hz": f3,
            "third_dbc": m3 - m1,
            "carrier_hz": f0}
