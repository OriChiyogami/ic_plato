"""波形查看器（Qt 自绘）：多曲线、缩放、平移、双游标读数。"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from .canvas import fmt_si

COLORS = ["#e11d48", "#2563eb", "#059669", "#d97706", "#7c3aed",
          "#0891b2", "#be185d", "#4d7c0f", "#c2410c", "#1e40af"]


class WavePlot(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.result: dict[str, Any] | None = None
        self.chosen: set[str] = set()
        self.box: list[float] | None = None      # x0,x1,y0,y1
        self.cur_a: float | None = None
        self.cur_b: float | None = None
        self.db = False
        self._drag: dict[str, Any] | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(150)
        self._font = QFont("Microsoft YaHei UI", 7)

    # ---------- 数据 ----------
    def set_result(self, result: dict[str, Any] | None, chosen: set[str]) -> None:
        self.result = result
        self.chosen = chosen
        self.box = None
        self.cur_a = self.cur_b = None
        self.update()

    def set_chosen(self, chosen: set[str]) -> None:
        self.chosen = chosen
        self.box = None
        self.update()

    @property
    def is_ac(self) -> bool:
        return bool(self.result and self.result.get("analysis") == "ac")

    def active(self) -> list[dict[str, Any]]:
        if not self.result:
            return []
        return [s for s in self.result["series"] if s["expr"] in self.chosen and s["values"]]

    def auto_box(self) -> list[float]:
        assert self.result
        xs = self.result["scale"]
        if not xs:
            return [0, 1, -1, 1]
        x0, x1 = xs[0], xs[-1]
        if self.is_ac:
            x0 = max(x0, 1e-9)
            x1 = max(x1, x0 * 10)
        if x1 - x0 < 1e-18:
            x1 = x0 + 1
        y0, y1 = float("inf"), float("-inf")
        step = max(1, len(xs) // 2000)
        for s in self.active():
            for i in range(0, len(s["values"]), step):
                v = s["values"][i]
                if self.is_ac and self.db:
                    v = 20 * math.log10(max(v, 1e-12))
                if math.isfinite(v):
                    y0 = min(y0, v)
                    y1 = max(y1, v)
        if not math.isfinite(y0):
            y0, y1 = -1.0, 1.0
        if abs(y1 - y0) < 1e-12:
            y0 -= 0.5
            y1 += 0.5
        pad = (y1 - y0) * 0.08
        return [x0, x1, y0 - pad, y1 + pad]

    # ---------- 坐标 ----------
    M = (54, 10, 10, 24)   # left, top, right, bottom

    def _pw(self) -> float:
        return max(20, self.width() - self.M[0] - self.M[2])

    def _ph(self) -> float:
        return max(20, self.height() - self.M[1] - self.M[3])

    def _box(self) -> list[float]:
        # 必须缓存：paintEvent 里每个点都会调用 x_of/y_of，
        # 若每次都重算 auto_box（要扫全量数据），4000 点就会退化成 O(N²) 直接卡死。
        if self.box is None:
            self.box = self.auto_box()
        return self.box

    def x_of(self, v: float) -> float:
        b = self._box()
        if self.is_ac:
            a0 = math.log10(max(b[0], 1e-12))
            a1 = math.log10(max(b[1], 1e-12))
            a = math.log10(max(v, 1e-12))
            return self.M[0] + (a - a0) / max(1e-9, a1 - a0) * self._pw()
        return self.M[0] + (v - b[0]) / max(1e-12, b[1] - b[0]) * self._pw()

    def y_of(self, v: float) -> float:
        b = self._box()
        return self.M[1] + self._ph() - (v - b[2]) / max(1e-12, b[3] - b[2]) * self._ph()

    def x_at(self, px: float) -> float:
        b = self._box()
        f = (px - self.M[0]) / self._pw()
        if self.is_ac:
            a0 = math.log10(max(b[0], 1e-12))
            a1 = math.log10(max(b[1], 1e-12))
            return 10 ** (a0 + f * (a1 - a0))
        return b[0] + f * (b[1] - b[0])

    # ---------- 绘制 ----------
    def paintEvent(self, ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#ffffff"))
        p.setFont(self._font)
        if not self.result:
            p.setPen(QColor("#9ca3af"))
            p.drawText(self.rect(), Qt.AlignCenter, "运行仿真后在此查看波形")
            return

        b = self._box()
        plot = QRectF(self.M[0], self.M[1], self._pw(), self._ph())
        p.fillRect(plot, QColor("#ffffff"))

        # 网格
        p.setPen(QPen(QColor("#f1f3f7"), 1))
        for i in range(5):
            y = b[2] + (b[3] - b[2]) * i / 4
            yy = self.y_of(y)
            p.drawLine(QPointF(plot.left(), yy), QPointF(plot.right(), yy))
        for i in range(7):
            f = i / 6
            if self.is_ac:
                xv = 10 ** (math.log10(max(b[0], 1e-12)) +
                            f * (math.log10(max(b[1], 1e-12)) - math.log10(max(b[0], 1e-12))))
            else:
                xv = b[0] + (b[1] - b[0]) * f
            xx = self.x_of(xv)
            p.drawLine(QPointF(xx, plot.top()), QPointF(xx, plot.bottom()))

        # 坐标轴
        p.setPen(QPen(QColor("#9ca3af"), 1))
        p.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))
        p.drawLine(QPointF(plot.left(), plot.top()), QPointF(plot.left(), plot.bottom()))

        unit = "Hz" if self.is_ac else ("s" if self.result.get("analysis") == "tran" else "")
        yunit = "dB" if (self.is_ac and self.db) else "V"
        p.setPen(QColor("#6b7280"))
        for i in range(5):
            y = b[2] + (b[3] - b[2]) * i / 4
            p.drawText(QRectF(0, self.y_of(y) - 7, self.M[0] - 6, 14),
                       Qt.AlignRight | Qt.AlignVCenter, f"{y:.3g}")
        for i in range(7):
            f = i / 6
            if self.is_ac:
                xv = 10 ** (math.log10(max(b[0], 1e-12)) +
                            f * (math.log10(max(b[1], 1e-12)) - math.log10(max(b[0], 1e-12))))
            else:
                xv = b[0] + (b[1] - b[0]) * f
            p.drawText(QRectF(self.x_of(xv) - 36, plot.bottom() + 3, 72, 14),
                       Qt.AlignCenter, fmt_si(xv, unit, 3))

        # 曲线
        scale = self.result["scale"]
        for s in self.active():
            idx = self.result["series"].index(s)
            col = QColor(COLORS[idx % len(COLORS)])
            p.setPen(QPen(col, 1.0))
            target = max(300, int(self._pw() * 1.5))   # 每像素最多 1.5 个点
            step = max(1, len(scale) // target)
            pts = []
            for i in range(0, min(len(scale), len(s["values"])), step):
                v = s["values"][i]
                if self.is_ac and self.db:
                    v = 20 * math.log10(max(v, 1e-12))
                if not math.isfinite(v):
                    continue
                pts.append(QPointF(self.x_of(scale[i]), self.y_of(v)))
            if len(pts) > 1:
                p.drawPolyline(QPolygonF(pts))

        # 游标
        for cur, name, col in ((self.cur_a, "A", QColor("#111827")),
                               (self.cur_b, "B", QColor("#7c3aed"))):
            if cur is None:
                continue
            xx = self.x_of(cur)
            pen = QPen(col, 1)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(xx, plot.top()), QPointF(xx, plot.bottom()))
            p.setPen(col)
            p.drawText(QPointF(xx + 3, plot.top() + 11), f"{name} {fmt_si(cur, unit, 4)}")

        self._draw_readout(p, plot, unit, yunit)

    def _draw_readout(self, p: QPainter, plot: QRectF, unit: str, yunit: str) -> None:
        rows = []
        for cur, name in ((self.cur_a, "A"), (self.cur_b, "B")):
            if cur is None:
                continue
            rows.append((name, cur))
        if not rows:
            return
        lines = []
        for name, cur in rows:
            head = f"{name} {fmt_si(cur, unit, 4)}"
            vals = []
            for s in self.active()[:6]:
                v = self.value_at(s, cur)
                if v is None:
                    continue
                if self.is_ac and self.db:
                    vals.append(f"{20 * math.log10(max(v, 1e-12)):.1f}dB")
                else:
                    vals.append(fmt_si(v, yunit, 3))
            lines.append(head + "   " + " / ".join(vals))

        fm = p.fontMetrics()
        w = max(fm.horizontalAdvance(t) for t in lines) + 12
        h = fm.height() * len(lines) + 8
        r = QRectF(plot.right() - w - 6, plot.top() + 6, w, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 225))
        p.drawRoundedRect(r, 4, 4)
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor("#374151"))
        for i, t in enumerate(lines):
            p.drawText(QPointF(r.x() + 6, r.y() + fm.ascent() + 4 + i * fm.height()), t)

    # ---------- 读数 ----------
    def value_at(self, s: dict[str, Any], t: float) -> float | None:
        xs = self.result["scale"] if self.result else []
        if not xs:
            return None
        lo, hi = 0, len(xs) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if xs[mid] < t:
                lo = mid
            else:
                hi = mid
        i = lo if abs(xs[lo] - t) < abs(xs[hi] - t) else hi
        if i >= len(s["values"]):
            return None
        return s["values"][i]

    # ---------- 交互 ----------
    def wheelEvent(self, ev) -> None:  # noqa: N802
        if not self.result:
            return
        b = list(self._box())
        pos = ev.position()
        if pos.x() < self.M[0] or pos.x() > self.width() - self.M[2]:
            return
        f = 1 / 1.18 if ev.angleDelta().y() > 0 else 1.18
        if ev.modifiers() & Qt.ShiftModifier:
            yc = b[2] + (self.y_of_inv(pos.y())) * (b[3] - b[2])
            b[2] = yc + (b[2] - yc) * f
            b[3] = yc + (b[3] - yc) * f
        elif self.is_ac:
            a0, a1 = math.log10(max(b[0], 1e-12)), math.log10(max(b[1], 1e-12))
            xc = self.x_of_inv(pos.x())
            lx = math.log10(max(xc, 1e-12))
            b[0] = 10 ** (lx + (a0 - lx) * f)
            b[1] = 10 ** (lx + (a1 - lx) * f)
        else:
            xc = self.x_of_inv(pos.x())
            b[0] = xc + (b[0] - xc) * f
            b[1] = xc + (b[1] - xc) * f
        self.box = b
        self.update()

    def y_of_inv(self, py: float) -> float:
        return 1 - (py - self.M[1]) / self._ph()

    def x_of_inv(self, px: float) -> float:
        return self.x_at(px)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if not self.result:
            return
        pos = ev.position()
        if not (self.M[0] <= pos.x() <= self.width() - self.M[2] and
                self.M[1] <= pos.y() <= self.height() - self.M[3]):
            return
        if ev.button() == Qt.MiddleButton or (ev.button() == Qt.LeftButton and ev.modifiers() & Qt.AltModifier):
            self._drag = {"sx": pos.x(), "sy": pos.y(), "box": list(self._box())}
            return
        if ev.button() == Qt.LeftButton:
            t = self.x_at(pos.x())
            if ev.modifiers() & Qt.ShiftModifier:
                self.cur_b = t
            else:
                self.cur_a = t
            self.update()
        elif ev.button() == Qt.RightButton:
            self.cur_a = self.cur_b = None
            self.box = None
            self.update()

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if not self._drag:
            return
        b = list(self._drag["box"])
        dx = (ev.position().x() - self._drag["sx"]) / self._pw() * (b[1] - b[0])
        dy = (ev.position().y() - self._drag["sy"]) / self._ph() * (b[3] - b[2])
        b[0] -= dx
        b[1] -= dx
        b[2] += dy
        b[3] += dy
        self.box = b
        self.update()

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        self._drag = None


class WaveformPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.result: dict[str, Any] | None = None
        self.chosen: set[str] = set()
        self.plot = WavePlot()

        left = QVBoxLayout()
        left.setContentsMargins(6, 6, 6, 6)
        head = QHBoxLayout()
        self.title = QLabel("信号")
        self.btn_fit = QPushButton("自适应")
        self.btn_db = QPushButton("dB")
        self.btn_db.setCheckable(True)
        self.btn_ana = QPushButton("眼图/频谱")
        self.on_analyze = None
        self.btn_ana.clicked.connect(lambda: self.on_analyze() if self.on_analyze else None)
        for w in (self.title, self.btn_ana, self.btn_fit, self.btn_db):
            head.addWidget(w)
        head.addStretch(1)
        left.addLayout(head)
        self.list = QListWidget()
        self.list.setStyleSheet("QListWidget{font-size:11px;}")
        left.addWidget(self.list, 1)
        left_w = QWidget()
        left_w.setLayout(left)
        left_w.setFixedWidth(190)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(left_w)
        lay.addWidget(self.plot, 1)

        self.btn_fit.clicked.connect(self._fit)
        self.btn_db.toggled.connect(self._toggle_db)
        self.list.itemChanged.connect(self._item_changed)

    def set_result(self, result: dict[str, Any] | None) -> None:
        self.result = result
        self.list.blockSignals(True)
        self.list.clear()
        if result:
            for i, s in enumerate(result["series"]):
                it = QListWidgetItem(s["label"])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if s["expr"] in self.chosen else Qt.Unchecked)
                it.setForeground(QColor(COLORS[i % len(COLORS)]))
                it.setData(Qt.UserRole, s["expr"])
                self.list.addItem(it)
        self.list.blockSignals(False)
        self.plot.set_result(result, self.chosen)
        self.btn_db.setVisible(bool(result and result.get("analysis") == "ac"))

    def set_chosen(self, chosen: set[str]) -> None:
        self.chosen = chosen
        self.plot.set_chosen(chosen)

    def add_series(self, expr: str) -> None:
        self.chosen = set(self.chosen) | {expr}
        self._sync_checks()
        self.plot.set_chosen(self.chosen)

    def _sync_checks(self) -> None:
        self.list.blockSignals(True)
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in self.chosen else Qt.Unchecked)
        self.list.blockSignals(False)

    def _item_changed(self, item: QListWidgetItem) -> None:
        expr = item.data(Qt.UserRole)
        chk = item.checkState() == Qt.Checked
        if chk:
            self.chosen = set(self.chosen) | {expr}
        else:
            self.chosen = set(self.chosen) - {expr}
        self.plot.set_chosen(self.chosen)

    def _fit(self) -> None:
        self.plot.box = None
        self.plot.update()

    def _toggle_db(self, on: bool) -> None:
        self.plot.db = on
        self.plot.box = None
        self.plot.update()
