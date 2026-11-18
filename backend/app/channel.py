"""信道后处理：Touchstone S 参数匹配 + 单向 Sdd21 卷积。

当前只做“匹配后处理”：把 TX 端差分波形通过 Sdd21 传到 RX 端，
不做反射回灌/双向 SPICE。结果会标明 `matched_postproc`，避免与真正的
双向信道仿真混淆。
"""
from __future__ import annotations

import cmath
import hashlib
import math
from pathlib import Path
from typing import Any

from .postproc import _fft


def parse_touchstone(path: str | Path) -> dict[str, Any]:
    """解析 1.0 Touchstone（S/MA/DB/RI，任意端口数）。

    返回 {'freq': [...], 's': [[complex,...],...], 'nports', 'hash', 'delay'}。
    s[i][j] 对应 S(i+1,j+1)。
    """
    p = Path(path)
    if not p.exists():
        raise ValueError(f"Touchstone 文件不存在: {p}")
    raw = p.read_bytes()
    text = raw.decode("utf-8", errors="ignore")
    unit = "hz"
    fmt = "ma"
    nports = None
    nums: list[float] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("!"):
            continue
        if line.startswith("#"):
            toks = line[1:].lower().split()
            if toks:
                unit = toks[0]
            for i, t in enumerate(toks):
                if t in ("ma", "db", "ri"):
                    fmt = t
            continue
        for tok in line.replace(",", " ").split():
            try:
                nums.append(float(tok))
            except ValueError:
                pass
    if not nums:
        raise ValueError("Touchstone 没有数据")
    # 自动判断端口数：第一个频率后的数字个数 / 2 是 S 元素数
    # 标准记录: f + 2*N*N 个数；扫描可能的 N。
    candidates = []
    for n in range(1, 33):
        need = 1 + 2 * n * n
        if len(nums) >= need and len(nums) % need == 0:
            candidates.append(n)
    if not candidates:
        raise ValueError("无法识别 Touchstone 端口数")
    nports = max(candidates)
    per = 1 + 2 * nports * nports
    freqs = []
    mats = []
    scale = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}.get(unit, 1.0)
    for base in range(0, len(nums) - per + 1, per):
        row = nums[base:base + per]
        f = row[0] * scale
        vals = row[1:]
        mat = [[0j] * nports for _ in range(nports)]
        k = 0
        for i in range(nports):
            for j in range(nports):
                a, b = vals[k], vals[k + 1]
                k += 2
                if fmt == "ri":
                    z = complex(a, b)
                elif fmt == "db":
                    mag = 10 ** (a / 20.0)
                    z = cmath.rect(mag, math.radians(b))
                else:
                    z = cmath.rect(a, math.radians(b))
                mat[i][j] = z
        freqs.append(f)
        mats.append(mat)
    if not freqs:
        raise ValueError("Touchstone 没有完整频率记录")
    # 稳定排序（有些文件频率不单调）
    order = sorted(range(len(freqs)), key=lambda i: freqs[i])
    freqs = [freqs[i] for i in order]
    mats = [mats[i] for i in order]
    return {"freq": freqs, "s": mats, "nports": nports,
            "hash": hashlib.sha256(raw).hexdigest(),
            "path": str(p), "format": fmt, "unit": unit}


def sdd21(s4: dict[str, Any], in_pair: tuple[int, int] = (1, 3),
          out_pair: tuple[int, int] = (2, 4)) -> list[complex]:
    """4 端口差分 Sdd21；端口号从 1 开始。"""
    if s4["nports"] != 4:
        raise ValueError("当前只支持 4 端口 Touchstone 的匹配 Sdd21")
    p, n = in_pair
    q, m = out_pair
    out = []
    for mat in s4["s"]:
        # 差分 +: p/q，差分 -: n/m；单向匹配 Sdd21
        out.append(0.5 * (mat[q - 1][p - 1] - mat[q - 1][n - 1]
                          - mat[m - 1][p - 1] + mat[m - 1][n - 1]))
    return out


def group_delay(freq: list[float], h: list[complex]) -> float:
    """低频段相位斜率估计时延（秒）；没有有效点返回 0。"""
    pts = [(f, h[i]) for i, f in enumerate(freq) if f > 1e7 and abs(h[i]) > 1e-6]
    if len(pts) < 3:
        return 0.0
    # 在 1~10 GHz 附近做线性拟合，避开高频纹波
    seg = [x for x in pts if 1e9 <= x[0] <= 10e9] or pts[:min(20, len(pts))]
    if len(seg) < 2:
        return 0.0
    phi = []
    for _f, z in seg:
        phi.append(cmath.phase(z))
    # unwrap
    for i in range(1, len(phi)):
        while phi[i] - phi[i - 1] > math.pi:
            phi[i] -= 2 * math.pi
        while phi[i] - phi[i - 1] < -math.pi:
            phi[i] += 2 * math.pi
    f0, f1 = seg[0][0], seg[-1][0]
    if f1 <= f0:
        return 0.0
    dphi = (phi[-1] - phi[0]) / (f1 - f0)
    return max(0.0, -dphi / (2 * math.pi))


def _interp_complex(freq: list[float], h: list[complex], x: float) -> complex:
    import bisect
    if not freq:
        return 1 + 0j
    if x <= freq[0]:
        return h[0]
    if x >= freq[-1]:
        return h[-1]
    i = bisect.bisect_right(freq, x) - 1
    i = max(0, min(len(freq) - 2, i))
    a, b = freq[i], freq[i + 1]
    t = (x - a) / (b - a) if b != a else 0.0
    return h[i] * (1 - t) + h[i + 1] * t


def apply_channel(scale: list[float], values: list[float], s4: dict[str, Any], *,
                  in_pair: tuple[int, int] = (1, 3),
                  out_pair: tuple[int, int] = (2, 4),
                  remove_delay: bool = False) -> dict[str, Any]:
    """频域单向匹配：对差分波形做 Sdd21 滤波。

    输入/输出时间轴一致；保持线性、非因果的理想匹配后处理。
    """
    n = min(len(scale), len(values))
    if n < 16:
        raise ValueError("波形太短，无法做信道卷积")
    t = [float(x) for x in scale[:n]]
    v = [float(y) for y in values[:n]]
    dt = (t[-1] - t[0]) / max(1, n - 1)
    if dt <= 0:
        raise ValueError("时间轴必须单调递增")
    size = 1
    while size < n:
        size <<= 1
    xs = v + [0.0] * (size - n)
    spec = _fft([complex(x, 0) for x in xs])
    h = sdd21(s4, in_pair, out_pair)
    delay = group_delay(s4["freq"], h)
    out_spec = []
    for k in range(size):
        f = k / (size * dt)
        if k <= size // 2:
            hk = _interp_complex(s4["freq"], h, f)
            if remove_delay:
                hk *= cmath.exp(1j * 2 * math.pi * f * delay)
        else:
            # 实信号负频率：共轭对称
            fk = (size - k) / (size * dt)
            hk = _interp_complex(s4["freq"], h, fk).conjugate()
            if remove_delay:
                hk *= cmath.exp(-1j * 2 * math.pi * fk * delay)
        out_spec.append(spec[k] * hk)
    # ifft
    inv = _fft([z.conjugate() for z in out_spec])
    out = [z.conjugate().real / size for z in inv[:n]]
    return {"scale": t, "values": out, "delay": delay,
            "file_hash": s4["hash"], "method": "matched_sdd21_postproc",
            "note": "单向匹配后处理，无反射回灌",
            "in_pair": list(in_pair), "out_pair": list(out_pair),
            "remove_delay": remove_delay}
