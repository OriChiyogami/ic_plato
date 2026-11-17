"""模块相关界面：封装对话框 + 符号编辑器（直线/圆弧/圆/矩形/引脚）。"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .core import Workspace

INK = QColor("#111827")
ACCENT = QColor("#2563eb")
MUTED = QColor("#6b7280")


def _array_groups(pins: list[dict]) -> dict[str, list[dict]]:
    import re
    groups: dict[str, list[dict]] = {}
    for pin in pins:
        m = re.match(r"^(.*)\[(\d+)\]$", str(pin.get("name", "")))
        if m:
            groups.setdefault(m.group(1), []).append(pin)
    return {k: v for k, v in groups.items() if len(v) >= 2}


def _pin_side(x: float, y: float) -> str:
    if abs(x) >= abs(y):
        return "left" if x < 0 else "right"
    return "top" if y < 0 else "bottom"


def _pen(color: QColor, w: float = 2.0) -> QPen:
    p = QPen(color, w)
    p.setCosmetic(True)
    p.setCapStyle(Qt.RoundCap)
    p.setJoinStyle(Qt.RoundJoin)
    return p


def draw_shapes(p: QPainter, shapes: list[dict[str, Any]], color: QColor) -> None:
    for sh in shapes:
        k = sh.get("k")
        if k in ("line", "poly"):
            p.setPen(_pen(color, float(sh.get("w", 2)) * 0.7))
            poly = QPolygonF([QPointF(pt[0], pt[1]) for pt in sh["pts"]])
            if sh.get("fill") not in (None, "none", "#ffffff"):
                p.setBrush(QColor(sh["fill"]))
                p.drawPolygon(poly)
                p.setBrush(Qt.NoBrush)
            else:
                p.drawPolyline(poly)
        elif k == "rect":
            p.setPen(_pen(color, 1.2))
            r = QRectF(sh["x"], sh["y"], sh["w"], sh["h"])
            if sh.get("fill") not in (None, "none"):
                p.setBrush(QColor(sh["fill"]))
            p.drawRect(r)
            p.setBrush(Qt.NoBrush)
        elif k == "circle":
            p.setPen(_pen(color, 1.2))
            if sh.get("fill") not in (None, "none"):
                p.setBrush(QColor(sh["fill"]))
            p.drawEllipse(QPointF(sh["cx"], sh["cy"]), sh["r"], sh["r"])
            p.setBrush(Qt.NoBrush)
        elif k == "text":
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


def _circle_from_3(a, b, c):
    ax, ay = a
    bx, by = b
    cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0 = math.atan2(ay - uy, ax - ux)
    a1 = math.atan2(by - uy, bx - ux)
    a2 = math.atan2(cy - uy, cx - ux)

    def norm(t):
        while t < 0:
            t += 2 * math.pi
        return t

    # 判断经过中点的方向
    span_ccw = norm(a2 - a0)
    mid_ccw = norm(a1 - a0)
    if mid_ccw > span_ccw:
        span_ccw -= 2 * math.pi
    return (ux, uy, r, a0, span_ccw)


class SymbolCanvas(QWidget):
    """符号绘制区：坐标以中心为原点，1 单位 ≈ 3 像素。"""

    def __init__(self, shapes: list[dict], pins: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.shapes = [dict(s) for s in shapes]
        self.pins = [dict(p) for p in pins]
        self.tool = "select"
        self.pending: list[tuple[float, float]] = []
        self.cursor: QPointF | None = None
        self.drag_pin: dict | None = None
        self.scale = 3.0
        self.pan = QPointF(0, 0)
        self._pan_start: tuple[QPointF, QPointF] | None = None
        self.bundle_collapsed = False
        self.setMouseTracking(True)
        self.setMinimumSize(560, 460)
        self._font = QFont("Consolas", 8)

    # ---- 坐标 ----
    def to_screen(self, x: float, y: float) -> QPointF:
        return QPointF(self.width() / 2 + self.pan.x() + x * self.scale,
                       self.height() / 2 + self.pan.y() + y * self.scale)

    def to_world(self, p: QPointF) -> tuple[float, float]:
        return ((p.x() - self.width() / 2 - self.pan.x()) / self.scale,
                (p.y() - self.height() / 2 - self.pan.y()) / self.scale)

    # ---- 绘制 ----
    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#fbfbfd"))
        # 网格
        p.setPen(_pen(QColor("#eceff6"), 1))
        step = 10 * self.scale
        cx, cy = self.width() / 2 + self.pan.x(), self.height() / 2 + self.pan.y()
        x = cx % step
        while x < self.width():
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            x += step
        y = cy % step
        while y < self.height():
            p.drawLine(QPointF(0, y), QPointF(self.width(), y))
            y += step
        # 原点
        p.setPen(_pen(QColor("#c7d2fe"), 1))
        p.drawLine(QPointF(0, cy), QPointF(self.width(), cy))
        p.drawLine(QPointF(cx, 0), QPointF(cx, self.height()))

        groups = _array_groups(self.pins) if self.bundle_collapsed else {}
        hidden_names = {str(pin.get("name")) for pins in groups.values() for pin in pins}
        p.save()
        p.translate(cx, cy)
        p.scale(self.scale, self.scale)
        hidden_points = [(float(pin["x"]), float(pin["y"])) for pins in groups.values()
                         for pin in pins]
        for sh in self.shapes:
            if self.bundle_collapsed and str(sh.get("pin_lead", "")) in hidden_names:
                continue
            if (self.bundle_collapsed and sh.get("k") == "line"
                    and len(sh.get("pts") or []) == 2):
                a, b = sh["pts"]
                for hx, hy in hidden_points:
                    if ((abs(a[0] - hx) < 1.5 and abs(a[1] - hy) < 1.5)
                            or (abs(b[0] - hx) < 1.5 and abs(b[1] - hy) < 1.5)):
                        # 旧符号没有 pin_lead 标记：用几何关系识别引脚短线
                        if abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6:
                            sh = None
                            break
                if sh is None:
                    continue
            draw_shapes(p, [sh], INK)
        # 预览
        if self.pending and self.cursor:
            cur = self.to_world(self.cursor)
            p.setPen(_pen(QColor("#0ea5e9"), 2))
            if self.tool == "line":
                p.drawLine(QPointF(*self.pending[0]), QPointF(*cur))
            elif self.tool == "rect":
                a = self.pending[0]
                p.drawRect(QRectF(min(a[0], cur[0]), min(a[1], cur[1]),
                                  abs(cur[0] - a[0]), abs(cur[1] - a[1])))
            elif self.tool == "circle":
                a = self.pending[0]
                r = math.hypot(cur[0] - a[0], cur[1] - a[1])
                p.drawEllipse(QPointF(*a), r, r)
            elif self.tool == "arc":
                pts = self.pending + [cur]
                for i in range(len(pts) - 1):
                    p.drawLine(QPointF(*pts[i]), QPointF(*pts[i + 1]))
        p.restore()

        # 引脚（可选把 OUT[1]…OUT[4] 收束成一个数组引脚显示）
        p.setFont(self._font)
        hidden = {id(pin) for pins in groups.values() for pin in pins}
        for pin in self.pins:
            if id(pin) in hidden:
                continue
            c = self.to_screen(float(pin["x"]), float(pin["y"]))
            p.setPen(_pen(ACCENT, 2))
            p.setBrush(QColor("#ffffff"))
            p.drawEllipse(c, 5, 5)
            p.setBrush(Qt.NoBrush)
            side = pin.get("side", "left")
            dx = -8 if side == "left" else 8 if side == "right" else 0
            p.setPen(ACCENT)
            p.drawText(QPointF(c.x() + dx + (-30 if side == "left" else 0),
                               c.y() + (14 if side in ("left", "right") else -8)),
                       f"{pin['name']}")
        for base, pins in groups.items():
            xs = [float(x["x"]) for x in pins]
            ys = [float(y["y"]) for y in pins]
            side = pins[0].get("side", "left")
            idx = []
            import re
            for pin in pins:
                m = re.match(r"^.*\[(\d+)\]$", str(pin["name"]))
                if m:
                    idx.append(int(m.group(1)))
            label = f"{base}[{min(idx) if idx else ''}:{max(idx) if idx else ''}]"
            frame = next((s for s in self.shapes if s.get("frame")), None)
            if side in ("left", "right"):
                x = sum(xs) / len(xs)
                y = sum(ys) / len(ys)
                c = self.to_screen(x, y)
                if frame:
                    fx = float(frame["x"]) if side == "left" else float(frame["x"]) + float(frame["w"])
                    p.setPen(_pen(ACCENT, 1.6))
                    p.drawLine(self.to_screen(fx, y), c)
                p.setPen(_pen(ACCENT, 2))
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(c, 5, 5)
                p.setBrush(Qt.NoBrush)
                p.setPen(ACCENT)
                p.drawText(c + QPointF(-90 if side == "left" else 8, -4), label)
            else:
                x = sum(xs) / len(xs)
                y = sum(ys) / len(ys)
                c = self.to_screen(x, y)
                if frame:
                    fy = float(frame["y"]) if side == "top" else float(frame["y"]) + float(frame["h"])
                    p.setPen(_pen(ACCENT, 1.6))
                    p.drawLine(self.to_screen(x, fy), c)
                p.setPen(_pen(ACCENT, 2))
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(c, 5, 5)
                p.setBrush(Qt.NoBrush)
                p.setPen(ACCENT)
                p.drawText(c + QPointF(-10, -8 if side == "top" else 18), label)

    # ---- 交互 ----
    def wheelEvent(self, ev) -> None:
        pos = ev.position()
        before = self.to_world(pos)
        factor = 1.18 if ev.angleDelta().y() > 0 else 1 / 1.18
        self.scale = max(0.5, min(12.0, self.scale * factor))
        after = self.to_world(pos)
        self.pan = self.pan + QPointF((after[0] - before[0]) * self.scale,
                                      (after[1] - before[1]) * self.scale)
        self.update()
        ev.accept()

    def fit_view(self) -> None:
        xs, ys = [], []
        for sh in self.shapes:
            k = sh.get("k")
            if k in ("line", "poly"):
                xs += [float(p[0]) for p in sh.get("pts") or []]
                ys += [float(p[1]) for p in sh.get("pts") or []]
            elif k == "rect":
                xs += [float(sh["x"]), float(sh["x"]) + float(sh["w"])]
                ys += [float(sh["y"]), float(sh["y"]) + float(sh["h"])]
            elif k == "circle":
                xs += [float(sh["cx"]) - float(sh["r"]), float(sh["cx"]) + float(sh["r"])]
                ys += [float(sh["cy"]) - float(sh["r"]), float(sh["cy"]) + float(sh["r"])]
        xs += [float(p["x"]) for p in self.pins]
        ys += [float(p["y"]) for p in self.pins]
        if not xs:
            self.scale, self.pan = 3.0, QPointF(0, 0)
            self.update()
            return
        w = max(40.0, max(xs) - min(xs) + 80)
        h = max(40.0, max(ys) - min(ys) + 80)
        self.scale = max(0.5, min(8.0, min(self.width() / w, self.height() / h)))
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        self.pan = QPointF(-cx * self.scale, -cy * self.scale)
        self.update()

    def mouseMoveEvent(self, ev) -> None:
        if self._pan_start is not None:
            origin, pan0 = self._pan_start
            self.pan = pan0 + (ev.position() - origin)
            self.update()
            return
        self.cursor = ev.position()
        if self.drag_pin is not None:
            w = self.to_world(ev.position())
            self.drag_pin["x"] = round(w[0] / 5) * 5
            self.drag_pin["y"] = round(w[1] / 5) * 5
            self.drag_pin["side"] = _pin_side(self.drag_pin["x"], self.drag_pin["y"])
        self.update()

    def mousePressEvent(self, ev) -> None:
        if ev.button() in (Qt.MiddleButton, Qt.RightButton) or (
                ev.button() == Qt.LeftButton and ev.modifiers() & Qt.AltModifier):
            self._pan_start = (ev.position(), QPointF(self.pan))
            self.setCursor(Qt.ClosedHandCursor)
            return
        if ev.button() != Qt.LeftButton:
            return
        w = self.to_world(ev.position())
        x, y = round(w[0] / 5) * 5, round(w[1] / 5) * 5
        if self.tool == "select":
            for pin in self.pins:
                if math.hypot(pin["x"] - w[0], pin["y"] - w[1]) < 10:
                    self.drag_pin = pin
                    return
            self.drag_pin = None
            return
        if self.tool == "pin":
            name, ok = QInputDialog.getText(self, "新建引脚", "引脚名：", text=f"P{len(self.pins) + 1}")
            if ok and name.strip():
                self.pins.append({"name": name.strip(), "x": x, "y": y,
                                  "side": _pin_side(x, y)})
                self.update()
            return
        self.pending.append((x, y))
        need = {"line": 2, "rect": 2, "circle": 2, "arc": 3}.get(self.tool, 2)
        if len(self.pending) >= need:
            self._commit()
        self.update()

    def mouseReleaseEvent(self, ev) -> None:
        self.drag_pin = None
        if self._pan_start is not None:
            self._pan_start = None
            self.setCursor(Qt.CrossCursor if self.tool != "select" else Qt.ArrowCursor)

    def _commit(self) -> None:
        t = self.tool
        pts = self.pending
        if t == "line":
            self.shapes.append({"k": "line", "pts": [list(pts[0]), list(pts[1])], "w": 2})
        elif t == "rect":
            x0, y0 = pts[0]
            x1, y1 = pts[1]
            self.shapes.append({"k": "rect", "x": min(x0, x1), "y": min(y0, y1),
                                "w": abs(x1 - x0), "h": abs(y1 - y0),
                                "fill": "#ffffff", "w_line": 2})
        elif t == "circle":
            cx, cy = pts[0]
            r = math.hypot(pts[1][0] - cx, pts[1][1] - cy)
            self.shapes.append({"k": "circle", "cx": cx, "cy": cy, "r": round(r, 1),
                                "fill": "none"})
        elif t == "arc":
            info = _circle_from_3(*pts)
            if info:
                ux, uy, r, a0, span = info
                seg = 24
                poly = [[round(ux + r * math.cos(a0 + span * i / seg), 1),
                         round(uy + r * math.sin(a0 + span * i / seg), 1)] for i in range(seg + 1)]
                self.shapes.append({"k": "poly", "pts": poly, "w": 2, "fill": "none"})
            else:
                self.shapes.append({"k": "line", "pts": [list(pts[0]), list(pts[2])], "w": 2})
        self.pending = []

    # ---- 工具 ----
    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.pending = []
        self.drag_pin = None
        self.setCursor(Qt.CrossCursor if tool != "select" else Qt.ArrowCursor)
        self.update()

    def toggle_bundles(self) -> None:
        self.bundle_collapsed = not self.bundle_collapsed
        import re
        groups = _array_groups(self.pins)
        if self.bundle_collapsed:
            for base, pins in groups.items():
                for pin in pins:
                    m = re.match(r"^.*\[(\d+)\]$", str(pin.get("name", "")))
                    pin["bundle"] = base
                    if m:
                        pin["index"] = int(m.group(1))
        else:
            for pin in self.pins:
                pin.pop("bundle", None)
                pin.pop("index", None)
        self.update()

    def auto_frame(self) -> None:
        if not self.pins:
            return
        left_pins = [float(p["x"]) for p in self.pins if p.get("side", "left") == "left"]
        right_pins = [float(p["x"]) for p in self.pins if p.get("side") == "right"]
        top_pins = [float(p["y"]) for p in self.pins if p.get("side") == "top"]
        bottom_pins = [float(p["y"]) for p in self.pins if p.get("side") == "bottom"]
        xs = [float(p["x"]) for p in self.pins]
        ys = [float(p["y"]) for p in self.pins]
        # 框边要落在引脚内侧：引脚在框外，短线从框边接到引脚。
        left = (max(left_pins) + 12) if left_pins else (min(xs) - 12)
        right = (min(right_pins) - 12) if right_pins else (max(xs) + 12)
        top = (max(top_pins) + 12) if top_pins else (min(ys) - 12)
        bottom = (min(bottom_pins) - 12) if bottom_pins else (max(ys) + 12)
        if right - left < 56:
            right = left + 56
        if bottom - top < 56:
            bottom = top + 56
        # 只替换矩形框，保留圆弧/文字等装饰
        self.shapes = [s for s in self.shapes
                       if not (s.get("k") == "rect"
                               and (s.get("frame")
                                    or (str(s.get("fill", "")).lower() == "#ffffff"
                                        and abs(float(s.get("w", 0)) * float(s.get("h", 0))) > 400)))]
        self.shapes.insert(0, {"k": "rect", "x": left, "y": top,
                               "w": right - left, "h": bottom - top,
                               "fill": "#ffffff", "w_line": 2, "frame": True})
        for pin in self.pins:
            x, y = float(pin["x"]), float(pin["y"])
            side = pin.get("side", "left")
            if side == "left":
                lead = {"k": "line", "pts": [[left, y], [x, y]], "w": 1.6}
            elif side == "right":
                lead = {"k": "line", "pts": [[x, y], [right, y]], "w": 1.6}
            elif side == "top":
                lead = {"k": "line", "pts": [[x, top], [x, y]], "w": 1.6}
            else:
                lead = {"k": "line", "pts": [[x, y], [x, bottom]], "w": 1.6}
            lead["pin_lead"] = pin["name"]
            self.shapes.append(lead)
        self.update()

    def undo_step(self) -> None:
        if self.shapes:
            self.shapes.pop()
        self.update()

    def clear(self) -> None:
        self.shapes = []
        self.update()


class SymbolEditor(QDialog):
    def __init__(self, name: str, shapes: list[dict], pins: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"符号编辑器 — {name}")
        self.resize(980, 640)
        self.canvas = SymbolCanvas(shapes, pins)

        root = QVBoxLayout(self)
        head = QLabel(f"<b>{name}</b>　滚轮缩放；中键/右键/Alt+左键拖动平移；用直线 / 圆弧 / 圆 / 矩形画外观，引脚可直接拖动")
        head.setStyleSheet("color:#6b7280;")
        root.addWidget(head)

        row = QHBoxLayout()
        self.buttons: dict[str, QPushButton] = {}
        for key, label in (("select", "选择/拖引脚"), ("line", "直线"), ("arc", "圆弧(三点)"),
                           ("circle", "圆"), ("rect", "矩形"), ("pin", "引脚")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            row.addWidget(b)
            self.buttons[key] = b
        row.addStretch(1)
        fit = QPushButton("适应窗口")
        bundle = QPushButton("收束/展开数组引脚")
        frame = QPushButton("自动画框")
        undo = QPushButton("撤销一步")
        clr = QPushButton("清空")
        fit.clicked.connect(self.canvas.fit_view)
        bundle.clicked.connect(self.canvas.toggle_bundles)
        frame.clicked.connect(self.canvas.auto_frame)
        undo.clicked.connect(self.canvas.undo_step)
        clr.clicked.connect(self.canvas.clear)
        row.addWidget(fit)
        row.addWidget(bundle)
        row.addWidget(frame)
        row.addWidget(undo)
        row.addWidget(clr)
        root.addLayout(row)
        self.buttons["select"].setChecked(True)

        root.addWidget(self.canvas, 1)
        QTimer.singleShot(0, self.canvas.fit_view)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

    def _pick(self, key: str) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        self.canvas.set_tool(key)

    def result_data(self) -> tuple[list[dict], list[dict]]:
        return self.canvas.shapes, self.canvas.pins


class PackageDialog(QDialog):
    """把当前电路（除电源/地）封装成模块，并选择哪些节点作为引脚。"""

    def __init__(self, ws: Workspace, parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.setWindowTitle("封装为模块")
        self.resize(520, 560)

        from app.modules import port_candidates

        doc = ws.doc
        self.inner = [d.id for d in doc.devices if d.type not in ("V", "I", "GND")]
        self.cands = port_candidates(doc, self.inner)

        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"把当前电路里的 <b>{len(self.inner)}</b> 个器件封装成一个可复用模块。"))
        tip = QLabel("电源和地不会被打包；已有模块可作为子模块继续封装，地（0）在模块内部隐式连接。阵列仅是成员分组，不等同于可复用模块。")
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        tip.setWordWrap(True)
        root.addWidget(tip)

        form = QFormLayout()
        self.name = QLineEdit(doc.name.replace(" ", "_"))
        form.addRow("模块名（.subckt 名）", self.name)
        root.addLayout(form)

        root.addWidget(QLabel("选择作为引脚的节点："))
        area = QScrollArea()
        area.setWidgetResizable(True)
        box = QWidget()
        v = QVBoxLayout(box)
        self.checks: list[tuple[QCheckBox, dict]] = []
        for c in self.cands:
            tag = []
            if c["external"]:
                tag.append("有外部连接")
            if c["labeled"]:
                tag.append("有网名")
            if c["ground"]:
                tag.append("地")
            cb = QCheckBox(f"{c['spice']}   · {c['pins']} 个引脚" + (f"   ({'，'.join(tag)})" if tag else ""))
            cb.setChecked(bool(c["default"]))
            cb.setEnabled(not c["ground"])
            v.addWidget(cb)
            self.checks.append((cb, c))
        v.addStretch(1)
        area.setWidget(box)
        root.addWidget(area, 1)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

    def payload(self) -> tuple[str, list[str]]:
        ports = [c["id"] for cb, c in self.checks if cb.isChecked() and not c["ground"]]
        return self.name.text().strip(), ports
