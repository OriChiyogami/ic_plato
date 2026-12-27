"""电路文档模型（权威数据结构）。

关键约定：
- 器件/导线/标签都有稳定 ID，布局坐标与电气含义分离存储。
- 器件不直接记录"引脚连到哪个网"：连接性由几何推导（见 connectivity.py），
  这样移动/旋转器件不会留下过期的手工连接表。
- 网表永远由本结构生成，不维护第二份仿真电路。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from . import symbols, units

DeviceType = Literal["R", "C", "L", "V", "I", "E", "NMOS", "PMOS", "GND", "BLOCK", "BUSTAP", "K"]


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def bus_tap_pins(count: int) -> list[tuple[str, float, float, str]]:
    """束线器引脚：左侧 count 根单线，右侧 1 根总线端口。"""
    n = max(1, min(128, int(count)))
    top = -(n - 1) * 10.0
    pins = [(f"b{k}", -50.0, top + k * 20.0, "left") for k in range(n)]
    pins.append(("bus", 50.0, 0.0, "right"))
    return pins


def bus_tap_shapes(count: int, bus: str) -> list[dict[str, Any]]:
    n = max(1, min(128, int(count)))
    top = -(n - 1) * 10.0 - 12.0
    bottom = (n - 1) * 10.0 + 12.0
    shapes: list[dict[str, Any]] = [
        {"k": "poly", "pts": [[-40, top], [40, -12], [40, 12], [-40, bottom]],
         "w": 2.0, "fill": "#eef2ff"},
    ]
    for k in range(n):
        y = -(n - 1) * 10.0 + k * 20.0
        shapes.append({"k": "line", "pts": [[-50, y], [-40, y]], "w": 1.6})
    shapes.append({"k": "line", "pts": [[40, 0], [50, 0]], "w": 5.0})
    shapes.append({"k": "text", "x": -34, "y": 4, "s": bus, "size": 10, "anchor": "start"})
    return shapes


def parse_tap_groups(text: str) -> list[dict[str, Any]]:
    """解析束线器一侧的分组：Q[1:3]; Q[4:6]; Q[7]"""
    out: list[dict[str, Any]] = []
    for raw in re.split(r"[;\n]+", str(text or "")):
        token = raw.strip()
        if not token:
            continue
        m = re.match(r"^(.+?)\[(\d+):(\d+)\]$", token)
        if m:
            base, a, b = m.group(1), int(m.group(2)), int(m.group(3))
            lo, hi = min(a, b), max(a, b)
            members = [f"{base}[{i}]" for i in range(lo, hi + 1)]
            out.append({"label": token, "name": base, "members": members})
        else:
            out.append({"label": token, "name": token.split("[", 1)[0],
                        "members": [token]})
    return out


def _tap_group_geometry(groups: list[dict[str, Any]], side: str) -> tuple[list[tuple], list[dict], float]:
    pins: list[tuple] = []
    shapes: list[dict[str, Any]] = []
    if not groups:
        return pins, shapes, 0.0
    step = 20.0
    height = max(40.0, step * len(groups) + 20.0)
    top = -height / 2
    x = -50.0 if side == "left" else 50.0
    inner = -40.0 if side == "left" else 40.0
    for i, g in enumerate(groups):
        y = top + 10 + i * step
        pname = f"{'L' if side == 'left' else 'R'}{i}"
        pins.append((pname, x, y, side))
        shapes.append({"k": "line", "pts": [[inner, y], [x, y]], "w": 2.2 if len(g["members"]) > 1 else 1.6})
        shapes.append({"k": "text", "x": -34 if side == "left" else 34,
                       "y": y - 4, "s": g["label"], "size": 8,
                       "anchor": "start" if side == "left" else "end"})
        if len(g["members"]) > 1:
            shapes.append({"k": "line", "pts": [[inner, y - 7], [inner, y + 7]], "w": 5.0})
    return pins, shapes, height


def tap_group_pins_and_shapes(left: list[dict], right: list[dict]) -> tuple[list[tuple], list[dict]]:
    lp, ls, lh = _tap_group_geometry(left, "left")
    rp, rs, rh = _tap_group_geometry(right, "right")
    height = max(lh, rh, 60.0)
    shapes: list[dict[str, Any]] = [
        {"k": "rect", "x": -40, "y": -height / 2, "w": 80, "h": height,
         "w_line": 2, "fill": "#eef2ff"},
    ]
    shapes.extend(ls)
    shapes.extend(rs)
    return lp + rp, shapes


class Layout(BaseModel):
    x: float = 0.0
    y: float = 0.0
    rot: int = 0
    mirror: bool = False

    @field_validator("rot")
    @classmethod
    def _rot(cls, v: int) -> int:
        v = int(v) % 360
        if v % 90:
            raise ValueError("旋转角必须是 90 的整数倍")
        return v


class ModelRef(BaseModel):
    """指向工艺库中的 .model 卡（只引用，不复制、不修改模型参数）。"""

    library_id: str
    model: str
    entry_id: str | None = None


class Device(BaseModel):
    id: str
    type: DeviceType
    name: str
    params: dict[str, str] = Field(default_factory=dict)
    model: ModelRef | None = None
    layout: Layout = Field(default_factory=Layout)
    locked: bool = False
    comment: str = ""
    spice_nodes: dict[str, str] = Field(default_factory=dict)
    source_expr: str | None = None
    raw_spice: str | None = None

    # ---- 阵列成员元数据（不属于电气本身）----
    array_index: int | None = None                  # 在规则里的原始 i；脱离后为 None
    array_offsets: dict[str, str] = Field(default_factory=dict)  # 自身偏移：参数名 -> 带单位数值

    # ---- 模块实例（type == "BLOCK"）----
    block_module: str | None = None                  # 模块 id
    block_name: str | None = None                    # 模块名（也是 .subckt 名）
    block_pins: list[dict[str, Any]] = Field(default_factory=list)     # {name,x,y,side}
    block_shapes: list[dict[str, Any]] = Field(default_factory=list)   # 与 symbols 相同的图元
    block_subckt: str | None = None                  # 本模块的 .subckt 文本
    block_dependencies: list[str] = Field(default_factory=list)  # 嵌套子模块定义
    block_libs: list[str] = Field(default_factory=list)   # 模块内部用到的模型库
    block_source_project_id: str | None = None
    block_source_worktree_id: str | None = None
    block_source_version: int | None = None
    block_source_hash: str | None = None

    @property
    def symbol(self) -> dict[str, Any]:
        if self.type == "BLOCK":
            return {"pins": [(p["name"], p.get("x", 0), p.get("y", 0), p.get("side", "left"))
                             for p in self.block_pins],
                    "shapes": self.block_shapes, "params": {}, "primary": None,
                    "spice_prefix": "X", "terminals": len(self.block_pins)}
        if self.type == "BUSTAP":
            if self.tap_groups:
                pins, shapes = tap_group_pins_and_shapes(
                    self.tap_groups["left"], self.tap_groups["right"])
                return {"pins": [(p[0], p[1], p[2], p[3]) for p in pins],
                        "shapes": shapes, "params": {}, "primary": "bundle",
                        "spice_prefix": None, "terminals": len(pins)}
            pins = bus_tap_pins(self.bundle_count)
            return {"pins": [(p[0], p[1], p[2], p[3]) for p in pins],
                    "shapes": bus_tap_shapes(self.bundle_count, self.bundle_name),
                    "params": {}, "primary": "bundle", "spice_prefix": None,
                    "terminals": len(pins)}
        if self.type == "K":
            return {**symbols.SYMBOLS["K"], "pins": [], "shapes": symbols.SYMBOLS["K"]["shapes"]}
        return symbols.SYMBOLS[self.type]

    @property
    def tap_groups(self) -> dict[str, list[dict[str, Any]]] | None:
        if self.type != "BUSTAP":
            return None
        if "left_groups" not in self.params and "right_groups" not in self.params:
            return None
        left = parse_tap_groups(str(self.params.get("left_groups") or ""))
        right = parse_tap_groups(str(self.params.get("right_groups") or ""))
        if not left and not right:
            return None
        return {"left": left, "right": right}

    @property
    def tap_group_pins(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        groups = self.tap_groups
        if not groups:
            return out
        for side, key in (("left", "L"), ("right", "R")):
            for i, g in enumerate(groups.get(side) or []):
                out[f"{key}{i}"] = g
        return out

    @property
    def bundle_members(self) -> list[str]:
        groups = self.tap_groups
        if groups:
            out: list[str] = []
            for g in groups["left"] + groups["right"]:
                for m in g["members"]:
                    if m not in out:
                        out.append(m)
            return out[:256]
        raw = str(self.params.get("members") or "").strip()
        if raw:
            parts = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
            if parts:
                return parts[:128]
        name = self.bundle_name
        start = 0
        try:
            start = int(float(self.params.get("start", "0") or 0))
        except (TypeError, ValueError):
            pass
        try:
            count = max(1, min(128, int(float(self.params.get("count", "4") or 4))))
        except (TypeError, ValueError):
            count = 4
        return [f"{name}[{start + k}]" for k in range(count)]

    @property
    def bundle_count(self) -> int:
        return len(self.bundle_members)

    @property
    def bundle_name(self) -> str:
        return str(self.params.get("bundle") or self.params.get("bus") or "Q").strip() or "Q"

    def bundle_member_name(self, index: int) -> str:
        members = self.bundle_members
        if 0 <= index < len(members):
            return members[index]
        return f"{self.bundle_name}[{index}]"

    def pin_positions(self) -> dict[str, tuple[float, float]]:
        if self.type == "K":
            return {}
        if self.type == "BLOCK":
            out = {}
            for p in self.block_pins:
                out[p["name"]] = symbols.transform_point(
                    float(p.get("x", 0)), float(p.get("y", 0)),
                    self.layout.x, self.layout.y, self.layout.rot, self.layout.mirror)
            return out
        if self.type == "BUSTAP":
            out = {}
            if self.tap_groups:
                for p in self.symbol["pins"]:
                    name, px, py = p[0], p[1], p[2]
                    out[name] = symbols.transform_point(
                        px, py, self.layout.x, self.layout.y,
                        self.layout.rot, self.layout.mirror)
                return out
            for name, px, py, _side in bus_tap_pins(self.bundle_count):
                out[name] = symbols.transform_point(
                    px, py, self.layout.x, self.layout.y, self.layout.rot, self.layout.mirror)
            return out
        return symbols.pin_positions(self.type, self.layout.model_dump())

    def spice_node_order(self) -> list[str]:
        return [p[0] for p in self.symbol["pins"]]

    def pin_directions(self) -> dict[str, tuple[float, float]]:
        if self.type not in ("BLOCK", "BUSTAP"):
            return symbols.pin_dirs(self.type, self.layout.model_dump())
        sides = {"left": (-1., 0.), "right": (1., 0.), "top": (0., -1.), "bottom": (0., 1.)}
        pins = ((p["name"], p.get("side", "left")) for p in self.block_pins) if self.type == "BLOCK" else (
            (pin[0], pin[3]) for pin in self.symbol["pins"])
        return {name: symbols.rotate_vec(*sides.get(side, sides["left"]), self.layout.rot, self.layout.mirror)
                for name, side in pins}


class Wire(BaseModel):
    id: str
    points: list[list[float]]
    width: float = 2.0
    open_ends: tuple[bool, bool] | None = None

    @field_validator("points")
    @classmethod
    def _min_points(cls, v: list[list[float]]) -> list[list[float]]:
        if len(v) < 2:
            raise ValueError("导线至少需要两个点")
        return v


class Label(BaseModel):
    """网名标签。可直接钉在器件引脚上，器件移动时标签跟随。"""

    id: str
    text: str
    x: float
    y: float
    rot: int = 0
    kind: Literal["net", "bus"] = "net"
    anchor_device_id: str | None = None
    anchor_pin: str | None = None

    def resolved_xy(self, doc: "CircuitDoc") -> tuple[float, float]:
        if self.anchor_device_id and self.anchor_pin:
            dev = doc.device(self.anchor_device_id)
            if dev:
                pos = dev.pin_positions().get(self.anchor_pin)
                if pos:
                    return pos
        return self.x, self.y


class SimSettings(BaseModel):
    analysis: Literal["op", "tran", "ac", "dc", "noise", "xf"] = "tran"
    tran_step: str = "1p"
    tran_stop: str = "2n"
    tran_start: str = "0"
    tran_max_step: str | None = None   # tran 的第四个参数 tmax，限制内部最大步长
    pre_control: list[str] = Field(default_factory=list)  # 分析前命令：set/save/option
    num_threads: int | None = None     # ngspice set num_threads
    ac_dec: int = 10
    ac_fstart: str = "1"
    ac_fstop: str = "10G"
    dc_source: str = "V1"
    dc_start: str = "0"
    dc_stop: str = "1.2"
    dc_step: str = "0.01"
    noise_output: str = "v(out)"
    noise_input: str = "V1"
    noise_points: int = 1
    xf_output: str = "v(out)"
    xf_input: str = "V1"
    pz_output_p: str = ""
    pz_output_n: str = ""
    temperature: float = 27.0
    corner: str | None = None
    extra_options: str = "reltol=1e-5 abstol=1e-12 vntol=1e-7"
    measures: list[str] = Field(default_factory=list)      # 自定义 .meas 语句
    extra_control: list[str] = Field(default_factory=list)  # 追加到 .control 的命令
    extra_analyses: list[str] = Field(default_factory=list)  # 追加分析行（AI 可直接写）
    extra_vectors: list[dict[str, str]] = Field(default_factory=list)  # 自定义采集向量

    def analyses(self) -> list[str]:
        if self.analysis == "op":
            lines = ["op"]
        elif self.analysis == "tran":
            tail = f" {self.tran_max_step}" if self.tran_max_step else ""
            lines = [f"tran {self.tran_step} {self.tran_stop} {self.tran_start}{tail}"]
        elif self.analysis == "ac":
            lines = [f"ac dec {self.ac_dec} {self.ac_fstart} {self.ac_fstop}"]
        elif self.analysis == "dc":
            lines = [f"dc {self.dc_source} {self.dc_start} {self.dc_stop} {self.dc_step}"]
        elif self.analysis == "noise":
            lines = [f"noise {self.noise_output} {self.noise_input} {self.noise_points}"]
        elif self.analysis == "xf":
            lines = [f"tf {self.xf_output} {self.xf_input}"]
        else:
            lines = ["op"]
        lines += [x.strip() for x in self.extra_analyses if x.strip()]
        return lines


class ArrayRule(BaseModel):
    """规则阵列：第 i 个成员的参数由表达式求值（i 从 0 开始）。

    param_exprs 例：{"w": "(1+i)*1u", "l": "30n"}。
    没有写进 param_exprs 的参数视为全组统一值。
    """

    count: int = 2
    pitch_x: float = 120.0
    pitch_y: float = 0.0
    name_pattern: str = "{base}_{i}"
    param_exprs: dict[str, str] = Field(default_factory=dict)


class DeviceArray(BaseModel):
    id: str
    name: str
    base_device_id: str = ""
    base_name: str = ""          # 命名模板的 {base}，脱离基准后仍保留
    device_ids: list[str] = Field(default_factory=list)
    collapsed: bool = False
    rule: ArrayRule = Field(default_factory=ArrayRule)


class Bundle(BaseModel):
    """线束（wire bundle）：n 根彼此独立的线并排走的视觉归并。

    粗线本身不是电气节点，也不产生任何连接；每根成员线仍是独立网络。
    两端通过“分线器”按成员名拆出/合入，成员名相同的端点属于同一根线。
    """

    id: str
    name: str = "Q"
    members: list[str] = Field(default_factory=list)   # ["Q[0]", "Q[1]", ...]
    points: list[list[float]]
    width: float = 5.0
    origin: str = "user"   # user / auto / block-port；自动线束可被显式清理

    @field_validator("points")
    @classmethod
    def _bundle_points(cls, v: list[list[float]]) -> list[list[float]]:
        if len(v) < 2:
            raise ValueError("线束至少需要两个点")
        return v


class Probe(BaseModel):
    """仿真探针：点导线测节点电压，点器件引脚测该支路电流。"""

    id: str
    kind: Literal["voltage", "current"] = "voltage"
    expr: str = ""
    label: str = ""
    target: dict[str, Any] = Field(default_factory=dict)
    color: str = "#dc2626"


class LayoutGroup(BaseModel):
    id: str
    device_ids: list[str]  # First member is the pivot, including after a reload.


class CircuitDoc(BaseModel):
    schema_version: int = 2
    name: str = "untitled"
    devices: list[Device] = Field(default_factory=list)
    wires: list[Wire] = Field(default_factory=list)
    labels: list[Label] = Field(default_factory=list)
    arrays: list[DeviceArray] = Field(default_factory=list)
    layout_groups: list[LayoutGroup] = Field(default_factory=list)
    bundles: list[Bundle] = Field(default_factory=list)
    probes: list[Probe] = Field(default_factory=list)
    notes: str = ""
    sim: SimSettings = Field(default_factory=SimSettings)
    raw_spice: str = ""
    raw_spice_sha256: str = ""
    spice_import: dict[str, Any] | None = None
    anonymous_names: dict[str, str] | None = None  # stable SPICE names, not electrical aliases

    # ---- 查询辅助 ----
    def device(self, dev_id: str) -> Device | None:
        return next((d for d in self.devices if d.id == dev_id), None)

    def wire(self, wire_id: str) -> Wire | None:
        return next((w for w in self.wires if w.id == wire_id), None)

    def label(self, label_id: str) -> Label | None:
        return next((l for l in self.labels if l.id == label_id), None)

    def device_by_name(self, name: str) -> Device | None:
        low = name.lower()
        return next((d for d in self.devices if d.name.lower() == low), None)

    def array_of(self, device_id: str) -> DeviceArray | None:
        return next((a for a in self.arrays if device_id in a.device_ids), None)

    def layout_group_of(self, device_id: str) -> LayoutGroup | None:
        return next((g for g in self.layout_groups if device_id in g.device_ids), None)

    def bundle(self, bundle_id: str) -> Bundle | None:
        return next((b for b in self.bundles if b.id == bundle_id), None)

    # ---- 快照/版本 ----
    def canonical_json(self) -> str:
        """规范化 JSON：用于计算内容哈希（布局不影响仿真，但计入版本）。"""
        return json.dumps(
            self.model_dump(mode="json", exclude_none=True,
                            exclude=None if self.layout_groups else {"layout_groups"}),
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        )

    def content_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    def electrical_hash(self) -> str:
        """只含电气信息的哈希（忽略布局），用于判断"仿真结果是否仍然适用"。"""
        devices = []
        for d in self.devices:
            item = {
                "id": d.id, "type": d.type, "name": d.name,
                "params": d.params,
                "model": d.model.model_dump() if d.model else None,
            }
            if (d.source_expr is not None or d.raw_spice is not None or d.spice_nodes
                    or d.type == "BLOCK"):
                item.update({
                    "source_expr": d.source_expr,
                    "raw_spice": d.raw_spice,
                    "spice_nodes": d.spice_nodes,
                    "block_name": d.block_name,
                    "block_pins": d.block_pins,
                    "block_subckt": d.block_subckt,
                    "block_dependencies": d.block_dependencies,
                    "block_libs": d.block_libs,
                })
            devices.append(item)
        payload = {
            "devices": sorted(devices, key=lambda x: x["id"]),
            "wires": sorted(
                [[[round(p[0], 3), round(p[1], 3)] for p in w.points] for w in self.wires if not self.raw_spice]
            ),
            "labels": sorted([
                [l.text, round(l.resolved_xy(self)[0], 3), round(l.resolved_xy(self)[1], 3)]
                for l in self.labels if not self.raw_spice
            ]),
            "raw_spice_sha256": self.raw_spice_sha256,
            "spice_import": self.spice_import,
        }
        if self.anonymous_names:
            payload["anonymous_names"] = self.anonymous_names
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()


# ---------------------------------------------------------------------------
# 派生视图（供 API 返回，前端/AI 只读）
# ---------------------------------------------------------------------------

class PinRef(BaseModel):
    device_id: str
    device_name: str
    pin: str
    x: float
    y: float


class NetInfo(BaseModel):
    id: str
    name: str
    spice_name: str
    is_ground: bool = False
    pins: list[PinRef] = Field(default_factory=list)
    wire_ids: list[str] = Field(default_factory=list)
    label_ids: list[str] = Field(default_factory=list)


class Diagnostic(BaseModel):
    level: Literal["error", "warning", "info"]
    code: str
    message: str
    device_id: str | None = None
    wire_id: str | None = None
    net_id: str | None = None
    label_id: str | None = None
    point: tuple[float, float] | None = None


class CircuitView(BaseModel):
    doc: CircuitDoc
    nets: list[NetInfo]
    pin_net: dict[str, str] = Field(default_factory=dict)  # "devid:pin" -> net id
    pin_island: dict[str, str] = Field(default_factory=dict)  # before name-based unions
    wire_island: dict[str, str] = Field(default_factory=dict, exclude=True)
    label_island: dict[str, str] = Field(default_factory=dict, exclude=True)
    junctions: list[list[float]] = Field(default_factory=list)
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    has_errors: bool = False
