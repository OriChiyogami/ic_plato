"""符号库（单一来源）。

引脚坐标只在这里定义一次：后端用它计算连接性/网表，前端通过 /api/symbols
拿到同一份数据来渲染。这样不会出现"界面画的引脚"和"网表用的引脚"两套坐标。

坐标约定：y 轴向下（与 SVG 一致），旋转为顺时针角度，先镜像后旋转再平移。
"""
from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# 图形基元：line / poly / rect / circle / arc / text
# ---------------------------------------------------------------------------

def _line(*pts: tuple[float, float], w: float = 2.0) -> dict[str, Any]:
    return {"k": "line", "pts": [list(p) for p in pts], "w": w}


def _poly(*pts: tuple[float, float], w: float = 2.0, fill: str = "none") -> dict[str, Any]:
    return {"k": "poly", "pts": [list(p) for p in pts], "w": w, "fill": fill}


def _rect(x: float, y: float, w: float, h: float, fill: str = "none", rw: float = 2.0) -> dict[str, Any]:
    return {"k": "rect", "x": x, "y": y, "w": w, "h": h, "fill": fill, "w_line": rw}


def _circle(cx: float, cy: float, r: float, fill: str = "none") -> dict[str, Any]:
    return {"k": "circle", "cx": cx, "cy": cy, "r": r, "fill": fill}


def _text(x: float, y: float, s: str, size: float = 11, anchor: str = "start") -> dict[str, Any]:
    return {"k": "text", "x": x, "y": y, "s": s, "size": size, "anchor": anchor}


def _zigzag(y0: float, y1: float, x: float = 0.0, amp: float = 7.0) -> list[list[float]]:
    """竖直电阻折线。"""
    n = 6
    pts = [[x, y0]]
    span = (y1 - y0) / n
    for i in range(n):
        pts.append([x + (amp if i % 2 == 0 else -amp), y0 + span * (i + 0.5)])
    pts.append([x, y1])
    return pts


# ---------------------------------------------------------------------------
# 器件符号
# ---------------------------------------------------------------------------
# pins: (name, x, y, side) —— side 仅用于文字/标签摆放提示

SYMBOLS: dict[str, dict[str, Any]] = {
    "R": {
        "label": "Resistor",
        "prefix": "R",
        "pins": [("1", 0.0, -30.0, "top"), ("2", 0.0, 30.0, "bottom")],
        "shapes": [
            _line((0, -30), (0, -20)),
            _poly(*[(p[0], p[1]) for p in _zigzag(-20, 20)], w=2.0),
            _line((0, 20), (0, 30)),
        ],
        "params": {
            "r": {"label": "Resistance", "default": "1k", "unit": "Ω", "required": True},
        },
        "primary": "r",
        "spice_prefix": "R",
        "terminals": 2,
    },
    "C": {
        "label": "Capacitor",
        "prefix": "C",
        "pins": [("1", 0.0, -30.0, "top"), ("2", 0.0, 30.0, "bottom")],
        "shapes": [
            _line((0, -30), (0, -6)),
            _line((-16, -6), (16, -6), w=2.6),
            _line((-16, 6), (16, 6), w=2.6),
            _line((0, 6), (0, 30)),
        ],
        "params": {
            "c": {"label": "Capacitance", "default": "1p", "unit": "F", "required": True},
        },
        "primary": "c",
        "spice_prefix": "C",
        "terminals": 2,
    },
    "L": {
        "label": "Inductor",
        "prefix": "L",
        "pins": [("1", 0.0, -30.0, "top"), ("2", 0.0, 30.0, "bottom")],
        "shapes": [
            _line((0, -30), (0, -18)),
            _poly((0, -18), (8, -14), (8, -6), (0, -3), (-8, 0), (-8, 8), (0, 11), (8, 14), (8, 20), (0, 20)),
            _line((0, 20), (0, 30)),
        ],
        "params": {
            "l": {"label": "Inductance", "default": "1n", "unit": "H", "required": True},
        },
        "primary": "l",
        "spice_prefix": "L",
        "terminals": 2,
    },
    "V": {
        "label": "Voltage Source",
        "prefix": "V",
        "pins": [("p", 0.0, -30.0, "top"), ("n", 0.0, 30.0, "bottom")],
        "shapes": [
            _line((0, -30), (0, -15)),
            _circle(0, 0, 15),
            _line((-5, -5), (5, -5)),
            _line((0, -10), (0, 0)),
            _line((-5, 5), (5, 5)),
            _line((0, 15), (0, 30)),
        ],
        "params": {
            "waveform": {"label": "Waveform", "default": "dc", "kind": "enum",
                         "choices": ["dc", "pulse", "sin", "pwl"]},
            "dc": {"label": "DC value", "default": "1", "unit": "V"},
            "ac": {"label": "AC magnitude (for AC analysis)", "default": "0", "unit": "V"},
            "v1": {"label": "Pulse V1", "default": "0", "unit": "V", "group": "pulse"},
            "v2": {"label": "Pulse V2", "default": "1", "unit": "V", "group": "pulse"},
            "td": {"label": "Delay td", "default": "0", "unit": "s", "group": "pulse"},
            "tr": {"label": "Rise tr", "default": "1p", "unit": "s", "group": "pulse"},
            "tf": {"label": "Fall tf", "default": "1p", "unit": "s", "group": "pulse"},
            "pw": {"label": "Width pw", "default": "1n", "unit": "s", "group": "pulse"},
            "per": {"label": "Period per", "default": "2n", "unit": "s", "group": "pulse"},
            "vo": {"label": "Offset vo", "default": "0.5", "unit": "V", "group": "sin"},
            "va": {"label": "Amplitude va", "default": "0.1", "unit": "V", "group": "sin"},
            "freq": {"label": "Frequency", "default": "1G", "unit": "Hz", "group": "sin"},
            "pwl": {"label": "PWL 点列（t v t v …）", "default": "", "group": "pwl"},
        },
        "primary": "dc",
        "spice_prefix": "V",
        "terminals": 2,
    },
    "I": {
        "label": "Current Source",
        "prefix": "I",
        "pins": [("p", 0.0, -30.0, "top"), ("n", 0.0, 30.0, "bottom")],
        "shapes": [
            _line((0, -30), (0, -15)),
            _circle(0, 0, 15),
            _line((0, 8), (0, -8)),
            _poly((-5, -2), (0, -9), (5, -2)),
            _line((0, 15), (0, 30)),
        ],
        "params": {
            "waveform": {"label": "Waveform", "default": "dc", "kind": "enum",
                         "choices": ["dc", "pulse", "sin", "pwl"]},
            "dc": {"label": "DC value", "default": "100u", "unit": "A"},
            "ac": {"label": "AC magnitude (for AC analysis)", "default": "0", "unit": "A"},
            "v1": {"label": "Pulse I1", "default": "0", "unit": "A", "group": "pulse"},
            "v2": {"label": "Pulse I2", "default": "100u", "unit": "A", "group": "pulse"},
            "td": {"label": "Delay td", "default": "0", "unit": "s", "group": "pulse"},
            "tr": {"label": "Rise tr", "default": "1p", "unit": "s", "group": "pulse"},
            "tf": {"label": "Fall tf", "default": "1p", "unit": "s", "group": "pulse"},
            "pw": {"label": "Width pw", "default": "1n", "unit": "s", "group": "pulse"},
            "per": {"label": "Period per", "default": "2n", "unit": "s", "group": "pulse"},
            "vo": {"label": "Offset vo", "default": "0", "unit": "A", "group": "sin"},
            "va": {"label": "Amplitude va", "default": "50u", "unit": "A", "group": "sin"},
            "freq": {"label": "Frequency", "default": "1G", "unit": "Hz", "group": "sin"},
            "pwl": {"label": "PWL 点列（t v t v …）", "default": "", "group": "pwl"},
        },
        "primary": "dc",
        "spice_prefix": "I",
        "terminals": 2,
    },
    "E": {
        "label": "VCVS (Voltage Controlled Voltage Source)",
        "prefix": "E",
        "pins": [("out_p", 0.0, -40.0, "top"), ("out_n", 0.0, 40.0, "bottom"),
                 ("ctrl_p", -50.0, -20.0, "left"), ("ctrl_n", -50.0, 20.0, "left")],
        "shapes": [_line((0, -40), (0, -16)), _circle(0, 0, 16),
                   _text(-6, -3, "+", 10), _text(-6, 11, "-", 10),
                   _line((0, 16), (0, 40)), _line((-50, -20), (-16, -7)),
                   _line((-50, 20), (-16, 7))],
        "params": {"gain": {"label": "Voltage gain", "default": "1", "required": True}},
        "primary": "gain",
        "spice_prefix": "E",
        "terminals": 4,
    },
    "NMOS": {
        "label": "NMOS (4-terminal)",
        "prefix": "M",
        "pins": [
            ("D", 20.0, -40.0, "top"),
            ("G", -40.0, 0.0, "left"),
            ("S", 20.0, 40.0, "bottom"),
            ("B", 40.0, 0.0, "right"),
        ],
        "shapes": [
            # 漏/源引线：沟道两端先向右折 90°，端口在折后的两只脚上
            _line((0, -16), (20, -16)),
            _line((20, -16), (20, -40)),
            _line((0, 16), (20, 16)),
            _line((20, 16), (20, 40)),
            # 沟道竖线
            _line((0, -16), (0, 16), w=2.4),
            # 栅极板与引线
            _line((-7, -16), (-7, 16), w=2.4),
            _line((-40, 0), (-7, 0)),
            # 体端引线（从沟道中点向右引出，带箭头指示 N/P）
            _line((0, 0), (40, 0)),
            _poly((10, -4), (16, 0), (10, 4)),
        ],
        "params": {
            "w": {"label": "Width W", "default": "1u", "unit": "m", "required": True},
            "l": {"label": "Length L", "default": "30n", "unit": "m", "required": True},
            "m": {"label": "Multiplier M", "default": "1", "unit": ""},
            "nf": {"label": "Fingers NF", "default": "1", "unit": ""},
        },
        "primary": "w",
        "spice_prefix": "M",
        "terminals": 4,
        "needs_model": True,
        "model_kind": "nmos",
        "arrow": "in",  # NMOS 体端箭头指向沟道
    },
    "PMOS": {
        "label": "PMOS (4-terminal)",
        "prefix": "M",
        "pins": [
            ("D", 20.0, -40.0, "top"),
            ("G", -40.0, 0.0, "left"),
            ("S", 20.0, 40.0, "bottom"),
            ("B", 40.0, 0.0, "right"),
        ],
        "shapes": [
            _line((0, -16), (20, -16)),
            _line((20, -16), (20, -40)),
            _line((0, 16), (20, 16)),
            _line((20, 16), (20, 40)),
            _line((0, -16), (0, 16), w=2.4),
            _line((-7, -16), (-7, 16), w=2.4),
            _line((-40, 0), (-7, 0)),
            # 栅极小圆圈（PMOS 标识）
            _circle(-11, 0, 3.5),
            _line((0, 0), (40, 0)),
            _poly((14, -4), (8, 0), (14, 4)),
        ],
        "params": {
            "w": {"label": "Width W", "default": "1u", "unit": "m", "required": True},
            "l": {"label": "Length L", "default": "30n", "unit": "m", "required": True},
            "m": {"label": "Multiplier M", "default": "1", "unit": ""},
            "nf": {"label": "Fingers NF", "default": "1", "unit": ""},
        },
        "primary": "w",
        "spice_prefix": "M",
        "terminals": 4,
        "needs_model": True,
        "model_kind": "pmos",
        "arrow": "out",
    },
    "GND": {
        "label": "Ground",
        "prefix": "GND",
        "pins": [("0", 0.0, 0.0, "top")],
        "shapes": [
            _line((0, 0), (0, 14)),
            _line((-14, 14), (14, 14), w=2.6),
            _line((-9, 19), (9, 19), w=2.2),
            _line((-4, 24), (4, 24), w=2.0),
        ],
        "params": {},
        "primary": None,
        "spice_prefix": None,
        "terminals": 1,
        "is_ground": True,
    },
    "K": {
        "label": "Mutual Inductance",
        "prefix": "K",
        "pins": [],
        "shapes": [_circle(-10, 0, 10), _circle(10, 0, 10), _text(-5, 4, "K", 10)],
        "params": {},
        "primary": None,
        "spice_prefix": "K",
        "terminals": 0,
    },
}

# 别名
SYMBOLS["GND"].setdefault("alias", "ground")


def transform_point(x: float, y: float, ox: float, oy: float, rot: int, mirror: bool) -> tuple[float, float]:
    """局部坐标 -> 绝对坐标。与前端 SVG transform 顺序保持一致。"""
    lx, ly = (-x if mirror else x), y
    th = math.radians(rot % 360)
    c, s = math.cos(th), math.sin(th)
    return (round(ox + lx * c - ly * s, 4), round(oy + lx * s + ly * c, 4))


def pin_positions(dev_type: str, layout: dict[str, Any]) -> dict[str, tuple[float, float]]:
    sym = SYMBOLS[dev_type]
    out = {}
    for name, px, py, _side in sym["pins"]:
        out[name] = transform_point(
            px, py, layout["x"], layout["y"], int(layout.get("rot", 0)), bool(layout.get("mirror", False))
        )
    return out


_SIDE_DIR = {"top": (0.0, -1.0), "bottom": (0.0, 1.0), "left": (-1.0, 0.0), "right": (1.0, 0.0)}


def rotate_vec(x: float, y: float, rot: int, mirror: bool) -> tuple[float, float]:
    lx = -x if mirror else x
    th = math.radians(rot % 360)
    c, s = math.cos(th), math.sin(th)
    return (round(lx * c - y * s, 6), round(lx * s + y * c, 6))


def pin_dirs(dev_type: str, layout: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """引脚朝外的单位方向（绝对坐标），用于自动布线时先引出一小段。"""
    sym = SYMBOLS[dev_type]
    rot = int(layout.get("rot", 0))
    mir = bool(layout.get("mirror", False))
    out = {}
    for name, _px, _py, side in sym["pins"]:
        dx, dy = _SIDE_DIR.get(side, (0.0, -1.0))
        out[name] = rotate_vec(dx, dy, rot, mir)
    return out


def symbols_payload() -> dict[str, Any]:
    return SYMBOLS
