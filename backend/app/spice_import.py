"""受限 SPICE `.subckt` 导入器（展开为晶体管级原理图）。

支持：.subckt/.ends 递归展开、R/C/L/V/I/M/X 器件、位置式端口映射。
不支持（会显式报错，绝不静默丢弃）：.param/.func、B/E/G/F/H 行为源、二极管/三极管、
.model 内部定义、花括号表达式、条件语句。

导入结果和手绘电路完全一样：都是同一份 CircuitDoc（器件 + 导线 + 标签），
因此可以继续在界面上编辑、被 AI 操作、生成网表、仿真。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from .library import Library, LibraryRegistry

DEV_LETTER = {"M": "MOS", "R": "R", "C": "C", "L": "L", "V": "V", "I": "I"}
PINS = {
    "NMOS": ["D", "G", "S", "B"], "PMOS": ["D", "G", "S", "B"],
    "R": ["1", "2"], "C": ["1", "2"], "L": ["1", "2"], "V": ["p", "n"], "I": ["p", "n"],
}
SUPPORTED_PREFIX = set("MRCLVIX")


class ImportError_(ValueError):
    pass


@dataclass
class FlatDev:
    name: str
    type: str
    nodes: list[str]
    params: dict[str, str] = field(default_factory=dict)
    model: str | None = None
    block: dict[str, Any] | None = None


@dataclass
class FlatCircuit:
    top: str
    ports: list[str]
    devices: list[FlatDev]
    nets: dict[str, list[tuple[str, str]]]
    notes: list[str]
    source_lines: int


def _tokenize(line: str) -> list[str]:
    return [t for t in re.split(r"[\s,()]+", line.strip()) if t]


def _find_subckt(lib: Library, name: str) -> dict[str, Any]:
    for s in lib.subckts:
        if s["name"].lower() == name.lower():
            return s
    raise ImportError_(f"库 {lib.name} 里没有 .subckt {name}")


def _body_lines(registry: LibraryRegistry, lib: Library, name: str) -> list[str]:
    """重新读文件拿到 subckt 正文（registry 里只存了端口，不存正文）。"""
    text = lib.resolved_path.read_text(encoding="utf-8", errors="ignore")
    out: list[str] = []
    inside = False
    buf: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("*") or not line:
            continue
        if line.startswith("+"):
            if buf:
                buf[-1] += " " + line[1:].strip()
            continue
        buf.append(line)
    for line in buf:
        m = re.match(r"^\.subckt\s+(\S+)(.*)$", line, re.I)
        if m:
            inside = m.group(1).lower() == name.lower()
            continue
        if re.match(r"^\.ends", line, re.I):
            inside = False
            continue
        if inside:
            out.append(line)
    return out


def _collect_subckt_closure(registry: LibraryRegistry, lib: Library, root: str) -> str:
    """收集子电路及其依赖子电路的 .subckt 文本，供 BLOCK 保持完整仿真定义。"""
    seen: list[str] = []
    blocks: list[str] = []

    def visit(name: str) -> None:
        key = name.lower()
        if key in seen:
            return
        seen.append(key)
        sub = _find_subckt(lib, name)
        lines = _body_lines(registry, lib, sub["name"])
        for raw in lines:
            toks = _tokenize(raw)
            if toks and toks[0][0].upper() == "X" and len(toks) >= 3:
                visit(toks[-1])
        header = f".subckt {sub['name']} {' '.join(sub['ports'])}"
        blocks.append("\n".join([header, *lines, f".ends {sub['name']}"]))

    visit(root)
    return "\n\n".join(blocks)


def _parse_multiplier(val: str | None) -> float:
    if not val:
        return 1.0
    try:
        m = float(val)
        return m if m > 0 else 1.0
    except ValueError:
        return 1.0


def _merge_parallel_mos(devices: list[FlatDev], notes: list[str]) -> list[FlatDev]:
    """合并完全并联的同型 MOS（type/model/w/l/D/G/S/B 均一致），累加 m 倍数。"""
    merged: list[FlatDev] = []
    groups: dict[tuple[Any, ...], tuple[FlatDev, float, int]] = {}
    for d in devices:
        if d.type not in ("NMOS", "PMOS"):
            merged.append(d)
            continue
        key = (
            d.type,
            (d.model or "").lower(),
            d.params.get("w", "").lower(),
            d.params.get("l", "").lower(),
            tuple(d.nodes),
            d.params.get("nf", ""),
        )
        m_val = _parse_multiplier(d.params.get("m"))
        if key in groups:
            base, total_m, cnt = groups[key]
            total_m += m_val
            cnt += 1
            groups[key] = (base, total_m, cnt)
        else:
            groups[key] = (d, m_val, 1)
            merged.append(d)
    for base, total_m, cnt in groups.values():
        if cnt > 1:
            base.params["m"] = str(int(total_m)) if abs(total_m - round(total_m)) < 1e-9 else f"{total_m:g}"
            notes.append(f"合并并联 {base.type}: {base.name} 等 {cnt} 个器件 -> m={base.params['m']}")
    return merged


def flatten(registry: LibraryRegistry, lib: Library, subckt: str,
            port_map: dict[str, str] | None = None, prefix: str = "",
            net_prefix: str = "", *,
            flatten_subckts: bool = True,
            merge_parallel: bool = True) -> FlatCircuit:
    from .modules import default_pins, default_symbol

    sub = _find_subckt(lib, subckt)
    ports = sub["ports"]
    pmap = dict(port_map or {p: p for p in ports})
    devices: list[FlatDev] = []
    nets: dict[str, list[tuple[str, str]]] = {}
    notes: list[str] = []
    lines = _body_lines(registry, lib, subckt)

    def node_of(n: str) -> str:
        # 端口用外部网络名，内部节点加实例前缀，避免同一单元多次实例化时互相串网
        return pmap[n] if n in pmap else f"{net_prefix}{n}"

    for raw in lines:
        toks = _tokenize(raw)
        if not toks:
            continue
        letter = toks[0][0].upper()
        if letter == "X":
            if len(toks) < 3:
                raise ImportError_(f"无法解析的 X 实例: {raw}")
            child = toks[-1]
            child_nodes = toks[1:-1]
            csub = _find_subckt(lib, child)
            if len(child_nodes) != len(csub["ports"]):
                raise ImportError_(
                    f"{toks[0]} 的端口数 {len(child_nodes)} 与 .subckt {child} 定义的 "
                    f"{len(csub['ports'])} 不一致"
                )
            if not flatten_subckts:
                pins = default_pins(list(csub["ports"]))
                shapes = default_symbol(pins)
                subckt_text = _collect_subckt_closure(registry, lib, csub["name"])
                block_name = prefix + toks[0]
                devices.append(FlatDev(
                    name=block_name if block_name[:1].upper() == "X" else f"X_{block_name}",
                    type="BLOCK",
                    nodes=[node_of(n) for n in child_nodes],
                    block={
                        "name": csub["name"],
                        "ports": list(csub["ports"]),
                        "pins": pins,
                        "shapes": shapes,
                        "subckt": subckt_text,
                        "libs": [lib.id],
                    },
                ))
                notes.append(f"保留子电路 {toks[0]} -> {child}（BLOCK，{len(csub['ports'])} 引脚）")
                continue
            cmap = {p: node_of(n) for p, n in zip(csub["ports"], child_nodes)}
            sub_flat = flatten(registry, lib, child, cmap,
                               f"{prefix}{toks[0]}_", f"{prefix}{toks[0]}_",
                               flatten_subckts=True, merge_parallel=merge_parallel)
            devices.extend(sub_flat.devices)
            notes.append(f"展开 {toks[0]} -> {child}（{len(sub_flat.devices)} 个器件）")
            continue
        if letter not in SUPPORTED_PREFIX:
            raise ImportError_(
                f"不支持的器件/语句 “{raw}”：第一版只支持 R/C/L/V/I/M/X，"
                "其它语法（行为源、二极管、.param 等）不会静默忽略"
            )
        if letter == "M":
            if len(toks) < 6:
                raise ImportError_(f"MOS 行格式不对: {raw}")
            name = prefix + toks[0]
            d, g, s, b, model = toks[1], toks[2], toks[3], toks[4], toks[5]
            params = {}
            for t in toks[6:]:
                if "=" in t:
                    k, v = t.split("=", 1)
                    if k.lower() in ("w", "l", "m", "nf"):
                        params[k.lower()] = v
            info = registry.find_model(model)
            if info is None:
                raise ImportError_(f"模型 {model} 未在已注册的库中找到，请先注册该模型文件")
            ml = info[1]["type"]
            if ml not in ("nmos", "pmos"):
                raise ImportError_(f"模型 {model} 不是 MOS 模型（type={ml}）")
            dev = FlatDev(name=name, type="NMOS" if ml == "nmos" else "PMOS",
                          nodes=[node_of(d), node_of(g), node_of(s), node_of(b)],
                          params={"w": params.get("w", "1u"), "l": params.get("l", "30n")},
                          model=model)
            if "m" in params:
                dev.params["m"] = params["m"]
            devices.append(dev)
            continue
        if letter in "RCL":
            if len(toks) < 3:
                raise ImportError_(f"{letter} 行格式不对: {raw}")
            val = toks[3] if len(toks) > 3 else ""
            devices.append(FlatDev(
                name=prefix + toks[0], type=letter,
                nodes=[node_of(toks[1]), node_of(toks[2])],
                params={{"R": "r", "C": "c", "L": "l"}[letter]: val},
            ))
            continue
        if letter in "VI":
            if len(toks) < 3:
                raise ImportError_(f"{letter} 行格式不对: {raw}")
            name = prefix + toks[0]
            nodes = [node_of(toks[1]), node_of(toks[2])]
            rest = toks[3:]
            params: dict[str, str] = {"waveform": "dc", "dc": "0"}
            if rest and rest[0].upper() == "DC":
                params["dc"] = rest[1] if len(rest) > 1 else "0"
            elif rest and rest[0].upper() in ("PULSE", "SIN"):
                raise ImportError_(
                    f"{name}: 内置源波形 {rest[0]} 暂不自动导入，请在界面里填参数"
                )
            elif rest:
                params["dc"] = rest[0]
            devices.append(FlatDev(name=name, type=letter, nodes=nodes, params=params))
            continue

    # SPICE 用首字母判定器件类型：展开后的名字必须保留正确首字母，
    # 否则像 X0_MP 会被 ngspice 当成子电路实例。
    need = {"NMOS": "M", "PMOS": "M", "R": "R", "C": "C", "L": "L", "V": "V", "I": "I", "BLOCK": "X"}
    for d in devices:
        want = need[d.type]
        if d.name[:1].upper() != want:
            d.name = f"{want}_{d.name}"

    if merge_parallel:
        devices = _merge_parallel_mos(devices, notes)

    # 网络只在最外层由器件表统一构建，避免递归时重复累计
    for d in devices:
        pin_names = d.block["ports"] if d.type == "BLOCK" and d.block else PINS[d.type]
        for pin, net in zip(pin_names, d.nodes):
            entry = nets.setdefault(net, [])
            if (d.name, pin) not in entry:
                entry.append((d.name, pin))
    return FlatCircuit(subckt, ports, devices, nets, notes, len(lines))


# ---------------------------------------------------------------------------
# 自动布局与走线（电源轨 + 中间通道）
# ---------------------------------------------------------------------------

def build_ops(flat: FlatCircuit, registry: LibraryRegistry, lib: Library,
              port_labels: dict[str, str] | None = None,
              x0: float = 260.0, *,
              hide_bulk_wires: bool = True,
              label_global_nets: bool = True) -> tuple[list[dict[str, Any]], list[str]]:
    """自动布局：PMOS 一行、NMOS 一行，BLOCK 独立排列；电源轨在上下，
    B 衬底与全局/高扇出网络改为局部短引线 + 网名标签，不挤占中间信号通道。

    生成的仍然是普通器件 + 导线 + 标签，可以继续手工调整。
    """
    from .signal_names import signal_role
    from .symbols import pin_positions, transform_point

    GLOBAL_LABEL_ROLES = {"clock", "control", "bus"}
    labels = dict(port_labels or {})
    ops: list[dict[str, Any]] = []
    warns: list[str] = []

    # 竖直通道占用表：避免不同网络的引线共用同一 x（否则端点会落在别的导线上变成短路）
    occupied: list[tuple[float, float, float]] = []

    def free_x(x: float, y0: float, y1: float) -> bool:
        lo, hi = min(y0, y1), max(y0, y1)
        for (ox, oy0, oy1) in occupied:
            if abs(ox - x) > 0.5:
                continue
            if hi < min(oy0, oy1) - 1 or lo > max(oy0, oy1) + 1:
                continue
            return False
        return True

    all_pins: list[tuple[float, float]] = []

    def hits_pin(points: list[list[float]], skip: tuple[float, float] | list[tuple[float, float]]) -> bool:
        skips = [skip] if isinstance(skip, tuple) and len(skip) == 2 and isinstance(skip[0], (int, float)) else list(skip)
        for i in range(len(points) - 1):
            ax, ay = points[i]
            bx, by = points[i + 1]
            for (qx, qy) in all_pins:
                if any(abs(qx - sx) < 1e-6 and abs(qy - sy) < 1e-6 for sx, sy in skips):
                    continue
                dx, dy = bx - ax, by - ay
                L2 = dx * dx + dy * dy
                if L2 < 1e-9:
                    continue
                t = max(0.0, min(1.0, ((qx - ax) * dx + (qy - ay) * dy) / L2))
                if ((ax + t * dx - qx) ** 2 + (ay + t * dy - qy) ** 2) ** 0.5 < 0.6:
                    return True
        return False

    def make_stub(px: float, py: float, T: float, prefer: list[float]) -> float:
        """从引脚 (px,py) 引到通道 y=T，返回实际使用的竖直 x。

        约束：不与其他网络共用竖直通道、不从别的引脚上方穿过
        （端点压在别的引脚引线上会造成意外短路）。
        """
        cands = list(prefer) + [d for d in range(10, 400, 10)] + [-d for d in range(10, 400, 10)]
        for dx in cands:
            vx = px + dx
            path = ([[px, py], [px, T]] if abs(dx) < 1e-9
                    else [[px, py], [vx, py], [vx, T]])
            if not free_x(vx, py, T):
                continue
            if hits_pin(path, (px, py)):
                continue
            occupied.append((vx, min(py, T), max(py, T)))
            add_wire(path)
            return vx
        # 极端情况：所有位置都被占，退回最常见走法并记录告警
        vx = px + (prefer[0] if prefer else 0)
        occupied.append((vx, min(py, T), max(py, T)))
        add_wire([[px, py], [vx, py], [vx, T]] if abs(vx - px) > 1e-9 else [[px, py], [px, T]])
        warns.append(f"引脚 ({px},{py}) 的走线空间拥挤，可能与其他导线重叠，请手工调整")
        return vx

    def add_wire(points: list[list[float]]) -> bool:
        """过滤退化（重复点）导线，避免生成零长度导线。"""
        clean: list[list[float]] = []
        for pt in points:
            if not clean or abs(clean[-1][0] - pt[0]) > 1e-6 or abs(clean[-1][1] - pt[1]) > 1e-6:
                clean.append([round(pt[0], 3), round(pt[1], 3)])
        if len(clean) < 2:
            return False
        ops.append({"op": "add_wire", "points": clean})
        return True

    def add_pin_label(dn: str, pin: str, net: str, dx: float = 0.0) -> None:
        text = labels.get(net, net)
        px, py = pin_xy[(dn, pin)]
        if abs(dx) > 1e-6:
            path = [[px, py], [px + dx, py]]
            if not hits_pin(path, (px, py)):
                add_wire(path)
                ops.append({"op": "add_label", "text": text, "x": px + dx, "y": py})
                return
        ops.append({"op": "add_label", "text": text, "x": px, "y": py})

    pmos = [d for d in flat.devices if d.type == "PMOS"]
    nmos = [d for d in flat.devices if d.type == "NMOS"]
    blocks = [d for d in flat.devices if d.type == "BLOCK"]
    other = [d for d in flat.devices if d.type not in ("PMOS", "NMOS", "BLOCK")]

    STEP = 200.0
    VDD_Y, VSS_Y = 100.0, 700.0
    PM_Y, NM_Y = 220.0, 600.0
    TRACK_Y0, TRACK_DY = 300.0, 20.0

    pos: dict[str, tuple[float, float, int, bool]] = {}
    for i, d in enumerate(pmos):
        pos[d.name] = (x0 + i * STEP, PM_Y, 180, True)     # 源极朝上
    for i, d in enumerate(nmos):
        pos[d.name] = (x0 + i * STEP, NM_Y, 0, False)
    for i, d in enumerate(blocks):
        col = i % 4
        row = i // 4
        pos[d.name] = (x0 + col * 240.0, 380.0 + row * 220.0, 0, False)
    for i, d in enumerate(other):
        pos[d.name] = (x0 - 200.0, 300.0 + i * 120.0, 0, False)

    dev_by_name = {d.name: d for d in flat.devices}
    for d in flat.devices:
        x, y, rot, mir = pos[d.name]
        if d.type == "BLOCK" and d.block:
            ops.append({
                "op": "add_block",
                "name": d.name,
                "module": {
                    "name": d.block["name"],
                    "pins": d.block["pins"],
                    "shapes": d.block["shapes"],
                    "subckt": d.block["subckt"],
                    "libs": d.block.get("libs", []),
                },
                "layout": {"x": x, "y": y, "rot": rot, "mirror": mir},
            })
            continue
        op: dict[str, Any] = {
            "op": "add_device", "type": d.type, "name": d.name,
            "params": d.params, "layout": {"x": x, "y": y, "rot": rot, "mirror": mir},
        }
        if d.type in ("NMOS", "PMOS"):
            info = registry.find_model(d.model or "")
            if info is None:
                raise ImportError_(f"模型 {d.model} 找不到")
            op["model"] = {"library_id": info[0].id, "model": d.model}
        ops.append(op)

    pin_xy: dict[tuple[str, str], tuple[float, float]] = {}
    for d in flat.devices:
        x, y, rot, mir = pos[d.name]
        if d.type == "BLOCK" and d.block:
            for p in d.block["pins"]:
                pin_xy[(d.name, p["name"])] = transform_point(
                    float(p.get("x", 0)), float(p.get("y", 0)), x, y, rot, mir
                )
        else:
            for pin, xy in pin_positions(d.type, {"x": x, "y": y, "rot": rot, "mirror": mir}).items():
                pin_xy[(d.name, pin)] = xy
    all_pins.extend(pin_xy.values())

    def supply_y(net: str) -> float | None:
        role = signal_role(net)
        if role == "power":
            return VDD_Y
        if role == "ground":
            return VSS_Y
        return None

    # 预先处理 MOS 衬底 B：绝不让 B 脚进入中间信号通道
    local_bulk_pins: set[tuple[str, str]] = set()
    if hide_bulk_wires:
        for d in flat.devices:
            if d.type not in ("NMOS", "PMOS"):
                continue
            d_net, _, s_net, b_net = d.nodes
            bx, by = pin_xy[(d.name, "B")]
            tie_pin = "S" if b_net == s_net else ("D" if b_net == d_net else None)
            if tie_pin:
                sx, sy = pin_xy[(d.name, tie_pin)]
                jog = bx + 10.0
                path = [[sx, sy], [jog, sy], [jog, by], [bx, by]]
                if not hits_pin(path, [(bx, by), (sx, sy)]):
                    add_wire(path)
                else:
                    add_pin_label(d.name, "B", b_net, dx=0.0)
            else:
                add_pin_label(d.name, "B", b_net, dx=0.0)
            local_bulk_pins.add((d.name, "B"))

    # 电源/地轨（跳过已局部处理的 B 脚）
    rails: dict[float, list[float]] = {}
    for net, pins in flat.nets.items():
        ry = supply_y(net)
        if ry is None:
            continue
        for (dn, pin) in pins:
            if (dn, pin) in local_bulk_pins:
                continue
            rails.setdefault(ry, []).append(pin_xy[(dn, pin)][0])
    for ry, xs in rails.items():
        if xs:
            add_wire([[min(xs), ry], [max(xs), ry]])

    track_y = TRACK_Y0
    for net, pins in sorted(flat.nets.items()):
        active_pins = [p for p in pins if p not in local_bulk_pins]
        if not active_pins:
            continue
        ry = supply_y(net)
        if ry is not None:
            for (dn, pin) in active_pins:
                px, py = pin_xy[(dn, pin)]
                make_stub(px, py, ry, [0, 60, -60, 70, -70, 50])
            label = labels.get(net, net)
            xs = [pin_xy[(dn, pin)][0] for (dn, pin) in active_pins]
            if xs:
                ops.append({"op": "add_label", "text": label, "x": max(xs), "y": ry})
            continue

        role = signal_role(net)
        # 全局信号（时钟/控制/总线）或高扇出网络改为局部短引线 + 网名标签，不占中间横轨
        if label_global_nets and (role in GLOBAL_LABEL_ROLES or len(active_pins) >= 5):
            for (dn, pin) in active_pins:
                dev = dev_by_name[dn]
                if dev.type == "BLOCK":
                    dx = 0.0
                elif pin == "G":
                    dx = -20.0
                elif pin in ("D", "S"):
                    dx = 20.0
                else:
                    dx = 0.0
                add_pin_label(dn, pin, net, dx=dx)
            if len(pins) == 1:
                warns.append(f"网络 {net} 只有 1 个引脚（悬空）")
            continue

        T = track_y
        track_y += TRACK_DY
        xs: list[float] = []
        for (dn, pin) in active_pins:
            px, py = pin_xy[(dn, pin)]
            if abs(py - T) < 1e-6:
                xs.append(px)
                continue
            if pin == "D" and T > py:
                # 上侧引脚往下走会穿过器件本体，先横向让开
                vx = make_stub(px, py, T, [60, -60, 70, -70, 50, -50, 80])
            elif pin == "G":
                vx = make_stub(px, py, T, [-30, -40, -50, 30, 40, 0, -60])
            elif pin == "B":
                vx = make_stub(px, py, T, [30, 40, 50, -30, -40, 0, 60])
            else:
                vx = make_stub(px, py, T, [0, 60, -60, 70, -70, 50])
            xs.append(vx)
        if not xs:
            continue
        add_wire([[min(xs), T], [max(xs), T]])
        ops.append({"op": "add_label", "text": labels.get(net, net), "x": min(xs), "y": T})
        if len(pins) == 1:
            warns.append(f"网络 {net} 只有 1 个引脚（悬空）")

    for p in flat.ports:
        if supply_y(p) is None and p not in flat.nets:
            warns.append(f"端口 {p} 没有连接到任何器件")
    return ops, warns
