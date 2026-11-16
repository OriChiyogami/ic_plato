"""SPICE 数值/单位解析与合法性检查。

设计要点：解析只做"能不能变成数"，不改写用户的原始字符串。
网表里始终输出用户写的原始字符串（如 "1k"），保证所见即所仿。
"""
from __future__ import annotations

import re

# SPICE 后缀（大小写不敏感，语义遵循 SPICE 而非 SI：M=milli, MEG=1e6）
_SUFFIX = {
    "t": 1e12,
    "g": 1e9,
    "meg": 1e6,
    "k": 1e3,
    "m": 1e-3,
    "u": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
    "a": 1e-18,
    "mil": 25.4e-6,
}

_NUM_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z]*)\s*$")


class UnitError(ValueError):
    pass


def parse_value(text: str | float | int) -> float:
    """把 "1k" / "2.5u" / "1e-3" / "30n" 解析成浮点数（基本单位）。"""
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip()
    if not s:
        raise UnitError("空值")
    m = _NUM_RE.match(s)
    if not m:
        raise UnitError(f"无法解析的数值: {text!r}")
    num, suf = float(m.group(1)), m.group(2).lower()
    if not suf:
        return num
    if suf in _SUFFIX:
        return num * _SUFFIX[suf]
    # 允许 "1kohm" / "2uf" 这类带单位尾巴的写法：取最长匹配前缀
    for k in sorted(_SUFFIX, key=len, reverse=True):
        if suf.startswith(k):
            rest = suf[len(k):]
            if rest in ("", "ohm", "ohms", "f", "h", "v", "a", "s", "hz"):
                return num * _SUFFIX[k]
    raise UnitError(f"未知单位后缀: {suf!r}")


def format_value(v: float) -> str:
    """把浮点数格式化成紧凑的 SPICE 数值（用于自动生成的默认值）。"""
    if v == 0:
        return "0"
    for suf, mul in (
        ("g", 1e9), ("meg", 1e6), ("k", 1e3), ("m", 1e-3),
        ("u", 1e-6), ("n", 1e-9), ("p", 1e-12), ("f", 1e-15),
    ):
        if abs(v) >= mul * 0.999999:
            q = v / mul
            if abs(q - round(q)) < 1e-9:
                return f"{int(round(q))}{suf}"
            return f"{q:.6g}{suf}"
    return f"{v:.6g}"


# 每个参数的正负/范围约束：None 表示不限制
POSITIVE = {"r", "c", "l", "w", "l", "m", "nf", "area", "ad", "as", "pd", "ps"}
NON_NEGATIVE = {"dc", "ac", "v1", "v2", "td", "tr", "tf", "pw", "per", "vo", "va", "freq"}


def check_param(name: str, text: str) -> tuple[float | None, str | None]:
    """返回 (数值, 错误信息)。错误信息非 None 表示不合法。"""
    try:
        val = parse_value(text)
    except UnitError as e:
        return None, str(e)
    low = name.lower()
    if low in POSITIVE and val <= 0:
        return val, f"{name} 必须为正数（当前 {text}）"
    if low in NON_NEGATIVE and val < 0:
        return val, f"{name} 不能为负（当前 {text}）"
    return val, None


def sanitize_node(name: str) -> str:
    """把网名转成 ngspice 可接受的节点名。

    线束成员 Q[3] 映射为 Q_3，既保留成员身份又避免 ngspice 把方括号当表达式。
    """
    s = re.sub(r"\[\s*(\d+)\s*\]", r"_\1", name.strip())
    s = re.sub(r"[^0-9A-Za-z_$#@+\-.]", "_", s)
    if not s:
        return "n_"
    if s[0].isdigit() and s != "0":
        s = "n" + s
    return s


def sanitize_instance(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_$#@+\-.]", "_", name.strip())
    return s or "X"
