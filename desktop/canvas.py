"""原理图画布（Qt 立即模式绘制 + 交互）。

坐标约定：
- `self.ox/oy/k` 是 view transform；
- painter 在 `_draw_*` 中被 translate/scale 后，绘制必须使用**世界坐标**；
- 屏幕坐标函数 `to_screen` 只能用于未 transform 的 overlay 绘制；
- 拖拽预览读取 MoveScene 的派生视图，松手后提交同一移动命令。

已知重构点：renderer / hit-test / interaction / clipboard 应拆分。
"""
from __future__ import annotations

import math
import time
from typing import Any, Callable

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor, QCursor, QFont, QPainter, QPen, QPolygonF,
)
from PySide6.QtWidgets import QDialog, QInputDialog, QMenu, QWidget

from .core import Workspace, pin_positions
from .drag import DragGesture
from .editor_tools import TOOLS
from .display import edge_targets, labels_visible, segment_rect_interval
from .name_ui import LabelNameDialog, format_name_template, is_template
from .pin_labels import PinText
from app.connectivity import SegmentIndex, point_key
from app.keepout import (
    device_envelope, inside_keepout, keepout_local, keepout_rect, obstacles, path_clear, route_points, route_segment,
)
from app.signal_names import signal_role
from app.wire_cleanup import trim_tee_tails

GRID = 10.0
COL_BG = QColor("#fafcfb")
COL_GRID = QColor("#d1dcd9")
COL_GRID2 = QColor("#a9bdb6")
COL_WIRE = QColor("#1d4ed8")
COL_SEL = QColor("#f59e0b")
COL_SYM = QColor("#111827")
COL_TEXT = QColor("#1f2937")
COL_MUTED = QColor("#6b7280")
COL_OP = QColor("#b91c1c")
COL_OP2 = QColor("#0f766e")
COL_OK = QColor("#059669")
COL_ERR = QColor("#dc2626")
COL_WARN = QColor("#d97706")
COL_BUNDLE = QColor("#7c3aed")
COL_PROBE_V = QColor("#dc2626")
COL_PROBE_I = QColor("#0891b2")
COL_KEEPOUT = QColor("#fca5a5")
COL_BOX = QColor("#2563eb")
PIN_COLORS = {role: QColor(color) for role, color in (
    ("power", "#be123c"), ("ground", "#0f766e"), ("clock", "#6d28d9"),
    ("control", "#a16207"), ("bus", "#0369a1"),
)}
BUNDLE_COLORS = [QColor(x) for x in (
    "#7c3aed", "#0891b2", "#c026d3", "#0d9488", "#ea580c",
    "#4f46e5", "#be123c", "#65a30d", "#9333ea", "#0284c7",
)]


def bundle_color(name: str) -> QColor:
    h = 0
    for ch in str(name or "Q"):
        h = (h * 131 + ord(ch)) & 0xFFFFFFFF
    return BUNDLE_COLORS[h % len(BUNDLE_COLORS)]

BODY = {
    "R": (20, 36), "C": (20, 36), "L": (20, 36), "V": (20, 36), "I": (20, 36),
    "NMOS": (46, 46), "PMOS": (46, 46), "GND": (20, 30), "BUSTAP": (60, 30),
}
HALF_W = {"R": 10, "C": 17, "L": 10, "V": 17, "I": 17, "NMOS": 8, "PMOS": 8,
          "GND": 15, "BUSTAP": 40}
# 不可走线区域（局部坐标半宽/半高）；引脚一定在这块区域之外。
KEEPOUT = {
    "R": (11, 21), "C": (17, 9), "L": (11, 19), "V": (16, 16), "I": (16, 16),
    "NMOS": (9, 21), "PMOS": (11, 21), "GND": (15, 25),
}


def snap(v: float, g: float = GRID) -> float:
    return round(v / g) * g


def fmt_si(v: float | None, unit: str = "", digits: int = 4) -> str:
    if v is None or not math.isfinite(v):
        return "—"
    a = abs(v)
    if a == 0:
        return f"0 {unit}".strip()
    for mul, pre in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"),
                     (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if a >= mul * 0.9999:
            return f"{v / mul:.{digits}g} {pre}{unit}".strip()
    return f"{v:.3e} {unit}".strip()


def _pen(color: QColor, width: float) -> QPen:
    p = QPen(color, width)
    p.setCosmetic(True)
    p.setCapStyle(Qt.RoundCap)
    p.setJoinStyle(Qt.RoundJoin)
    return p


class SchematicCanvas(QWidget):
    selectionChanged = Signal(object)
    message = Signal(str)
    requestApply = Signal(list, str)     # ops, note  -> 主窗口统一提交
    openBlock = Signal(str)              # 下钻到封装电路
    editBlockSymbol = Signal(str)
    bundleRequested = Signal(object)     # 线束折点 -> 主窗口弹名称/成员对话框
    modeRequested = Signal(str)          # 键盘切换模式 -> 主窗口同步按钮
    arrayDetachRequested = Signal(str)   # 右键“脱离阵列” -> 主窗口询问序号策略
    propertiesRequested = Signal()       # 右键“属性” -> 切换到属性页
    relinkRequested = Signal(str)        # 右键“重新链接模块” -> 选模块文件
    tapRequested = Signal(float, float)  # 放置束线器前配置两端分组
    arrangeSelectionRequested = Signal()

    def __init__(self, ws: Workspace, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.k = 1.0
        self.ox = 0.0
        self.oy = 0.0
        self.motion_enabled = True
        self._camera = QVariantAnimation(self)
        self._camera.setDuration(145)
        self._camera.setEasingCurve(QEasingCurve.OutCubic)
        self._camera.setStartValue(0.0)
        self._camera.setEndValue(1.0)
        self._camera.valueChanged.connect(self._camera_frame)
        self._camera_start = self._camera_end = (self.k, self.ox, self.oy)
        self.tool: dict[str, Any] = {"kind": "select"}
        self.selection: dict[str, str] | None = None
        self.multi_selection: set[str] = set()   # 所有类型选中的 id
        self.op: dict[str, Any] | None = None
        self.show_op = True
        self.wire_pts: list[list[float]] = []
        self.cursor_world: QPointF | None = None
        self.hover_pin: tuple[float, float] | None = None
        self._drag: DragGesture | None = None
        self._pan: dict[str, float] | None = None
        self._box: dict[str, Any] | None = None
        self.bundle_pts: list[list[float]] = []
        self.hover_wire_point: tuple[float, float] | None = None
        self.hover_bundle = None
        self._flash: dict[str, Any] | None = None
        self._obs_cache: tuple[int, list] | None = None
        self._clipboard: dict[str, Any] | None = None
        self._block_clipboard: dict[str, Any] | None = None
        self._paste_count = 0
        self.bundle_default: dict[str, Any] | None = None
        self._label_template: str | None = None
        self._label_index = 0
        self.highlight_net_id: str | None = None
        self._highlight_origin: QPointF | None = None
        self._wire_net_id: str | None = None
        self._net_text = []
        self.show_pin_nets = True
        self._collapsed_blocks: set[str] = set()
        self._bundle_touched: set[str] = set()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(QCursor(Qt.ArrowCursor))
        self.read_only = False                          # 对比视图里只读
        self._override: tuple[Any, Any] | None = None   # (doc, view) 用于对比查看
        self.highlight: dict[str, set[str]] = {}        # {"added": {...}, "removed": {...}, "changed": {...}}
        self._auto_fit = True     # 用户手动缩放/平移前，窗口尺寸变化时保持自适应
        self.fit_device_ids = None  # When comparing a local layout, frame just those devices.
        self._font = QFont("Microsoft YaHei UI", 8)
        self._font_small = QFont("Microsoft YaHei UI", 7)
        self.label_threshold = 0.62

    # ---------------- 数据 ----------------
    def refresh(self) -> None:
        self._drag = None
        self._obs_cache = None
        touched = getattr(self, "_bundle_touched", set())
        for d in self.doc.devices:
            if (d.type == "BLOCK" and d.id not in touched
                    and any(q.get("bundle") for q in d.block_pins)):
                self._collapsed_blocks.add(d.id)
        self.update()

    @property
    def doc(self):
        if self._drag:
            return self._drag.preview.doc
        return self._override[0] if self._override else self.ws.doc

    @property
    def view(self):
        if self._drag:
            return self._drag.preview
        return self._override[1] if self._override else self.ws.view()

    def set_override(self, doc=None, view=None,
                     highlight: dict[str, set[str]] | None = None) -> None:
        """让画布显示另一份电路（例如 AI 提案），并给差异上色。"""
        self._drag = None
        self._override = (doc, view) if doc is not None else None
        self.highlight = highlight or {}
        self._auto_fit = True
        self.fit()
        self.update()

    def set_highlight_net(self, net_id: str | None, origin: QPointF | None = None) -> None:
        self.highlight_net_id = net_id
        self._highlight_origin = origin
        self.update()

    def _highlight_net(self):
        nid = self._wire_net_id or self.highlight_net_id
        if not nid:
            return None
        return next((n for n in self.view.nets if n.id == nid), None)

    def _hl(self, item_id: str) -> str | None:
        for k in ("added", "removed", "changed"):
            if item_id in self.highlight.get(k, set()):
                return k
        return None

    def set_tool(self, tool: dict[str, Any]) -> None:
        self._drag = None
        self._label_template = None
        self.bundle_default = None
        self.tool = tool
        self.wire_pts = []
        self._wire_net_id = None
        self.bundle_pts = []
        self.hover_pin = None
        self.hover_wire_point = None
        self._box = None
        self.setCursor(QCursor(Qt.CrossCursor if tool["kind"] != "select" else Qt.ArrowCursor))
        self.update()

    def set_selection(self, sel: dict[str, str] | None, *, additive: bool = False) -> None:
        self.selection = sel
        if sel is None:
            if not additive:
                self.multi_selection.clear()
        elif additive:
            if sel["id"] in self.multi_selection:
                self.multi_selection.discard(sel["id"])
                if self.selection and self.selection["id"] == sel["id"]:
                    self.selection = None
            else:
                self.multi_selection.add(sel["id"])
        else:
            self.multi_selection = {sel["id"]}
        if not additive and sel and sel["kind"] in ("wire", "label"):
            attr = sel["kind"] + "_ids"
            self.highlight_net_id = next((n.id for n in self.view.nets if sel["id"] in getattr(n, attr)), None)
            self._highlight_origin = self.cursor_world
        self.selectionChanged.emit(self.selection)
        self.update()

    def select_many(self, ids: set[str]) -> None:
        self.multi_selection = set(ids)
        first = next(iter(ids), None)
        if first:
            self.selection = self._sel_of(first)
        else:
            self.selection = None
        self.selectionChanged.emit(self.selection)
        self.update()

    def _sel_of(self, item_id: str) -> dict[str, str] | None:
        if self.doc.device(item_id):
            return {"kind": "device", "id": item_id}
        if self.doc.wire(item_id):
            return {"kind": "wire", "id": item_id}
        if self.doc.label(item_id):
            return {"kind": "label", "id": item_id}
        if self.doc.bundle(item_id):
            return {"kind": "bundle", "id": item_id}
        if any(a.id == item_id for a in self.doc.arrays):
            return {"kind": "array", "id": item_id}
        if any(p.id == item_id for p in self.doc.probes):
            return {"kind": "probe", "id": item_id}
        return None

    def selected_by_kind(self, kind: str) -> set[str]:
        out = set()
        for item_id in self.multi_selection:
            sel = self._sel_of(item_id)
            if sel and sel["kind"] == kind:
                out.add(item_id)
        if self.selection and self.selection.get("kind") == kind:
            out.add(self.selection["id"])
        return out

    def is_selected(self, item_id: str) -> bool:
        return item_id in self.multi_selection or bool(
            self.selection and self.selection.get("id") == item_id)

    def layout_selection(self):
        ids = self.selected_by_kind("device")
        grouped = {did for group in self.doc.layout_groups for did in group.device_ids}
        blocked = grouped | {did for array in self.doc.arrays for did in array.device_ids}
        blocked.update(d.id for d in self.doc.devices if d.type == "BUSTAP" or (d.locked and not self.doc.raw_spice))
        return bool(ids - blocked), not self.doc.raw_spice and len(ids) >= 2 and ids.isdisjoint(blocked), bool(ids & grouped)

    def set_layout_lock(self, locked: bool) -> None:
        ids = sorted(self.selected_by_kind("device"))
        _, can_lock, can_unlock = self.layout_selection()
        enabled = can_lock if locked else can_unlock
        if enabled:
            self.requestApply.emit([{"op": "lock_layout" if locked else "unlock_layout", "device_ids": ids}],
                                   "锁定相对布局" if locked else "解除相对布局锁定")

    def rotate_selection(self) -> None:
        ids = sorted(did for did in self.selected_by_kind("device")
                     if (dev := self.doc.device(did)) and not dev.locked)
        if ids:
            self.requestApply.emit([{"op": "move_selection", "device_ids": ids, "rotate": 90}], "旋转 90°")

    def array_peers(self) -> set[str]:
        """当前选中的阵列成员对应的其它成员（浅色高亮）。"""
        peers: set[str] = set()
        selected = self.selected_by_kind("device")
        for did in selected:
            array = self.doc.array_of(did)
            if array:
                peers.update(array.device_ids)
        peers -= selected
        return peers

    def set_op(self, op: dict[str, Any] | None, show: bool = True) -> None:
        self.op = op
        self.show_op = show
        self.update()

    # ---------------- 坐标 ----------------
    def to_screen(self, x: float, y: float) -> QPointF:
        return QPointF(self.ox + x * self.k, self.oy + y * self.k)

    def to_world(self, pos: QPointF) -> tuple[float, float]:
        return ((pos.x() - self.ox) / self.k, (pos.y() - self.oy) / self.k)

    def all_pins(self) -> list[tuple[float, float, str, str]]:
        out = []
        hidden = self._hidden_device_ids()
        for d in self.doc.devices:
            if d.id in hidden:
                continue
            for pin, xy in self._pins_of(d).items():
                out.append((xy[0], xy[1], d.id, pin))
        return out

    def nearest_pin(self, wx: float, wy: float, tol_px: float = 11
                    ) -> tuple[float, float, str, str] | None:
        best = None
        bd = tol_px / self.k
        for x, y, did, pin in self.all_pins():
            d = math.hypot(x - wx, y - wy)
            if d < bd:
                bd, best = d, (x, y, pin, did)
        return best

    def _hidden_device_ids(self) -> set[str]:
        hidden: set[str] = set()
        for array in self.doc.arrays:
            if not array.collapsed:
                continue
            hidden.update(array.device_ids)
        return hidden

    def _array_center(self, array) -> tuple[float, float] | None:
        members = [self.doc.device(did) for did in array.device_ids]
        members = [d for d in members if d]
        if not members:
            return None
        return (sum(d.layout.x for d in members) / len(members),
                sum(d.layout.y for d in members) / len(members))

    def _hidden_net_ids(self) -> set[str]:
        hidden: set[str] = set()
        for array in self.doc.arrays:
            if not array.collapsed:
                continue
            members = set(array.device_ids)
            for net in self.view.nets:
                pin_devices = {pin.device_id for pin in net.pins}
                if pin_devices and pin_devices.issubset(members):
                    hidden.add(net.id)
        return hidden

    def _hidden_wire_ids(self) -> set[str]:
        hidden_nets = self._hidden_net_ids()
        return {wire_id for net in self.view.nets if net.id in hidden_nets
                for wire_id in net.wire_ids}

    def _wire_clip_boxes(self) -> dict[str, list[tuple[float, float, float, float]]]:
        boxes: dict[str, list[tuple[float, float, float, float]]] = {}
        for array in self.doc.arrays:
            if not array.collapsed:
                continue
            members = set(array.device_ids)
            bounds = self._array_bounds(array)
            if not bounds:
                continue
            for net in self.view.nets:
                pin_devices = {pin.device_id for pin in net.pins}
                if pin_devices & members and pin_devices - members:
                    for wire_id in net.wire_ids:
                        boxes.setdefault(wire_id, []).append(bounds)
        return boxes

    def _visible_wire_segments(self, wire, hidden_ids: set[str] | None = None,
                               clip_boxes: dict[str, list[tuple[float, float, float, float]]] | None = None
                               ) -> list[tuple[QPointF, QPointF]]:
        if hidden_ids is None:
            hidden_ids = self._hidden_wire_ids()
        if wire.id in hidden_ids:
            return []
        if clip_boxes is None:
            clip_boxes = self._wire_clip_boxes()
        boxes = clip_boxes.get(wire.id, [])
        segments = []
        for a, b in zip(wire.points, wire.points[1:]):
            visible = [(0.0, 1.0)]
            for bounds in boxes:
                cut = segment_rect_interval(a, b, bounds)
                if cut is None:
                    continue
                next_visible = []
                for start, end in visible:
                    if cut[1] <= start or cut[0] >= end:
                        next_visible.append((start, end))
                    else:
                        if cut[0] > start:
                            next_visible.append((start, cut[0]))
                        if cut[1] < end:
                            next_visible.append((cut[1], end))
                visible = next_visible
            dx, dy = b[0] - a[0], b[1] - a[1]
            for start, end in visible:
                if end - start <= 1e-9:
                    continue
                segments.append((QPointF(a[0] + dx * start, a[1] + dy * start),
                                 QPointF(a[0] + dx * end, a[1] + dy * end)))
        return segments

    def _hidden_label_ids(self) -> set[str]:
        hidden_nets = self._hidden_net_ids()
        return {label_id for net in self.view.nets if net.id in hidden_nets
                for label_id in net.label_ids}

    def _array_bounds(self, array) -> tuple[float, float, float, float] | None:
        members = [self.doc.device(did) for did in array.device_ids]
        members = [d for d in members if d]
        if not members:
            return None
        xs, ys = [], []
        for dev in members:
            hw, hh = self._half(dev)
            if dev.layout.rot % 180 == 90:
                hw, hh = hh, hw
            xs.extend([dev.layout.x - hw, dev.layout.x + hw])
            ys.extend([dev.layout.y - hh, dev.layout.y + hh])
            for x, y in self._pins_of(dev).values():
                xs.append(x)
                ys.append(y)
        return min(xs) - 18, min(ys) - 18, max(xs) + 18, max(ys) + 18

    def hit_array(self, wx: float, wy: float):
        for array in reversed(self.doc.arrays):
            if not array.collapsed:
                continue
            center = self._array_center(array)
            if not center:
                continue
            count = len(array.device_ids)
            width = max(84, 7 * len(f"{array.name} ×{count}") + 20)
            if abs(wx - center[0]) <= width / (2 * self.k) and abs(wy - center[1]) <= 20 / self.k:
                return array
        return None

    def hit_device(self, wx: float, wy: float):
        hidden = self._hidden_device_ids()
        for d in reversed(self.doc.devices):
            if d.id in hidden:
                continue
            hw, hh = self._half(d)
            dx, dy = wx - d.layout.x, wy - d.layout.y
            th = math.radians(-d.layout.rot)
            lx = dx * math.cos(th) - dy * math.sin(th)
            ly = dx * math.sin(th) + dy * math.cos(th)
            if d.layout.mirror:
                lx = -lx
            if abs(lx) <= hw + 4 and abs(ly) <= hh + 4:
                return d
            # 名字文字区域
            lxp, lyp = self._label_pos(d)
            if lxp - 4 <= wx <= lxp + max(40, 7 * len(d.name)) and lyp - 10 <= wy <= lyp + 26:
                return d
        return None

    def hit_wire(self, wx: float, wy: float):
        best = None
        bd = 7 / self.k
        hidden_ids = self._hidden_wire_ids()
        clip_boxes = self._wire_clip_boxes()
        for w in self.doc.wires:
            for a, b in self._visible_wire_segments(w, hidden_ids, clip_boxes):
                dx, dy = b.x() - a.x(), b.y() - a.y()
                length2 = dx * dx + dy * dy
                if length2 < 1e-12:
                    continue
                t = max(0.0, min(1.0, ((wx - a.x()) * dx + (wy - a.y()) * dy) / length2))
                distance = math.hypot(wx - (a.x() + t * dx), wy - (a.y() + t * dy))
                if distance < bd:
                    bd, best = distance, w
        return best

    def hit_label(self, wx: float, wy: float):
        for lb in self.doc.labels:
            lx, ly = lb.resolved_xy(self.doc)
            if abs(lx - wx) < 30 / self.k and abs(ly - wy) < 14 / self.k:
                return lb
        return None

    def hit_bundle(self, wx: float, wy: float):
        tol = 8 / self.k
        for bundle in reversed(self.doc.bundles):
            for a, b in zip(bundle.points, bundle.points[1:]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                L2 = dx * dx + dy * dy
                if L2 < 1e-12:
                    continue
                t = max(0.0, min(1.0, ((wx - a[0]) * dx + (wy - a[1]) * dy) / L2))
                if math.hypot(wx - (a[0] + t * dx), wy - (a[1] + t * dy)) <= tol:
                    return bundle
        return None

    def probe_position(self, probe) -> tuple[float, float] | None:
        target = probe.target or {}
        if target.get("x") is not None and target.get("y") is not None:
            return float(target["x"]), float(target["y"])
        if probe.kind == "current" and target.get("device_id"):
            dev = self.doc.device(str(target["device_id"]))
            if dev:
                return dev.pin_positions().get(str(target.get("pin")))
        net = next((n for n in self.view.nets if n.id == target.get("net_id")), None)
        if net:
            if net.pins:
                return net.pins[0].x, net.pins[0].y
            for wire_id in net.wire_ids:
                w = self.doc.wire(wire_id)
                if w:
                    return w.points[0][0], w.points[0][1]
        return None

    def hit_probe(self, wx: float, wy: float):
        for probe in reversed(self.doc.probes):
            pos = self.probe_position(probe)
            if pos and abs(pos[0] - wx) < 10 / self.k and abs(pos[1] - wy) < 10 / self.k:
                return probe
        return None

    def nearest_wire_point(self, wx: float, wy: float, tol_px: float = 12):
        """返回导线上的最近点（用于从导线中间起线/落线，形成 T 结点）。"""
        best = None
        bd = tol_px / self.k
        hidden = self._hidden_wire_ids()
        for w in self.doc.wires:
            if w.id in hidden:
                continue
            for a, b in zip(w.points, w.points[1:]):
                dx, dy = b[0] - a[0], b[1] - a[1]
                L2 = dx * dx + dy * dy
                if L2 < 1e-12:
                    continue
                t = max(0.0, min(1.0, ((wx - a[0]) * dx + (wy - a[1]) * dy) / L2))
                px, py = a[0] + t * dx, a[1] + t * dy
                d = math.hypot(wx - px, wy - py)
                if d < bd:
                    bd, best = d, (px, py, w.id)
        return best

    def nearest_connection(self, wx: float, wy: float, tol_px: float = 11):
        pin = self.nearest_pin(wx, wy, tol_px)
        if pin:
            return pin[0], pin[1], "pin"
        wp = self.nearest_wire_point(wx, wy, tol_px)
        if wp:
            return round(wp[0], 3), round(wp[1], 3), "wire"
        return snap(wx), snap(wy), "grid"

    def _inside_keepout(self, dev, x: float, y: float) -> bool:
        return inside_keepout(dev, x, y)

    def _obstacle_list(self) -> list:
        key = id(self.doc)
        if self._obs_cache and self._obs_cache[0] == key:
            return self._obs_cache[1]
        obs = obstacles(self.doc)
        self._obs_cache = (key, obs)
        return obs

    def _wire_segments(self, exclude: set[str] | None = None) -> list:
        """当前可见导线/线束的平行排斥段。"""
        exclude = exclude or set()
        out = []
        for w in self.doc.wires:
            if w.id in exclude or w.id in self._hidden_wire_ids():
                continue
            for a, b in zip(w.points, w.points[1:]):
                out.append(((float(a[0]), float(a[1])),
                            (float(b[0]), float(b[1])), w.id))
        for b in self.doc.bundles:
            if b.id in exclude:
                continue
            for a, c in zip(b.points, b.points[1:]):
                out.append(((float(a[0]), float(a[1])),
                            (float(c[0]), float(c[1])), b.id))
        return out

    def _route_wire(self, pts: list[list[float]],
                    exclude: set[str] | None = None) -> list[list[float]]:
        if len(pts) < 2:
            return [list(p) for p in pts]
        try:
            return route_points(pts, self._obstacle_list(), clearance=8.0,
                                wire_obs=self._wire_segments(exclude))
        except Exception:  # noqa: BLE001
            return [list(p) for p in pts]

    def path_parallel_conflict(self, pts: list[list[float]],
                               exclude: set[str] | None = None) -> bool:
        return not path_clear(pts, [], 4.0, self._wire_segments(exclude))

    def path_hits_keepout(self, pts: list[list[float]], ignore: set[str] | None = None):
        ignore = ignore or set()
        for dev in self.doc.devices:
            if dev.id in ignore or dev.id in self._hidden_device_ids():
                continue
            for a, b in zip(pts, pts[1:]):
                length = math.hypot(b[0] - a[0], b[1] - a[1])
                steps = max(2, int(length / 6) + 2)
                for k in range(steps + 1):
                    t = k / steps
                    if self._inside_keepout(dev, a[0] + (b[0] - a[0]) * t,
                                            a[1] + (b[1] - a[1]) * t):
                        return dev
        return None

    def item_bbox(self, kind: str, item_id: str):
        if kind == "device":
            dev = self.doc.device(item_id)
            if not dev:
                return None
            xs, ys = [dev.layout.x], [dev.layout.y]
            for x, y in dev.pin_positions().values():
                xs.append(x)
                ys.append(y)
            hw, hh = self._half(dev)
            xs += [dev.layout.x - hw, dev.layout.x + hw]
            ys += [dev.layout.y - hh, dev.layout.y + hh]
            return min(xs), min(ys), max(xs), max(ys)
        if kind == "wire":
            w = self.doc.wire(item_id)
            if not w:
                return None
            return (min(p[0] for p in w.points), min(p[1] for p in w.points),
                    max(p[0] for p in w.points), max(p[1] for p in w.points))
        if kind == "bundle":
            b = self.doc.bundle(item_id)
            if not b:
                return None
            return (min(p[0] for p in b.points), min(p[1] for p in b.points),
                    max(p[0] for p in b.points), max(p[1] for p in b.points))
        if kind == "label":
            lb = self.doc.label(item_id)
            if not lb:
                return None
            x, y = lb.resolved_xy(self.doc)
            return x - 4, y - 4, x + 4, y + 4
        return None

    def items_inside(self, rect: tuple[float, float, float, float]) -> set[str]:
        x0, y0, x1, y1 = rect
        out: set[str] = set()
        hidden_dev = self._hidden_device_ids()
        hidden_wire = self._hidden_wire_ids()
        for d in self.doc.devices:
            if d.id in hidden_dev:
                continue
            bb = self.item_bbox("device", d.id)
            if bb and x0 <= bb[0] and y0 <= bb[1] and x1 >= bb[2] and y1 >= bb[3]:
                out.add(d.id)
        for w in self.doc.wires:
            if w.id in hidden_wire:
                continue
            bb = self.item_bbox("wire", w.id)
            if bb and x0 <= bb[0] and y0 <= bb[1] and x1 >= bb[2] and y1 >= bb[3]:
                out.add(w.id)
        for b in self.doc.bundles:
            bb = self.item_bbox("bundle", b.id)
            if bb and x0 <= bb[0] and y0 <= bb[1] and x1 >= bb[2] and y1 >= bb[3]:
                out.add(b.id)
        for lb in self.doc.labels:
            x, y = lb.resolved_xy(self.doc)
            if x0 <= x <= x1 and y0 <= y <= y1:
                out.add(lb.id)
        return out

    def _pins_of(self, d, x: float | None = None, y: float | None = None):
        from .core import pin_positions as _pp
        from app.symbols import transform_point
        lay = {"x": d.layout.x if x is None else x,
               "y": d.layout.y if y is None else y,
               "rot": d.layout.rot, "mirror": d.layout.mirror}
        if d.type == "BLOCK":
            return {p["name"]: transform_point(float(p.get("x", 0)), float(p.get("y", 0)),
                                               lay["x"], lay["y"], lay["rot"], lay["mirror"])
                    for p in d.block_pins}
        if d.type == "BUSTAP":
            from app.model import bus_tap_pins
            return {name: transform_point(px, py, lay["x"], lay["y"],
                                          lay["rot"], lay["mirror"])
                    for name, px, py, _side in bus_tap_pins(d.bundle_count)}
        return _pp(d.type, lay)

    def _label_pos(self, d, x: float | None = None, y: float | None = None) -> tuple[float, float]:
        if d.type == "BLOCK":
            cx = d.layout.x if x is None else x
            cy = d.layout.y if y is None else y
            _hw, hh = self._half(d)
            return (cx - 3.2 * len(d.name), cy - hh - 10)
        cx = d.layout.x if x is None else x
        cy = d.layout.y if y is None else y
        pos = self._pins_of(d, cx, cy)
        if not pos:
            return (cx + 20, cy - 10)
        # 注意：这里必须用"相对器件中心的偏移"和本体半宽比较，
        # 不能拿绝对坐标跟常量取 max（器件在负坐标时会被钉死在原点附近）
        right = max([px - cx for px, _py in pos.values()] + [HALF_W.get(d.type, 10)])
        top = min(py - cy for _px, py in pos.values())
        if d.type in ("PMOS", "NMOS"):
            # Keep text clear of the bulk return and of horizontal diffusion leads.
            return (cx + right + 16, cy + (12 if pos["G"][1] > cy else top + 14))
        return (cx + right + 10, cy + top + 14)

    # ---------------- 视图 ----------------
    def _camera_frame(self, fraction: float) -> None:
        self.k, self.ox, self.oy = (a + (b - a) * fraction
                                    for a, b in zip(self._camera_start, self._camera_end))
        self.update()

    def _frame_view(self, target, animate):
        self._camera.stop()
        self._camera_start = self.k, self.ox, self.oy
        self._camera_end = target
        if animate and self.motion_enabled and self.isVisible() and self._camera_start != target:
            self._camera.start()
        else:
            self._camera_frame(1.0)

    def zoom_at(self, factor: float, pos: QPointF, *, animate=False) -> None:
        wx, wy = self.to_world(pos)
        base = self._camera_end[0] if animate and self._camera.state() == QVariantAnimation.Running else self.k
        k = max(0.15, min(6.0, base * factor))
        self._frame_view((k, pos.x() - wx*k, pos.y() - wy*k), animate)

    def fit(self, *, animate=False, device_ids=None) -> None:
        ids = self.fit_device_ids if device_ids is None else device_ids
        if ids:
            boxes = [device_envelope(d) for d in self.doc.devices if d.id in ids]
            if boxes:
                self._fit_bounds([x for l, _, r, _b in boxes for x in (l, r)],
                                 [y for _, t, _r, b in boxes for y in (t, b)], animate)
                return
        xs, ys = [], []
        for x, y, _, _ in self.all_pins():
            xs.append(x)
            ys.append(y)
        for array in self.doc.arrays:
            if not array.collapsed:
                continue
            bounds = self._array_bounds(array)
            if bounds:
                xs.extend([bounds[0], bounds[2]])
                ys.extend([bounds[1], bounds[3]])
        hidden_ids = self._hidden_wire_ids()
        clip_boxes = self._wire_clip_boxes()
        for w in self.doc.wires:
            for a, b in self._visible_wire_segments(w, hidden_ids, clip_boxes):
                xs.extend([a.x(), b.x()])
                ys.extend([a.y(), b.y()])
        for bundle in self.doc.bundles:
            for x, y in bundle.points:
                xs.append(x)
                ys.append(y)
        for probe in self.doc.probes:
            pos = self.probe_position(probe)
            if pos:
                xs.append(pos[0])
                ys.append(pos[1])
        if not xs:
            self._frame_view((1.0, self.width() / 2, self.height() / 2), animate)
            return
        self._fit_bounds(xs, ys, animate)

    def _fit_bounds(self, xs, ys, animate) -> None:
        pad = 70
        hpad = 140 if self.read_only else pad
        minx, maxx = min(xs) - hpad, max(xs) + hpad
        miny, maxy = min(ys) - pad, max(ys) + pad
        k = min(self.width() / max(1, maxx - minx), self.height() / max(1, maxy - miny), 2.4)
        self._frame_view((k, self.width() / 2 - (minx + maxx) / 2 * k,
                          self.height() / 2 - (miny + maxy) / 2 * k), animate)

    def focus_diagnostic(self, diag: dict) -> None:
        """点击检查结果：缩放到问题对象并闪烁标注。"""
        bb = None
        sel = None
        did = diag.get("device_id")
        wid = diag.get("wire_id")
        nid = diag.get("net_id")
        lid = diag.get("label_id")
        if did and self.doc.device(did):
            bb = self.item_bbox("device", did)
            sel = {"kind": "device", "id": did}
        elif wid and self.doc.wire(wid):
            xy = diag.get("point")
            if xy:
                x, y = xy
                bb = (x - 5, y - 5, x + 5, y + 5)
            else:
                bb = self.item_bbox("wire", wid)
            sel = {"kind": "wire", "id": wid}
        elif lid and self.doc.label(lid):
            bb = self.item_bbox("label", lid)
            sel = {"kind": "label", "id": lid}
        elif nid:
            net = next((n for n in self.view.nets if n.id == nid), None)
            if net:
                xs = [p.x for p in net.pins]
                ys = [p.y for p in net.pins]
                for w in self.doc.wires:
                    if w.id in net.wire_ids:
                        xs.extend(p[0] for p in w.points)
                        ys.extend(p[1] for p in w.points)
                if xs:
                    bb = (min(xs), min(ys), max(xs), max(ys))
        if not bb:
            self.message.emit("这个问题没有可定位的器件/导线")
            return
        pad = 90
        bw = max(40.0, bb[2] - bb[0]) + 2 * pad
        bh = max(40.0, bb[3] - bb[1]) + 2 * pad
        k = min(self.width() / bw, self.height() / bh, 3.0)
        self.k = max(0.2, k)
        cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
        self.ox = self.width() / 2 - cx * self.k
        self.oy = self.height() / 2 - cy * self.k
        self._auto_fit = False
        if sel:
            self.set_selection(sel)
        self._flash = {"bbox": bb, "until": time.monotonic() + 2.4,
                       "message": diag.get("message", "")}
        QTimer.singleShot(2500, self._clear_flash)
        self.update()

    def _clear_flash(self) -> None:
        self._flash = None
        self.update()
        self.update()

    # ---------------- 绘制 ----------------
    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), COL_BG)
        self._draw_grid(p)
        text_layout = PinText(QRectF(self.rect()))

        p.save()
        p.translate(self.ox, self.oy)
        p.scale(self.k, self.k)
        self._draw_layout_groups(p)
        self._draw_keepouts(p)
        self._draw_bundles(p)
        self._draw_wires(p, text_layout)
        self._draw_devices(p)
        self._draw_preview(p)
        p.restore()

        self._draw_net_highlight(p, text_layout)
        self._draw_junctions(p)
        self._draw_device_text(p, text_layout)
        self._draw_connection_text(p, text_layout)
        self._draw_probes(p)
        self._draw_selection_box(p)
        self._draw_flash(p)
        self._draw_op(p)
        self._draw_hud(p)

    def _draw_grid(self, p: QPainter) -> None:
        step = GRID
        while step * self.k < 9:
            step *= 5
        space = step * self.k
        points = []
        majors = []
        for ix in range(math.ceil(-self.ox / space), math.ceil((self.width() - self.ox) / space)):
            for iy in range(math.ceil(-self.oy / space), math.ceil((self.height() - self.oy) / space)):
                group = majors if ix % 5 == 0 and iy % 5 == 0 else points
                group.append(QPointF(self.ox + ix * space, self.oy + iy * space))
        p.setPen(_pen(COL_GRID, 1.4))
        p.drawPoints(QPolygonF(points))
        p.setPen(_pen(COL_GRID2, 2.1))
        p.drawPoints(QPolygonF(majors))

    def _draw_keepouts(self, p: QPainter) -> None:
        if self.tool["kind"] not in ("wire", "bundle"):
            return
        pen = _pen(COL_KEEPOUT, 1)
        pen.setStyle(Qt.DotLine)
        p.setPen(pen)
        p.setBrush(QColor(254, 226, 226, 60))
        for d in self.doc.devices:
            cx, cy, hw, hh = keepout_local(d)
            p.save()
            p.translate(d.layout.x, d.layout.y)
            p.rotate(d.layout.rot)
            p.scale(-1 if d.layout.mirror else 1, 1)
            p.drawRoundedRect(QRectF(cx - hw, cy - hh, 2 * hw, 2 * hh), 4, 4)
            p.restore()
        p.setBrush(Qt.NoBrush)

    def _draw_bundles(self, p: QPainter) -> None:
        for bundle in self.doc.bundles:
            selected = self.is_selected(bundle.id)
            base = COL_SEL if selected else bundle_color(bundle.name)
            outer = QColor(base)
            outer.setAlpha(110)
            pen = QPen(outer, 7.0)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            pts = [QPointF(x, y) for x, y in bundle.points]
            p.drawPolyline(QPolygonF(pts))
            p.setPen(_pen(base, 1.4))
            p.drawPolyline(QPolygonF(pts))
            if pts:
                label = f"{bundle.name}[{len(bundle.members)}]"
                p.setFont(self._font_small)
                p.setPen(base)
                p.drawText(pts[0] + QPointF(6, -6), label)

    def _draw_probes(self, p: QPainter) -> None:
        p.setFont(self._font_small)
        for probe in self.doc.probes:
            pos = self.probe_position(probe)
            if not pos:
                continue
            c = self.to_screen(*pos)
            col = COL_PROBE_V if probe.kind == "voltage" else COL_PROBE_I
            p.setPen(_pen(col, 1.6))
            p.setBrush(QColor(255, 255, 255, 230))
            if probe.kind == "voltage":
                p.drawEllipse(c, 5.5, 5.5)
                p.drawLine(c + QPointF(-3, 0), c + QPointF(3, 0))
                p.drawLine(c + QPointF(0, -3), c + QPointF(0, 3))
            else:
                p.drawPolygon(QPolygonF([c + QPointF(0, -6), c + QPointF(6, 0),
                                         c + QPointF(0, 6), c + QPointF(-6, 0)]))
            p.setBrush(Qt.NoBrush)
            p.drawText(c + QPointF(8, -6), probe.label or "probe")

    def _draw_selection_box(self, p: QPainter) -> None:
        if not self._box:
            return
        a = self.to_screen(*self._box["start"])
        b = self.to_screen(*self._box["end"])
        r = QRectF(a, b).normalized()
        pen = _pen(COL_BOX, 1)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(QColor(37, 99, 235, 28))
        p.drawRect(r)
        p.setBrush(Qt.NoBrush)

    def _draw_flash(self, p: QPainter) -> None:
        if not self._flash:
            return
        now = time.monotonic()
        if now > float(self._flash.get("until", 0)):
            self._flash = None
            return
        bb = self._flash["bbox"]
        a = self.to_screen(bb[0] - 6, bb[1] - 6)
        b = self.to_screen(bb[2] + 6, bb[3] + 6)
        r = QRectF(a, b).normalized()
        pulse = 0.55 + 0.45 * abs(math.sin((now * 7) % math.pi))
        col = QColor(220, 38, 38, int(150 + 100 * pulse))
        p.setBrush(QColor(239, 68, 68, int(18 + 30 * pulse)))
        pen = QPen(col, 2.5)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(r.adjusted(-4, -4, 4, 4), 8, 8)
        p.setBrush(Qt.NoBrush)
        msg = str(self._flash.get("message") or "")[:80]
        if msg:
            p.setFont(self._font_small)
            fm = p.fontMetrics()
            tw = min(fm.horizontalAdvance(msg) + 16, max(120, self.width() - 40))
            box = QRectF(20, 16, tw, 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(185, 28, 28, 225))
            p.drawRoundedRect(box, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.drawText(box.adjusted(8, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, msg)
        p.setBrush(Qt.NoBrush)

    def _bustap_bus_wires(self) -> dict[str, QColor]:
        points: list[tuple[tuple[float, float], QColor]] = []
        for d in self.doc.devices:
            if d.type != "BUSTAP":
                continue
            color = bundle_color(d.bundle_name)
            if d.tap_groups:
                for p in d.pin_positions().values():
                    points.append((p, color))
            else:
                pos = d.pin_positions().get("bus")
                if pos:
                    points.append((pos, color))
        if not points:
            return {}
        out: dict[str, QColor] = {}
        for w in self.doc.wires:
            for p in (w.points[0], w.points[-1]):
                for q, color in points:
                    if abs(p[0] - q[0]) < 0.6 and abs(p[1] - q[1]) < 0.6:
                        out[w.id] = color
                        break
                if w.id in out:
                    break
        return out

    def _draw_wires(self, p: QPainter, text_layout: PinText) -> None:
        hidden_ids = self._hidden_wire_ids()
        clip_boxes = self._wire_clip_boxes()
        bus_wires = self._bustap_bus_wires()
        net = self._highlight_net()
        highlighted = set(net.wire_ids) if net else set()
        show_text = labels_visible(self.k, self.label_threshold) or (self.show_pin_nets and self.k >= 0.35)
        for w in self.doc.wires:
            segments = self._visible_wire_segments(w, hidden_ids, clip_boxes)
            if not segments:
                continue
            if show_text:
                for a, b in segments:
                    if a.x() == b.x() or a.y() == b.y():
                        box = QRectF(self.to_screen(a.x(), a.y()), self.to_screen(b.x(), b.y()))
                        box = box.normalized().adjusted(-1, -1, 1, 1).intersected(text_layout.bounds)
                        if not box.isEmpty():
                            text_layout.reserve(box)
            sel = self.is_selected(w.id)
            hl = self._hl(w.id)
            if w.id in highlighted:
                p.setPen(_pen(QColor(245, 158, 11, 105), 6.0))
                for start, end in segments:
                    p.drawLine(start, end)
            if w.id in bus_wires and not hl:
                color = bus_wires[w.id]
                outer = QColor(color)
                outer.setAlpha(90)
                p.setPen(QPen(outer, 6.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                for start, end in segments:
                    p.drawLine(start, end)
                p.setPen(_pen(color, 2.2))
                for start, end in segments:
                    p.drawLine(start, end)
                continue
            pen = _pen(COL_SEL if sel else COL_WIRE, 2.0 if sel else 1.2)
            if hl == "added":
                pen = _pen(COL_OK, 2.4)
            elif hl == "removed":
                pen = _pen(COL_ERR, 2.0)
                pen.setStyle(Qt.DashLine)
            elif hl == "changed":
                pen = _pen(COL_WARN, 2.2)
            p.setPen(pen)
            for start, end in segments:
                p.drawLine(start, end)

    def _half(self, d) -> tuple[float, float]:
        if d.type == "BUSTAP":
            if d.tap_groups:
                n = max(len(d.tap_groups.get("left") or []),
                        len(d.tap_groups.get("right") or []), 1)
                return 40, max(30, n * 10 + 10)
            return 40, max(12, (d.bundle_count - 1) * 10 + 12)
        if d.type != "BLOCK":
            return BODY.get(d.type, (20, 30))
        xs: list[float] = []
        ys: list[float] = []
        for sh in d.block_shapes:
            k = sh.get("k")
            if k in ("line", "poly"):
                xs += [pt[0] for pt in sh["pts"]]
                ys += [pt[1] for pt in sh["pts"]]
            elif k == "rect":
                xs += [sh["x"], sh["x"] + sh["w"]]
                ys += [sh["y"], sh["y"] + sh["h"]]
            elif k == "circle":
                xs += [sh["cx"] - sh["r"], sh["cx"] + sh["r"]]
                ys += [sh["cy"] - sh["r"], sh["cy"] + sh["r"]]
        if not xs:
            return (50, 60)
        return (max(max(abs(v) for v in xs), 24), max(max(abs(v) for v in ys), 24))

    def _draw_layout_groups(self, p: QPainter) -> None:
        groups = self.doc.layout_groups
        if not groups:
            return
        devices = {d.id: d for d in self.doc.devices}
        for group in groups:
            members = [devices[did] for did in group.device_ids]
            boxes = [device_envelope(d) for d in members]
            active = any(self.is_selected(d.id) for d in members)
            color = QColor("#0f766e")
            color.setAlpha(210 if active else 105)
            pen = _pen(color, 1.4 if active else 1)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            l, t = min(r[0] for r in boxes)-9, min(r[1] for r in boxes)-9
            r, b = max(r[2] for r in boxes)+9, max(r[3] for r in boxes)+9
            p.drawRoundedRect(QRectF(l, t, r-l, b-t), 6, 6)
            if active:
                lay = members[0].layout
                p.drawEllipse(QPointF(lay.x, lay.y), 8/self.k, 8/self.k)

    def _draw_devices(self, p: QPainter) -> None:
        hidden = self._hidden_device_ids()
        peers = self.array_peers()
        group_peers = {did for g in self.doc.layout_groups if any(self.is_selected(d) for d in g.device_ids)
                       for did in g.device_ids}
        lost_ids = {d.device_id for d in self.view.diagnostics
                    if d.code in ("block_lost", "block_module_missing")}
        for d in self.doc.devices:
            if d.id in hidden:
                continue
            defn = d.symbol
            sel = self.is_selected(d.id)
            peer = d.id in peers
            x, y = d.layout.x, d.layout.y
            hl = self._hl(d.id)
            if hl:
                color = {"added": COL_OK, "removed": COL_ERR, "changed": COL_WARN}[hl]
                p.save()
                p.setPen(Qt.NoPen)
                c = QColor(color)
                c.setAlpha(38)
                p.setBrush(c)
                hw, hh = self._half(d)
                p.drawRoundedRect(QRectF(x - hw - 6, y - hh - 6, 2 * hw + 12, 2 * hh + 12), 6, 6)
                p.restore()
            if peer:
                p.save()
                p.setPen(_pen(QColor(251, 191, 36, 170), 1.2))
                p.setBrush(QColor(251, 191, 36, 28))
                hw, hh = self._half(d)
                p.drawRoundedRect(QRectF(x - hw - 5, y - hh - 5, 2 * hw + 10, 2 * hh + 10), 6, 6)
                p.restore()
            p.save()
            p.translate(x, y)
            p.rotate(d.layout.rot)
            p.scale(-1 if d.layout.mirror else 1, 1)
            color = (COL_SEL if sel else
                     QColor("#0f766e") if d.id in group_peers else
                     QColor("#fbbf24") if peer else
                     {"added": COL_OK, "removed": COL_ERR,
                      "changed": COL_WARN}.get(hl, COL_SYM))
            self._draw_symbol(p, defn, color)
            if d.type == "BUSTAP":
                p.setPen(_pen(bundle_color(d.bundle_name), 3.2))
                p.drawLine(QPointF(40, 0), QPointF(50, 0))
            p.restore()
            if d.type == "BLOCK" and (d.id in lost_ids or not str(d.block_subckt or "").strip()):
                c = self.to_screen(x, y)
                p.setFont(self._font_small)
                p.setPen(_pen(COL_ERR, 2))
                p.setBrush(QColor(254, 226, 226, 80))
                p.drawRect(QRectF(c.x() - 34, c.y() - 24, 68, 48))
                p.setBrush(Qt.NoBrush)
                p.drawText(QRectF(c.x() - 34, c.y() - 8, 68, 18),
                           Qt.AlignCenter, "LOST")

    def _draw_symbol(self, p: QPainter, defn: dict, color: QColor) -> None:
        for sh in defn["shapes"]:
            kind = sh["k"]
            if kind in ("line", "poly"):
                p.setPen(_pen(color, sh.get("w", 2) * 0.65))
                poly = QPolygonF([QPointF(pt[0], pt[1]) for pt in sh["pts"]])
                fill = sh.get("fill", "none")
                if fill and fill != "none":
                    p.setBrush(QColor(fill) if isinstance(fill, str) and fill.startswith("#")
                               else QColor(color).lighter(190))
                    p.drawPolygon(poly)
                    p.setBrush(Qt.NoBrush)
                else:
                    p.drawPolyline(poly)
            elif kind == "rect":
                p.setPen(_pen(color, 1.0))
                r = QRectF(sh["x"], sh["y"], sh["w"], sh["h"])
                f = sh.get("fill", "none")
                if f != "none":
                    p.setBrush(QColor(f) if isinstance(f, str) and f.startswith("#")
                               else QColor(color).lighter(190))
                p.drawRect(r)
                p.setBrush(Qt.NoBrush)
            elif kind == "circle":
                p.setPen(_pen(color, 1.1))
                f = sh.get("fill", "none")
                if f != "none":
                    p.setBrush(QColor(f) if isinstance(f, str) and f.startswith("#")
                               else QColor(color).lighter(190))
                p.drawEllipse(QPointF(sh["cx"], sh["cy"]), sh["r"], sh["r"])
                p.setBrush(Qt.NoBrush)
            elif kind == "text":
                p.setPen(color)
                old_font = p.font()
                p.setFont(QFont("Consolas", max(6, int(float(sh.get("size", 10))))))
                tx = float(sh.get("x", 0))
                ty = float(sh.get("y", 0))
                text = str(sh.get("s", ""))
                if sh.get("anchor") == "end":
                    tx -= p.fontMetrics().horizontalAdvance(text)
                elif sh.get("anchor") == "middle":
                    tx -= p.fontMetrics().horizontalAdvance(text) / 2
                p.drawText(QPointF(tx, ty), text)
                p.setFont(old_font)

    @staticmethod
    def _point_on_wire(x: float, y: float, points: list[list[float]]) -> bool:
        for a, b in zip(points, points[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length2 = dx * dx + dy * dy
            if length2 <= 1e-12:
                continue
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / length2))
            if math.hypot(x - (a[0] + t * dx), y - (a[1] + t * dy)) <= 0.6:
                return True
        return False

    def _draw_junctions(self, p: QPainter) -> None:
        p.setPen(Qt.NoPen)
        p.setBrush(COL_WIRE)
        hidden_ids = self._hidden_wire_ids()
        hidden_wires = [w for w in self.doc.wires if w.id in hidden_ids]
        visible_wires = [w for w in self.doc.wires if w.id not in hidden_ids]
        clip_boxes = [bounds for wire_boxes in self._wire_clip_boxes().values() for bounds in wire_boxes]
        for j in self.view.junctions:
            hidden_here = any(self._point_on_wire(j[0], j[1], w.points) for w in hidden_wires)
            visible_here = any(self._point_on_wire(j[0], j[1], w.points) for w in visible_wires)
            clipped_inside = any(x0 < j[0] < x1 and y0 < j[1] < y1
                                 for x0, y0, x1, y1 in clip_boxes)
            if clipped_inside or (hidden_here and not visible_here):
                continue
            c = self.to_screen(j[0], j[1])
            p.drawEllipse(c, 2.8, 2.8)
        p.setBrush(Qt.NoBrush)

    def _draw_device_text(self, p: QPainter, text_layout: PinText) -> None:
        hidden = self._hidden_device_ids()
        show_detail = labels_visible(self.k, self.label_threshold)
        p.setFont(self._font)
        for array in self.doc.arrays:
            if not array.collapsed:
                continue
            center = self._array_center(array)
            bounds = self._array_bounds(array)
            if not center or not bounds:
                continue
            members = [self.doc.device(did) for did in array.device_ids]
            count = sum(1 for d in members if d)
            cx, cy = center
            top_left = self.to_screen(bounds[0], bounds[1])
            bottom_right = self.to_screen(bounds[2], bounds[3])
            p.save()
            border = _pen(QColor("#0f766e"), 1.4)
            border.setStyle(Qt.DashLine)
            p.setPen(border)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(top_left, bottom_right), 8, 8)
            p.restore()
            c = self.to_screen(cx, cy)
            text = f"{array.name} ×{count}"
            width = max(84, p.fontMetrics().horizontalAdvance(text) + 20)
            selected = self.is_selected(array.id)
            p.setPen(COL_SEL if selected else QColor("#0f766e"))
            p.setBrush(QColor("#ffedd5") if selected else QColor("#ccfbf1"))
            p.drawRoundedRect(QRectF(c.x() - width / 2, c.y() - 18, width, 36), 6, 6)
            p.setBrush(Qt.NoBrush)
            p.drawText(QRectF(c.x() - width / 2 + 8, c.y() - 16, width - 16, 32), Qt.AlignCenter, text)
        for d in self.doc.devices:
            if d.id in hidden:
                continue
            hl = self._hl(d.id)
            if self.is_selected(d.id) and (self.selection is None or self.selection.get("id") != d.id):
                col = QColor("#b45309")
            elif hl:
                col = {"added": COL_OK, "removed": COL_ERR, "changed": COL_WARN}[hl]
            else:
                col = COL_TEXT
            x, y = d.layout.x, d.layout.y
            lx, ly = self._label_pos(d, x, y)
            q = self.to_screen(lx, ly)
            sx, sy = q.x(), q.y()
            p.setPen(col)
            if show_detail:
                text_layout.reserve(QRectF(sx - 1, sy - p.fontMetrics().ascent(),
                                           p.fontMetrics().horizontalAdvance(d.name) + 2, 13))
                p.drawText(QPointF(sx, sy), d.name)
                p.setFont(self._font_small)
                p.setPen(COL_MUTED)
                primary = self._primary(d)
                text_layout.reserve(QRectF(sx - 1, sy + 11 - p.fontMetrics().ascent(),
                                           p.fontMetrics().horizontalAdvance(primary) + 2, 12))
                p.drawText(QPointF(sx, sy + 11), primary)
            if d.type == "BLOCK" and show_detail:
                p.setFont(self._font_small)
                p.setPen(QColor("#94a3b8"))
                p.drawText(QPointF(sx, sy + 22), "模块")
            p.setFont(self._font)

            # Pin text and color share the net-label placement pass below.
            pins_now = self._pins_of(d, x, y)
            for pin, xy in (pins_now.items() if d.type == "BUSTAP" else ()):
                c = self.to_screen(xy[0], xy[1])
                if show_detail:
                    p.setPen(_pen(COL_MUTED, 1))
                    p.setBrush(QColor("#ffffff"))
                    p.drawEllipse(c, 2.1, 2.1)
                if d.type == "BUSTAP" and show_detail and pin.startswith("b"):
                    try:
                        idx = int(pin[1:])
                    except ValueError:
                        idx = 0
                    member = d.bundle_member_name(idx)
                    p.setPen(QColor("#6d28d9"))
                    r = p.fontMetrics().horizontalAdvance(member)
                    p.drawText(QPointF(c.x() - r - 6, c.y() + 3), member)
                    p.setPen(_pen(QColor("#6b7280"), 1))
                if d.type == "BUSTAP" and show_detail and pin == "bus":
                    name = d.bundle_name
                    n = d.bundle_count
                    try:
                        start = int(float(d.params.get("start", "0") or 0))
                    except (TypeError, ValueError):
                        start = 0
                    label = f"{name}[{start}:{start + n}]"
                    p.setPen(bundle_color(d.bundle_name))
                    p.drawText(QPointF(c.x() + 7, c.y() + 3), label)
                    p.setPen(_pen(QColor("#6b7280"), 1))
            p.setBrush(Qt.NoBrush)

            if d.type == "BLOCK" and show_detail:
                groups: dict[str, list[dict]] = {}
                for q in d.block_pins:
                    if q.get("bundle"):
                        groups.setdefault(str(q["bundle"]), []).append(q)
                for prefix, items in groups.items():
                    coords = []
                    for q in items:
                        xy = pins_now.get(q["name"])
                        if xy:
                            coords.append(self.to_screen(xy[0], xy[1]))
                    if len(coords) < 2:
                        continue
                    xs = [c.x() for c in coords]
                    ys = [c.y() for c in coords]
                    side = str(items[0].get("side", "left"))
                    avg_y = (min(ys) + max(ys)) / 2
                    port_x = min(xs) if side == "left" else max(xs)
                    c = QPointF(port_x, avg_y)
                    p.setPen(_pen(COL_BUNDLE, 2.0))
                    p.setBrush(QColor("#ffffff"))
                    p.drawEllipse(c, 3.2, 3.2)
                    p.setBrush(Qt.NoBrush)
                    p.setPen(_pen(COL_BUNDLE, 1.2))
                    p.drawLine(QPointF(port_x + (10 if side == "left" else -10), avg_y), c)
                    p.setFont(self._font_small)
                    p.setPen(COL_BUNDLE)
                    idxs = [int(q.get("index", 0)) for q in items if q.get("index") is not None]
                    rng = (f"{min(idxs)}:{max(idxs)}" if idxs else str(len(items)))
                    text = f"{prefix}[{rng}]"
                    tw = p.fontMetrics().horizontalAdvance(text)
                    p.drawText(QPointF(port_x + (-tw - 6 if side == "left" else 6), avg_y - 4), text)
                    p.setFont(self._font)

            if self.selection and self.selection.get("kind") == "device" and self.selection["id"] == d.id:
                pts = list(self._pins_of(d, x, y).values())
                xs = [q[0] for q in pts]
                ys = [q[1] for q in pts]
                a = self.to_screen(min(xs) - 10, min(ys) - 10)
                b = self.to_screen(max(xs) + 10, max(ys) + 10)
                pen = _pen(COL_SEL, 1)
                pen.setStyle(Qt.DashLine)
                p.setPen(pen)
                p.drawRect(QRectF(a, b))

    def _primary(self, d) -> str:
        t = d.type
        if t == "R":
            return d.params.get("r", "")
        if t == "C":
            return d.params.get("c", "")
        if t == "L":
            return d.params.get("l", "")
        if t in ("V", "I"):
            wf = d.params.get("waveform", "dc")
            if wf == "pulse":
                return f"PULSE {d.params.get('v1', '0')}→{d.params.get('v2', '0')}"
            if wf == "sin":
                return f"SIN {d.params.get('va', '0')}@{d.params.get('freq', '0')}"
            return f"DC {d.params.get('dc', '0')}"
        if t in ("NMOS", "PMOS"):
            return f"{d.params.get('w', '?')}/{d.params.get('l', '?')}"
        if t == "BLOCK":
            return d.block_name or "module"
        if t == "BUSTAP":
            return f"{d.bundle_name} ×{d.bundle_count}"
        return ""

    def _draw_net_highlight(self, p: QPainter, text_layout: PinText) -> None:
        net = self._highlight_net()
        if not net or not net.pins:
            return
        bounds = text_layout.bounds
        visible, remote = [], []
        for ref in net.pins:
            pos = self.to_screen(ref.x, ref.y)
            if bounds.contains(pos):
                visible.append((ref, pos))
            else:
                remote.append((pos.x(), pos.y()))
        anchor = (QPointF(*self.wire_pts[0]) if self._wire_net_id and self.wire_pts else self._highlight_origin)
        origin = self.to_screen(anchor.x(), anchor.y()) if anchor is not None else bounds.center()
        groups = self.view.pin_island
        if visible:
            first, start = min(visible, key=lambda item: (item[1] - origin).manhattanLength())
            occupied = {(int(start.x() // 50), int(start.y() // 50))}
            seen = {groups.get(f"{first.device_id}:{first.pin}")}
        else:
            start = origin if bounds.contains(origin) else bounds.center()
            occupied, seen = set(), set()
        guide = _pen(QColor(180, 83, 9, 125), 1.1)
        guide.setStyle(Qt.DashLine)
        p.setPen(guide)
        edges = edge_targets((start.x(), start.y()), remote,
                             (bounds.left(), bounds.top(), bounds.right(), bounds.bottom()))
        for ref, end in sorted(visible, key=lambda item: (item[1] - start).manhattanLength()):
            cell = int(end.x() // 50), int(end.y() // 50)
            group = groups.get(f"{ref.device_id}:{ref.pin}")
            if cell not in occupied and group not in seen:
                p.drawLine(start, end)
                seen.add(group)
                occupied.add(cell)
                if len(occupied) + len(edges) >= 17:
                    break
        p.setBrush(Qt.NoBrush)
        p.setPen(_pen(COL_SEL, 1.9))
        for _, pos in visible:
            p.drawEllipse(pos, 6, 6)

        p.setFont(self._font_small)
        for (dx, dy), (x, y), count in edges:
            if dx:
                x -= dx*8
                y = max(bounds.top()+36, min(y, bounds.bottom()-56))
            else:
                y -= dy*(36 if dy > 0 and not self.read_only else 8)
                x = max(bounds.left()+48, min(x, bounds.right()-48))
            tip, outward = QPointF(x, y), QPointF(dx, dy)
            side = QPointF(-dy, dx)
            p.setPen(guide)
            p.drawLine(start, tip)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#b45309"))
            p.drawPolygon(QPolygonF([tip, tip - outward*8 + side*4, tip - outward*8 - side*4]))
            text = f"+{count}"
            width = p.fontMetrics().horizontalAdvance(text) + 8
            center = tip - outward*(14 + (width/2 if dx else 8))
            badge = QRectF(center.x()-width/2, center.y()-8, width, 16)
            text_layout.reserve(badge)
            p.setBrush(QColor("#fffbeb"))
            p.drawRoundedRect(badge, 3, 3)
            p.setPen(QColor("#92400e"))
            p.drawText(badge, Qt.AlignCenter, text)
        p.setBrush(Qt.NoBrush)

    def _draw_connection_text(self, p: QPainter, text_layout: PinText) -> None:
        self._net_text = []
        show_ports = labels_visible(self.k, self.label_threshold)
        if not show_ports and (not self.show_pin_nets or self.k < 0.35):
            return
        doc, view = self.doc, self.view
        nets = {n.id: n for n in view.nets}
        hidden_devices = self._hidden_device_ids()
        hidden_labels = self._hidden_label_ids()
        pins, pins_at = {}, {}
        block_ids = {d.id for d in doc.devices if d.type == "BLOCK"}
        label_nets = {lid: n.id for n in view.nets for lid in n.label_ids}
        roles = {n.id: signal_role(n.name) for n in view.nets}
        islands = {n.id for n in view.nets if len({view.pin_island.get(f"{r.device_id}:{r.pin}")
                                                 for r in n.pins}) > 1}
        p.setFont(self._font_small)
        for dev in doc.devices:
            if dev.id in hidden_devices or dev.type in ("K", "BUSTAP"):
                continue
            dirs = dev.pin_directions()
            hidden_pins = {q["name"] for q in dev.block_pins if q.get("bundle")
                           and dev.id in self._collapsed_blocks}
            for pin, xy in dev.pin_positions().items():
                pos = self.to_screen(*xy)
                if pin in hidden_pins or not text_layout.bounds.contains(pos):
                    continue
                nid = view.pin_net.get(f"{dev.id}:{pin}")
                net = nets.get(nid)
                role = roles.get(nid, "signal")
                color = PIN_COLORS.get(role) or (PIN_COLORS.get(signal_role(pin)) if dev.type == "BLOCK" else None)
                direction = dirs.get(pin, (1., 0.))
                pins[dev.id, pin] = (pos, direction, net, color)
                pins_at[point_key(*xy)] = (dev.id, pin)
                if show_ports:
                    p.setPen(_pen(color or COL_MUTED, 1))
                    p.setBrush(QColor("#ffffff"))
                    p.drawEllipse(pos, 2.1, 2.1)
                    text_layout.reserve(QRectF(pos.x() - 3, pos.y() - 3, 6, 6))
        p.setBrush(Qt.NoBrush)
        if show_ports:
            for (did, pin), (pos, direction, _, color) in pins.items():
                if did not in block_ids:
                    continue
                placed = text_layout.place(pos, p.fontMetrics(), pin, direction, port=True)
                if placed:
                    p.setPen(color or QColor("#475569"))
                    p.drawText(placed[0], pin)

        def net_text(pos, direction, text, color, nid, label_id=None):
            placed = text_layout.place(pos, p.fontMetrics(), text, direction)
            if placed:
                p.setPen(color)
                p.drawText(placed[0], text)
                self._net_text.append((placed[1], nid, label_id))
            return placed is not None

        explicit = set()
        shown = set()
        if show_ports:
            p.setFont(self._font)
            for lb in doc.labels:
                if lb.id in hidden_labels:
                    continue
                xy = lb.resolved_xy(doc)
                pos = self.to_screen(*xy)
                if not text_layout.bounds.contains(pos):
                    continue
                key = (lb.anchor_device_id, lb.anchor_pin) if lb.anchor_device_id else pins_at.get(point_key(*xy))
                nid = label_nets.get(lb.id)
                if key in pins:
                    explicit.add(key)
                island = view.pin_island.get(f"{key[0]}:{key[1]}") if key else None
                group = (nid, island, lb.text)
                if island is not None and group in shown:
                    continue
                direction = pins[key][1] if key in pins else (1., 0.)
                color = COL_SEL if self.is_selected(lb.id) or (nid and nid == self.highlight_net_id) else (
                    PIN_COLORS.get(signal_role(lb.text)) or COL_WIRE)
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                x, y = pos.x(), pos.y()
                p.drawPolygon(QPolygonF([QPointF(x - 3.5, y), QPointF(x, y - 3.5),
                                         QPointF(x + 3.5, y), QPointF(x, y + 3.5)]))
                p.setBrush(Qt.NoBrush)
                text_layout.reserve(QRectF(x - 3.5, y - 3.5, 7, 7))
                if net_text(pos, direction, lb.text, color, nid, lb.id):
                    shown.add(group)

        p.setFont(self._font_small)
        if self.show_pin_nets:
            for key, (pos, direction, net, color) in pins.items():
                if key in explicit or not net or (len(net.pins) < 2 and not net.label_ids):
                    continue
                selected = net.id == self.highlight_net_id
                if net.wire_ids and not selected and (not doc.raw_spice or net.id not in islands):
                    continue
                net_text(pos, direction, net.name, COL_SEL if selected else (color or COL_WIRE), net.id)

    def _draw_op(self, p: QPainter) -> None:
        if not labels_visible(self.k, self.label_threshold):
            return
        if not self.show_op or not self.op:
            return
        p.setFont(self._font_small)
        nodes = self.op.get("nodes") or {}
        hidden_devices = self._hidden_device_ids()
        hidden_nets = self._hidden_net_ids()
        for n in self.view.nets:
            if n.is_ground or not n.pins or n.id in hidden_nets:
                continue
            v = nodes.get(n.id)
            pin = next((pin for pin in n.pins if pin.device_id not in hidden_devices), None)
            if not v or not pin:
                continue
            c = self.to_screen(pin.x, pin.y)
            self._tag(p, c + QPointF(6, -6), f"{v['v']:.4f} V", COL_OP)
        devs = self.op.get("devices") or {}
        for d in self.doc.devices:
            if d.id in hidden_devices:
                continue
            info = devs.get(d.id)
            if not info:
                continue
            lx, ly = self._label_pos(d, d.layout.x, d.layout.y)
            c = self.to_screen(lx, ly + 22)
            parts = []
            if "i" in info:
                parts.append(f"I={fmt_si(info['i'], 'A', 3)}")
            if "vgs" in info:
                parts.append(f"Vgs={info['vgs']:.2f}")
            if "vth" in info:
                parts.append(f"Vth={info['vth']:.2f}")
            if parts:
                self._tag(p, c, " ".join(parts), COL_OP2)

    def _tag(self, p: QPainter, pos: QPointF, text: str, color: QColor) -> None:
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(text) + 4
        r = QRectF(pos.x() - 1, pos.y() - fm.ascent() - 1, w, fm.height() + 1)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(251, 251, 253, 220))
        p.drawRect(r)
        p.setBrush(Qt.NoBrush)
        p.setPen(color)
        p.drawText(QPointF(pos.x() + 1, pos.y()), text)

    def _preview_wire_points(self) -> list[list[float]]:
        if not self.wire_pts or not self.cursor_world:
            return list(self.wire_pts)
        x, y, _ = self.nearest_connection(self.cursor_world.x(), self.cursor_world.y())
        return self._wire_to(x, y) or self.wire_pts

    def _wire_to(self, x, y):
        ax, ay = self.wire_pts[-1]
        segments, obs = self._wire_segments(), self._obstacle_list()
        index = SegmentIndex(self.doc.wires)
        pins = {point_key(*xy) for d in self.doc.devices for xy in d.pin_positions().values()}
        for path in ([self.wire_pts[-1], [x, ay], [x, y]],
                     [self.wire_pts[-1], [ax, y], [x, y]],
                     None):
            if path is None:
                path = route_segment((ax, ay), (x, y), obs, clearance=4, wire_obs=segments)
                if not path:
                    return None
            path = trim_tee_tails(self.wire_pts[:-1] + path, index, pins)
            if len(path) >= 2 and path_clear(path, obs, 4, segments):
                return path
        return None

    def _draw_preview(self, p: QPainter) -> None:
        if self.tool["kind"] == "wire" and self.wire_pts:
            pts = [QPointF(x, y) for x, y in self._preview_wire_points()]
            pen = _pen(QColor("#0ea5e9"), 1.2)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawPolyline(QPolygonF(pts))
            p.setBrush(QColor("#0ea5e9"))
            p.setPen(Qt.NoPen)
            for x, y in self.wire_pts:
                p.drawEllipse(QPointF(x, y), 3 / self.k, 3 / self.k)
            p.setBrush(Qt.NoBrush)
            target = self.hover_pin or self.hover_wire_point
            if target:
                p.setPen(_pen(QColor("#0ea5e9"), 1.4))
                p.drawEllipse(QPointF(*target), 7 / self.k, 7 / self.k)
        if self.tool["kind"] == "bundle":
            pts = [QPointF(x, y) for x, y in self.bundle_pts]
            if self.cursor_world:
                cx, cy = self.cursor_world.x(), self.cursor_world.y()
                if pts:
                    last = pts[-1]
                    if abs(cx - last.x()) >= abs(cy - last.y()):
                        pts.append(QPointF(cx, last.y()))
                    else:
                        pts.append(QPointF(last.x(), cy))
                pts.append(QPointF(cx, cy))
            if len(pts) >= 2:
                routed = self._route_wire([[q.x(), q.y()] for q in pts])
                pts = [QPointF(x, y) for x, y in routed]
                pen = QPen(QColor(124, 58, 237, 120), 7.0)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawPolyline(QPolygonF(pts))
                p.setPen(_pen(COL_BUNDLE, 1.2))
                p.drawPolyline(QPolygonF(pts))
        if self.tool["kind"] == "place" and self.cursor_world:
            c = self.cursor_world
            p.setPen(_pen(COL_SEL, 1.2))
            p.drawEllipse(QPointF(c.x(), c.y()), 5 / self.k, 5 / self.k)
        if self.tool["kind"] == "place_module" and self.cursor_world:
            mod = self.tool.get("module") or {}
            pins = mod.get("pins") or []
            xs = [float(p.get("x", 0)) for p in pins] or [-40, 40]
            ys = [float(p.get("y", 0)) for p in pins] or [-40, 40]
            c = self.cursor_world
            a = self.to_screen(c.x() + min(xs) - 12, c.y() + min(ys) - 12)
            b = self.to_screen(c.x() + max(xs) + 12, c.y() + max(ys) + 12)
            pen = QPen(QColor(37, 99, 235, 180), 1.2)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(QColor(37, 99, 235, 20))
            p.drawRect(QRectF(a, b).normalized())
            p.setBrush(Qt.NoBrush)
        if self.tool["kind"] == "probe" and self.cursor_world:
            c = self.cursor_world
            p.setPen(_pen(COL_PROBE_V, 1.2))
            p.drawEllipse(QPointF(c.x(), c.y()), 6 / self.k, 6 / self.k)

    def _draw_hud(self, p: QPainter) -> None:
        if self.read_only:
            return
        kind = self.tool["kind"]
        if self._drag and self._drag.delta != (0, 0):
            dx, dy = self._drag.delta
            text = self._drag.error or f"移动  Δx {dx:+g}   Δy {dy:+g}    ·    Esc 取消"
        elif kind in TOOLS:
            text = TOOLS[kind].hint
        elif kind in ("place", "place_module"):
            name = self.tool.get("type") or self.tool.get("module", {}).get("name", "")
            text = f"单击放置 {name} · Esc 退出"
        else:
            return
        p.setFont(self._font_small)
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(text) + 16
        r = QRectF(12, self.height() - 32, w, 22)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#9f3639") if self._drag and self._drag.error else QColor(35, 54, 68, 230))
        p.drawRoundedRect(r, 5, 5)
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor("#ffffff"))
        p.drawText(QPointF(r.x() + 8, r.y() + 15), text)

    # ---------------- 交互 ----------------
    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        if self._auto_fit:
            self.fit()

    def auto_fit(self) -> None:
        self._auto_fit = True
        self.fit()

    def wheelEvent(self, ev) -> None:  # noqa: N802
        self._auto_fit = False
        amount = ev.angleDelta().y() or ev.pixelDelta().y()
        if amount and not self._drag:
            self.zoom_at(1.18 ** (amount / 120), ev.position(), animate=True)
        ev.accept()

    def contextMenuEvent(self, ev) -> None:  # noqa: N802
        if self.read_only:
            return
        w = self.to_world(ev.pos())
        dev = self.hit_device(w[0], w[1])
        if dev and not self.is_selected(dev.id):
            self.set_selection({"kind": "device", "id": dev.id})
        menu = QMenu(self)
        for kind, tool in TOOLS.items():
            menu.addAction(f"{tool.name} ({tool.key})", lambda checked=False, k=kind: self.modeRequested.emit(k))
        menu.addSeparator()
        ids = self.selected_by_kind("device")
        if dev and not ids:
            ids = {dev.id}
        rot = menu.addAction("旋转 90°")
        rot.setEnabled(bool(ids))
        rot.triggered.connect(self.rotate_selection)
        mir = menu.addAction("水平镜像")
        mir.setEnabled(bool(ids) and not any(self.doc.layout_group_of(did) for did in ids))
        mir.triggered.connect(lambda *_: self.requestApply.emit(
            [{"op": "move_device", "device_id": did,
              "mirror": not self.doc.device(did).layout.mirror}
             for did in ids if self.doc.device(did) and not self.doc.device(did).locked],
            f"镜像 {len(ids)} 个器件"))
        menu.addSeparator()
        can_arrange, can_lock, can_unlock = self.layout_selection()
        menu.addAction("局部智能重排…", self.arrangeSelectionRequested.emit).setEnabled(can_arrange)
        menu.addAction("锁定相对布局", lambda: self.set_layout_lock(True)).setEnabled(can_lock)
        menu.addAction("解除相对布局锁定", lambda: self.set_layout_lock(False)).setEnabled(can_unlock)
        if dev:
            if dev.type == "BLOCK":
                menu.addSeparator()
                menu.addAction("打开器件电路", lambda: self.openBlock.emit(dev.id))
                menu.addAction("编辑器件符号…", lambda: self.editBlockSymbol.emit(dev.id))
                label = ("展开模块引脚" if dev.id in self._collapsed_blocks
                         else "收束模块引脚")
                menu.addAction(label, lambda *_, did=dev.id: self._toggle_block_bundles(did))
                menu.addAction("重新链接模块…", lambda *_: self.relinkRequested.emit(dev.id))
            array = self.doc.array_of(dev.id)
            if array:
                menu.addSeparator()
                menu.addAction("编辑阵列规则", lambda: self.set_selection(
                    {"kind": "array", "id": array.id}))
                menu.addAction("让此器件脱离阵列…",
                               lambda: self.arrayDetachRequested.emit(dev.id))
        menu.addSeparator()
        dele = menu.addAction("删除选中")
        dele.setEnabled(bool(self.multi_selection) or self.selection is not None)
        dele.triggered.connect(self._delete_selected_items)
        menu.addAction("适应窗口", self.fit)
        menu.addAction("属性", lambda *_: self.propertiesRequested.emit())
        menu.exec(ev.globalPos())

    def _toggle_block_bundles(self, dev_id: str) -> None:
        self._bundle_touched.add(dev_id)
        if dev_id in self._collapsed_blocks:
            self._collapsed_blocks.discard(dev_id)
        else:
            self._collapsed_blocks.add(dev_id)
        self.update()

    def _delete_selected_items(self) -> None:
        devices = self.selected_by_kind("device")
        wires = self.selected_by_kind("wire")
        labels = self.selected_by_kind("label")
        bundles = self.selected_by_kind("bundle")
        probes = self.selected_by_kind("probe")
        arrays = self.selected_by_kind("array")
        if not any((devices, wires, labels, bundles, probes, arrays)):
            return
        self.requestApply.emit([{
            "op": "delete_selection", "device_ids": sorted(devices),
            "wire_ids": sorted(wires), "label_ids": sorted(labels),
            "bundle_ids": sorted(bundles), "probe_ids": sorted(probes),
            "array_ids": sorted(arrays)}], "删除选中对象")
        self.set_selection(None)

    def _bundle_default_at(self, x: float, y: float) -> dict[str, Any] | None:
        pin = self.nearest_pin(x, y)
        if pin:
            dev = self.doc.device(pin[3])
            if dev is not None and dev.type == "BUSTAP":
                if pin[2] == "bus":
                    return {"name": dev.bundle_name, "members": dev.bundle_members}
                g = dev.tap_group_pins.get(pin[2])
                if g:
                    return {"name": g.get("name") or dev.bundle_name,
                            "members": list(g.get("members") or [])}
        bundle = self.hit_bundle(x, y)
        if bundle is not None:
            return {"name": bundle.name, "members": list(bundle.members)}
        for lb in self.doc.labels:
            if math.hypot(lb.resolved_xy(self.doc)[0] - x,
                          lb.resolved_xy(self.doc)[1] - y) < 8:
                text = str(lb.text or "").strip()
                if "[" in text and "]" in text:
                    name = text.split("[", 1)[0]
                    from .array_ui import expand_members
                    try:
                        members = expand_members(text, name)
                    except ValueError:
                        members = []
                    if members:
                        return {"name": name, "members": members}
        return None

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self._camera.stop()
        pos = ev.position()
        w = self.to_world(pos)
        self.setFocus()
        if ev.button() == Qt.MiddleButton or (ev.button() == Qt.LeftButton and ev.modifiers() & Qt.AltModifier):
            self._auto_fit = False
            self._pan = {"sx": pos.x(), "sy": pos.y(), "ox": self.ox, "oy": self.oy}
            self.setCursor(QCursor(Qt.ClosedHandCursor))
            return
        if ev.button() != Qt.LeftButton:
            return
        self.cursor_world = QPointF(*w)
        kind = self.tool["kind"]
        ctrl = bool(ev.modifiers() & Qt.ControlModifier)
        if kind == "select" and not ctrl:
            for rect, nid, lid in self._net_text:
                if rect.contains(pos):
                    if lid and not self.read_only:
                        self.set_selection({"kind": "label", "id": lid})
                    else:
                        self.set_highlight_net(nid, self.cursor_world)
                    return
        if self.read_only:
            dev = self.hit_device(w[0], w[1])
            self.set_selection({"kind": "device", "id": dev.id} if dev else None)
            return

        if kind == "place":
            self._place(self.tool["type"], snap(w[0]), snap(w[1]),
                        self.tool.get("model"))
            return
        if kind == "place_module":
            mod = self.tool.get("module")
            if mod:
                self.requestApply.emit([{
                    "op": "add_block", "module": mod,
                    "layout": {"x": snap(w[0]), "y": snap(w[1])},
                }], f"放置模块 {mod.get('name') or ''}")
            return
        if kind == "label":
            pin = self.nearest_pin(w[0], w[1])
            wire = self.hit_wire(w[0], w[1])
            if not pin and not wire:
                self.message.emit("网名标签必须放在导线或引脚上")
                return
            op: dict[str, Any] = {"op": "add_label"}
            if pin:
                x, y = pin[0], pin[1]
                op.update({"device_id": pin[3], "pin": pin[2]})
            else:
                wp = self.nearest_wire_point(w[0], w[1])
                x, y = (wp[0], wp[1]) if wp else (snap(w[0]), snap(w[1]))
                op.update({"x": x, "y": y})
            if self._label_template:
                text = format_name_template(self._label_template, self._label_index)
                self._label_index += 1
                op["text"] = text
                self.requestApply.emit([op], f"网名 {text}")
                self.message.emit(
                    f"连续命名 {self._label_template} → {text}；Esc 退出连续模式")
                return
            dlg = LabelNameDialog(self, initial="OUT")
            if dlg.exec() != QDialog.Accepted or not dlg.value():
                return
            text = dlg.value()
            if dlg.template():
                self._label_template = text
                self._label_index = 1
                first = format_name_template(text, 0)
                op["text"] = first
                self.requestApply.emit([op], f"网名 {first}")
                self.message.emit(f"连续命名开始：{text} → {first}；Esc 退出")
            else:
                op["text"] = text
                self.requestApply.emit([op], f"网名 {text}")
            return
        if kind == "bundle":
            x, y, _where = self.nearest_connection(w[0], w[1])
            if not self.bundle_pts:
                self.bundle_default = self._bundle_default_at(w[0], w[1])
                self.bundle_pts = [[x, y]]
            else:
                last = self.bundle_pts[-1]
                if abs(last[0] - x) > 1e-6 and abs(last[1] - y) > 1e-6:
                    self.bundle_pts.append([x, last[1]] if abs(x - last[0]) >= abs(y - last[1])
                                           else [last[0], y])
                self.bundle_pts.append([x, y])
                pts = [list(p) for p in self.bundle_pts]
                self.bundle_pts = []
                if len(pts) >= 2:
                    routed = self._route_wire(pts)
                    hit = self.path_hits_keepout(routed)
                    if hit:
                        self.message.emit(f"线束绕不开 {hit.name} 的禁布区，请换个方向")
                    elif self.path_parallel_conflict(routed):
                        self.message.emit("线束与其他平行线距离不足一格，请换个方向")
                    else:
                        self.bundleRequested.emit(routed)
                self.bundle_default = None
            self.update()
            return
        if kind == "wire":
            x, y, where = self.nearest_connection(w[0], w[1])
            if not self.wire_pts:
                self.wire_pts = [[x, y]]
                if where == "pin":
                    _, _, pin, did = self.nearest_pin(w[0], w[1])
                    nid = self.view.pin_net.get(f"{did}:{pin}")
                elif where == "wire":
                    wire = self.hit_wire(x, y)
                    nid = next((n.id for n in self.view.nets if wire and wire.id in n.wire_ids), None)
                else:
                    nid = None
                net = next((n for n in self.view.nets if n.id == nid), None)
                self._wire_net_id = nid if net and len(net.pins) > 1 else None
            else:
                if self.wire_pts[-1] == [x, y]:
                    return
                routed = self._wire_to(x, y)
                if not routed:
                    self.message.emit("没有找到避开器件和其他导线的路径")
                    return
                self.wire_pts = routed
                if where in ("pin", "wire"):
                    self._finish_wire()
            self.update()
            return
        if kind == "probe":
            pin = self.nearest_pin(w[0], w[1])
            wire = self.hit_wire(w[0], w[1])
            if pin:
                self.requestApply.emit([{
                    "op": "add_probe", "kind": "current",
                    "target": {"device_id": pin[3], "pin": pin[2],
                               "x": pin[0], "y": pin[1]},
                }], "添加电流探针")
            elif wire:
                net = next((n for n in self.view.nets if wire.id in n.wire_ids), None)
                if not net:
                    self.message.emit("这条导线还没有形成有效网络")
                    return
                wp = self.nearest_wire_point(w[0], w[1])
                x, y = (wp[0], wp[1]) if wp else (snap(w[0]), snap(w[1]))
                self.requestApply.emit([{
                    "op": "add_probe", "kind": "voltage",
                    "target": {"wire_id": wire.id, "net_id": net.id, "x": x, "y": y},
                    "label": f"V({net.name})",
                }], "添加电压探针")
            else:
                self.message.emit("探针要点在导线或器件引脚上")
            return

        # ---- 选择模式 ----
        array = self.hit_array(w[0], w[1])
        if array:
            if ctrl:
                self.set_selection({"kind": "array", "id": array.id}, additive=True)
            else:
                self.requestApply.emit([{"op": "toggle_array", "array_id": array.id,
                                         "collapsed": False}], "")
            return
        probe = self.hit_probe(w[0], w[1])
        if probe:
            self.set_selection({"kind": "probe", "id": probe.id}, additive=ctrl)
            return
        dev = self.hit_device(w[0], w[1])
        if dev:
            if ctrl:
                self.set_selection({"kind": "device", "id": dev.id}, additive=True)
                return
            if dev.id not in self.multi_selection:
                self.set_selection({"kind": "device", "id": dev.id})
            self._begin_drag((w[0], w[1]), {"kind": "device", "id": dev.id})
            return
        wire = self.hit_wire(w[0], w[1])
        if wire:
            if ctrl:
                self.set_selection({"kind": "wire", "id": wire.id}, additive=True)
                return
            if wire.id not in self.multi_selection:
                self.set_selection({"kind": "wire", "id": wire.id})
            self._begin_drag((w[0], w[1]), {"kind": "wire", "id": wire.id})
            return
        bundle = self.hit_bundle(w[0], w[1])
        if bundle:
            if ctrl:
                self.set_selection({"kind": "bundle", "id": bundle.id}, additive=True)
                return
            if bundle.id not in self.multi_selection:
                self.set_selection({"kind": "bundle", "id": bundle.id})
            self._begin_drag((w[0], w[1]), {"kind": "bundle", "id": bundle.id})
            return
        lb = self.hit_label(w[0], w[1])
        if lb:
            if ctrl:
                self.set_selection({"kind": "label", "id": lb.id}, additive=True)
                return
            if lb.id not in self.multi_selection:
                self.set_selection({"kind": "label", "id": lb.id})
            self._begin_drag((w[0], w[1]), {"kind": "label", "id": lb.id})
            return
        if not ctrl:
            self.set_selection(None)
        self._box = {"start": (w[0], w[1]), "end": (w[0], w[1]), "additive": ctrl}
        self.update()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        pos = ev.position()
        if self._pan:
            self.ox = self._pan["ox"] + (pos.x() - self._pan["sx"])
            self.oy = self._pan["oy"] + (pos.y() - self._pan["sy"])
            self.update()
            return
        w = self.to_world(pos)
        self.cursor_world = QPointF(w[0], w[1])
        if self.tool["kind"] in ("wire", "label"):
            pin = self.nearest_pin(w[0], w[1])
            self.hover_pin = (pin[0], pin[1]) if pin else None
            wp = self.nearest_wire_point(w[0], w[1]) if not pin else None
            self.hover_wire_point = (wp[0], wp[1]) if wp else None
        if self._drag:
            if ev.buttons() & Qt.LeftButton:
                self._drag.update(w)
            else:
                self._drag = None
        if self._box:
            self._box["end"] = (w[0], w[1])
        self.update()

    def _begin_drag(self, anchor: tuple[float, float], clicked: dict[str, str]) -> None:
        """把当前选中集（器件 + 导线 + 线束 + 自由标签）打包成一个整体拖拽。"""
        if clicked.get("id") not in self.multi_selection:
            self.select_many({clicked["id"]})
        selection = {f"{kind}_ids": sorted(self.selected_by_kind(kind))
                     for kind in ("device", "wire", "bundle", "label")}
        self._drag = DragGesture(self.doc, self.view, anchor, selection)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._pan:
            self._pan = None
            self.setCursor(QCursor(Qt.CrossCursor if self.tool["kind"] != "select" else Qt.ArrowCursor))
            return
        if self._box:
            box = self._box
            self._box = None
            x0, x1 = sorted((box["start"][0], box["end"][0]))
            y0, y1 = sorted((box["start"][1], box["end"][1]))
            if abs(x1 - x0) > 2 or abs(y1 - y0) > 2:
                ids = self.items_inside((x0, y0, x1, y1))
                if box.get("additive"):
                    ids |= self.multi_selection
                if ids:
                    self.select_many(ids)
                else:
                    self.set_selection(None)
            self.update()
            return
        if self._drag and ev.button() == Qt.LeftButton:
            drag, self._drag = self._drag, None
            if drag.scene.doc is not self.ws.doc:
                self.message.emit("工程已更新，请重新选择要移动的对象")
            else:
                drag.update(self.to_world(ev.position()))
                if drag.error:
                    self.message.emit(drag.error)
                elif drag.operation:
                    self.requestApply.emit([drag.operation], "移动选中对象")
        self.update()

    def focusOutEvent(self, ev) -> None:  # noqa: N802
        self._drag = None
        self._pan = None
        self._box = None
        self.update()
        super().focusOutEvent(ev)

    def mouseDoubleClickEvent(self, ev) -> None:  # noqa: N802
        if self.read_only or ev.button() != Qt.LeftButton:
            return
        if self.tool["kind"] == "wire":
            self._finish_wire()
            return
        if self.tool["kind"] == "bundle":
            if self.bundle_pts:
                pts = [list(p) for p in self.bundle_pts]
                self.bundle_pts = []
                routed = self._route_wire(pts)
                self.bundleRequested.emit(routed)
                self.bundle_default = None
            return
        if self.tool["kind"] != "select":
            return
        self._drag = None
        w = self.to_world(ev.position())
        array = self.hit_array(w[0], w[1])
        if array:
            if ev.modifiers() & Qt.ControlModifier:
                self.set_selection({"kind": "array", "id": array.id})
            else:
                self.requestApply.emit([{"op": "toggle_array", "array_id": array.id,
                                         "collapsed": False}], "")
            return
        dev = self.hit_device(w[0], w[1])
        if dev and dev.type == "BLOCK" and self.tool["kind"] == "select":
            self.openBlock.emit(dev.id)
            return
        wire = self.hit_wire(w[0], w[1])
        if wire and wire.id not in self.multi_selection:
            self.set_selection({"kind": "wire", "id": wire.id})

    def copy_selection(self) -> bool:
        devices = self.selected_by_kind("device")
        wires = self.selected_by_kind("wire")
        bundles = self.selected_by_kind("bundle")
        labels = self.selected_by_kind("label")
        probes = self.selected_by_kind("probe")
        if not any((devices, wires, bundles, labels, probes)):
            return False
        self._paste_count = 0
        self._clipboard = {
            "devices": [self.doc.device(x).model_dump(mode="json")
                        for x in devices if self.doc.device(x)],
            "wires": [self.doc.wire(x).model_dump(mode="json")
                      for x in wires if self.doc.wire(x)],
            "bundles": [self.doc.bundle(x).model_dump(mode="json")
                        for x in bundles if self.doc.bundle(x)],
            "labels": [self.doc.label(x).model_dump(mode="json")
                       for x in labels if self.doc.label(x)],
            "probes": [p.model_dump(mode="json") for p in self.doc.probes
                       if p.id in probes],
        }
        n = sum(len(v) for v in self._clipboard.values())
        self.message.emit(f"已复制 {n} 个对象（Ctrl+V 粘贴）")
        return True

    def set_block_clipboard(self, mod: dict[str, Any]) -> None:
        self._block_clipboard = dict(mod)
        self.message.emit(f"已复制封装 {mod.get('name') or mod.get('id')}；Ctrl+V 粘贴实例")

    def paste_clipboard(self) -> None:
        if self._block_clipboard:
            mod = self._block_clipboard
            self._block_clipboard = None
            c = self.to_world(QPointF(self.width() / 2, self.height() / 2))
            self.requestApply.emit([{"op": "add_block", "module": mod,
                                     "layout": {"x": round(c[0] / 10) * 10,
                                                "y": round(c[1] / 10) * 10}}],
                                   f"粘贴封装 {mod.get('name')}")
            return
        if not self._clipboard:
            self.message.emit("剪贴板为空：先选中器件/导线后 Ctrl+C")
            return
        self._paste_count += 1
        off = 20 * self._paste_count
        self.requestApply.emit([{
            "op": "paste_selection", "dx": off, "dy": off,
            **self._clipboard,
        }], "粘贴选中对象")

    def _cut_selection(self) -> None:
        if not self.copy_selection():
            return
        self._delete_selected_items()

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        if self.read_only:
            super().keyPressEvent(ev)
            return
        key = ev.key()
        if ev.modifiers() & Qt.ControlModifier and key in (Qt.Key_C, Qt.Key_V, Qt.Key_X):
            if key == Qt.Key_C:
                self.copy_selection()
            elif key == Qt.Key_V:
                self.paste_clipboard()
            else:
                self._cut_selection()
            return
        if key == Qt.Key_Escape:
            self.wire_pts = []
            self.bundle_pts = []
            self.bundle_default = None
            self._label_template = None
            self._box = None
            self.set_tool({"kind": "select"})
            self.modeRequested.emit("select")
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if self.tool["kind"] == "wire" and self.wire_pts:
                self._finish_wire(open_end=True)
                return
            if self.tool["kind"] == "bundle" and self.bundle_pts:
                pts = [list(p) for p in self.bundle_pts]
                self.bundle_pts = []
                self.bundleRequested.emit(self._route_wire(pts))
                self.bundle_default = None
                return
        if key == Qt.Key_Backspace and self.tool["kind"] == "wire" and self.wire_pts:
            self.wire_pts.pop()
            if not self.wire_pts:
                self._wire_net_id = None
            self.update()
            return
        if ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            super().keyPressEvent(ev)
            return
        for kind, tool in TOOLS.items():
            if key == ord(tool.key):
                self.modeRequested.emit(kind)
                return
        super().keyPressEvent(ev)

    def _finish_wire(self, *, open_end=False) -> None:
        clean, self.wire_pts = self.wire_pts, []
        self._wire_net_id = None
        self.hover_pin = None
        self.hover_wire_point = None
        if len(clean) >= 2:
            op = {"op": "add_wire", "points": clean}
            if open_end:
                op["open_ends"] = [False, True]
            self.requestApply.emit([op], "绘制导线")
        self.update()

    def _place(self, dtype: str, x: float, y: float, model: dict | None) -> None:
        if dtype == "BUSTAP":
            self.tapRequested.emit(x, y)
            return
        defn = self.ws.symbols()[dtype]
        params = {k: v.get("default", "") for k, v in defn.get("params", {}).items()
                  if v.get("kind") != "enum" and not v.get("group") and v.get("default") is not None}
        op: dict[str, Any] = {"op": "add_device", "type": dtype, "params": params,
                              "layout": {"x": x, "y": y, "rot": 0, "mirror": False}}
        if defn.get("needs_model"):
            if model:
                op["model"] = model
            else:
                lib = next((l for l in self.ws.libraries()
                            if l.kind == "model"), None)
                if not lib:
                    self.message.emit("没有可用的工艺库，请先注册模型文件")
                    return
                desc = self.ws.descriptor(lib.id)
                kind = "nmos" if dtype == "NMOS" else "pmos"
                entry = next((e for e in desc.get("devices", []) if e.get("model_kind") == kind), None)
                if not entry:
                    self.message.emit(f"库 {lib.name} 里没有 {kind.upper()} 模型")
                    return
                op["model"] = {"library_id": lib.id, "model": entry["model"],
                               "entry_id": entry.get("entry_id")}
        self.requestApply.emit([op], f"放置 {dtype}")
