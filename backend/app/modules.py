"""电路模块（可复用黑盒）的封装与存取。

一个模块 = 一段 .subckt 文本 + 引脚表 + 自绘符号图元。
存放位置：<项目根>/modules/<id>.json，跨工程可用。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from .connectivity import build_view
from .model import CircuitDoc
from .netlist import NetlistError, device_line, ordered_subckt_definitions
from .units import sanitize_node

if os.environ.get("ICPLATO_HOME"):
    _DATA_ROOT = Path(os.environ["ICPLATO_HOME"]).expanduser().resolve()
elif getattr(sys, "frozen", False):
    _exe_dir = Path(sys.executable).resolve().parent
    _candidates = (_exe_dir.parent.parent, _exe_dir.parent, _exe_dir)
    _DATA_ROOT = next((p for p in _candidates
                       if (p / "backend" / "app" / "main.py").is_file()
                       and (p / "projects").is_dir()), _exe_dir)
else:
    _DATA_ROOT = Path(__file__).resolve().parents[2]
MODULE_DIR = _DATA_ROOT / "modules"


class ModuleError(ValueError):
    pass


def _ensure_dir() -> Path:
    MODULE_DIR.mkdir(parents=True, exist_ok=True)
    return MODULE_DIR


def list_modules() -> list[dict[str, Any]]:
    out = []
    for f in sorted(_ensure_dir().glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            continue
    return out


def load_module(mid: str) -> dict[str, Any] | None:
    f = _ensure_dir() / f"{mid}.json"
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def save_module(mod: dict[str, Any]) -> Path:
    f = _ensure_dir() / f"{mod['id']}.json"
    f.write_text(json.dumps(mod, indent=2, ensure_ascii=False), encoding="utf-8")
    return f


def delete_module(mid: str) -> bool:
    f = _ensure_dir() / f"{mid}.json"
    if f.exists():
        f.unlink()
        return True
    return False


def default_symbol(pins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """默认外观：圆角矩形 + 每个引脚一小段引线。"""
    n = max(1, len(pins))
    h = max(80, 30 * n + 30)
    half = h / 2
    shapes: list[dict[str, Any]] = [
        {"k": "rect", "x": -45, "y": -half, "w": 90, "h": h, "fill": "#ffffff", "w_line": 2},
    ]
    for p in pins:
        px, py = float(p["x"]), float(p["y"])
        side = p.get("side", "left")
        if side == "left":
            shapes.append({"k": "line", "pts": [[px, py], [-45, py]], "w": 2})
        elif side == "right":
            shapes.append({"k": "line", "pts": [[45, py], [px, py]], "w": 2})
        elif side == "top":
            shapes.append({"k": "line", "pts": [[px, py], [px, -half]], "w": 2})
        else:
            shapes.append({"k": "line", "pts": [[px, half], [px, py]], "w": 2})
    return shapes


def default_pins(names: list[str]) -> list[dict[str, Any]]:
    bundled = [nm for nm in names if re.match(r"^(.+)\[(\d+)\]$", nm)]
    normal = [nm for nm in names if nm not in bundled]
    h = max(80, 30 * len(normal) + 30, 20 * len(bundled) + 30)
    pins = []
    if not bundled:
        n = len(normal)
        half = (n + 1) // 2
        for i, nm in enumerate(normal):
            left = i < half
            idx_in_side = i if left else i - half
            cnt = max(half if left else n - half, 1)
            yy = -h / 2 + (h / (cnt + 1)) * (idx_in_side + 1)
            pins.append({"name": nm, "x": -60 if left else 60, "y": round(yy, 1),
                         "side": "left" if left else "right"})
        return pins
    # 线束成员排在同一侧，方便画成一条粗线；其余引脚放另一侧。
    for k, nm in enumerate(bundled):
        pin = {"name": nm, "x": -60, "y": round(-h / 2 + 20 * (k + 1), 1), "side": "left"}
        match = re.match(r"^(.+)\[(\d+)\]$", nm)
        pin["bundle"] = match.group(1)
        pin["index"] = int(match.group(2))
        pins.append(pin)
    for j, nm in enumerate(normal):
        pins.append({"name": nm, "x": 60,
                     "y": round(-h / 2 + 20 * (j + 1) + 10, 1), "side": "right"})
    return pins


def _subckt_name(definition: str) -> str | None:
    match = re.search(r"(?im)^\s*\.subckt\s+(\S+)", definition)
    return match.group(1).lower() if match else None


def _append_subckt(definition: str, ordered: list[str], by_name: dict[str, str]) -> None:
    text = definition.strip()
    key = _subckt_name(text)
    if not key:
        raise ModuleError("模块依赖缺少有效的 .subckt 定义")
    previous = by_name.get(key)
    if previous is not None:
        if "\n".join(previous.split()).lower() != "\n".join(text.split()).lower():
            raise ModuleError(f"模块依赖中存在同名但定义不同的 .subckt: {key}")
        return
    by_name[key] = text
    ordered.append(text)


def package(doc: CircuitDoc, name: str, device_ids: list[str],
            port_net_ids: list[str]) -> dict[str, Any]:
    """把选中的器件封装成模块。

    device_ids   : 模块内部包含的器件
    port_net_ids : 作为引脚的节点（按传入顺序）
    """
    view = build_view(doc)
    inner = set(device_ids)
    if not inner:
        raise ModuleError("没有选中任何器件")
    errs = [d for d in view.diagnostics if d.level == "error"]
    if errs:
        raise ModuleError("电路还有错误，先修好再封装：" + "；".join(d.message for d in errs[:3]))

    net_by_id = {n.id: n for n in view.nets}
    ports = []
    for nid in port_net_ids:
        n = net_by_id.get(nid)
        if not n:
            continue
        if n.is_ground:
            continue
        ports.append(n)
    if len(ports) < 1:
        raise ModuleError("至少要选一个引脚")

    body: list[str] = []
    dependencies: list[str] = []
    definitions: dict[str, str] = {}
    for dev in doc.devices:
        if dev.id not in inner:
            continue
        try:
            line = device_line(dev, view)
        except NetlistError as e:
            raise ModuleError(str(e)) from None
        if line:
            body.append(line)
        if dev.type == "BLOCK":
            for definition in dev.block_dependencies:
                _append_subckt(definition, dependencies, definitions)
            if dev.block_subckt:
                _append_subckt(dev.block_subckt, dependencies, definitions)
    if not body:
        raise ModuleError("选中的器件没有生成任何网表行")

    dependencies = ordered_subckt_definitions(dependencies)

    mod_name = re.sub(r"[^0-9A-Za-z_]", "_", name.strip()) or "module"
    if mod_name[:1].isdigit():
        mod_name = "m_" + mod_name
    port_names = [n.spice_name for n in ports]
    subckt = ".subckt {n} {p}\n{b}\n.ends {n}".format(
        n=mod_name, p=" ".join(port_names), b="\n".join(body))

    if _subckt_name(subckt) in definitions:
        raise ModuleError(f"新模块名与现有子模块冲突: {mod_name}")

    libs: list[str] = []
    for dev in doc.devices:
        if dev.id not in inner:
            continue
        if dev.model and dev.model.library_id not in libs:
            libs.append(dev.model.library_id)
        if dev.type == "BLOCK":
            for library_id in dev.block_libs:
                if library_id not in libs:
                    libs.append(library_id)

    # 引脚显示名保留 Q[0] 这类成员名（便于画成线束），.subckt 端口仍用合法节点名 Q_0。
    display_names = []
    for n in ports:
        nm = n.name if n.name and "[" in n.name else n.spice_name
        if nm in display_names:
            nm = n.spice_name
        display_names.append(nm)
    pins = default_pins(display_names)
    mod = {
        "id": "mod_" + re.sub(r"\W+", "_", mod_name.lower())[:40],
        "name": mod_name,
        "pins": pins,
        "shapes": default_symbol(pins),
        "subckt": subckt,
        "dependencies": dependencies,
        "libs": libs,
        "source": {"project": doc.name, "devices": len(body)},
    }
    return mod


def port_candidates(doc: CircuitDoc, device_ids: list[str]) -> list[dict[str, Any]]:
    """列出可作为引脚的节点：与外部有连接的优先，其次是有网名的。

    返回 [{id, name, spice, pins, external, labeled, ground, default}]
    """
    view = build_view(doc)
    inner = set(device_ids)
    out = []
    for n in view.nets:
        if not n.pins:
            continue
        has_inner = any(p.device_id in inner for p in n.pins)
        if not has_inner:
            continue
        has_outer = any(p.device_id not in inner for p in n.pins)
        labeled = bool(n.label_ids)
        out.append({
            "id": n.id, "name": n.name, "spice": n.spice_name,
            "pins": len(n.pins), "external": has_outer, "labeled": labeled,
            "ground": n.is_ground,
            "default": (has_outer or labeled) and not n.is_ground,
        })
    out.sort(key=lambda x: (x["ground"], not x["external"], x["spice"].lower()))
    return out
