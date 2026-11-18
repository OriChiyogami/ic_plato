"""结果分析：眼图 / 频谱 / 统计（复用后端 postproc 的同一套算法）。"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import core  # noqa: F401  确保 backend 在 sys.path 上

from app import postproc  # noqa: E402
from app.units import parse_value  # noqa: E402

from .canvas import fmt_si

COL = [QColor("#e11d48"), QColor("#2563eb"), QColor("#059669"), QColor("#d97706"),
       QColor("#7c3aed"), QColor("#0891b2")]


def _pen(c: QColor, w: float = 1.2) -> QPen:
    p = QPen(c, w)
    p.setCosmetic(True)
    p.setCapStyle(Qt.RoundCap)
    return p


class _Plot(QWidget):
    """通用坐标绘图：可画多条折线，支持对数 X。"""

    M = (58, 12, 14, 26)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.series: list[tuple[list[float], list[float], QColor]] = []
        self.xlog = False
        self.xlabel = ""
        self.ylabel = ""
        self.title = ""
        self.box: list[float] | None = None
        self._font = QFont("Microsoft YaHei UI", 7)
        self.setMinimumHeight(280)

    def set_data(self, series, box=None, xlog=False, xlabel="", ylabel="", title="") -> None:
        self.series = series
        self.box = box
        self.xlog = xlog
        self.xlabel = xlabel
        self.ylabel = ylabel
        self.title = title
        self.update()

    def _bounds(self):
        if self.box:
            return self.box
        xs, ys = [], []
        for x, y, _c in self.series:
            xs += [v for v in x if math.isfinite(v)]
            ys += [v for v in y if math.isfinite(v)]
        if not xs or not ys:
            return [0, 1, -1, 1]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        if x1 - x0 < 1e-15:
            x1 = x0 + 1
        if y1 - y0 < 1e-15:
            y0, y1 = y0 - 1, y1 + 1
        pad = (y1 - y0) * 0.06
        return [x0, x1, y0 - pad, y1 + pad]

    def x_of(self, v: float, b) -> float:
        pw = self.width() - self.M[0] - self.M[2]
        if self.xlog:
            a0, a1 = math.log10(max(b[0], 1e-12)), math.log10(max(b[1], 1e-12))
            a = math.log10(max(v, 1e-12))
            return self.M[0] + (a - a0) / max(1e-9, a1 - a0) * pw
        return self.M[0] + (v - b[0]) / max(1e-12, b[1] - b[0]) * pw

    def y_of(self, v: float, b) -> float:
        ph = self.height() - self.M[1] - self.M[3]
        return self.M[1] + ph - (v - b[2]) / max(1e-12, b[3] - b[2]) * ph

    def paintEvent(self, ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#ffffff"))
        p.setFont(self._font)
        b = self._bounds()
        plot = QRectF(self.M[0], self.M[1], self.width() - self.M[0] - self.M[2],
                      self.height() - self.M[1] - self.M[3])
        if not self.series:
            p.setPen(QColor("#9ca3af"))
            p.drawText(self.rect(), Qt.AlignCenter, "选择信号后点「计算」")
            return
        p.setPen(QPen(QColor("#f1f3f7"), 1))
        for i in range(5):
            y = b[2] + (b[3] - b[2]) * i / 4
            p.drawLine(QPointF(plot.left(), self.y_of(y, b)), QPointF(plot.right(), self.y_of(y, b)))
        p.setPen(QPen(QColor("#cbd5e1"), 1))
        p.drawLine(plot.bottomLeft(), plot.bottomRight())
        p.drawLine(plot.topLeft(), plot.bottomLeft())
        p.setPen(QColor("#6b7280"))
        for i in range(5):
            y = b[2] + (b[3] - b[2]) * i / 4
            p.drawText(QRectF(0, self.y_of(y, b) - 7, self.M[0] - 6, 14),
                       Qt.AlignRight | Qt.AlignVCenter, fmt_si(y, "", 3))
        for i in range(6):
            f = i / 5
            if self.xlog:
                xv = 10 ** (math.log10(max(b[0], 1e-12)) + f * (math.log10(max(b[1], 1e-12))
                                                                - math.log10(max(b[0], 1e-12))))
            else:
                xv = b[0] + (b[1] - b[0]) * f
            p.drawText(QRectF(self.x_of(xv, b) - 40, plot.bottom() + 4, 80, 14),
                       Qt.AlignCenter, fmt_si(xv, "", 3))
        for x, y, c in self.series:
            pts = [QPointF(self.x_of(xi, b), self.y_of(yi, b))
                   for xi, yi in zip(x, y) if math.isfinite(yi)]
            if len(pts) > 1:
                p.setPen(_pen(c, 1.0))
                p.drawPolyline(QPolygonF(pts))
        p.setPen(QColor("#94a3b8"))
        if self.xlabel:
            p.drawText(QRectF(plot.left(), self.height() - 16, plot.width(), 14),
                       Qt.AlignCenter, self.xlabel)
        if self.title:
            p.setPen(QColor("#334155"))
            p.drawText(QPointF(plot.left() + 4, plot.top() + 2), self.title)


class AnalysisDialog(QDialog):
    def __init__(self, result: dict[str, Any], parent=None,
                 request: dict[str, Any] | None = None) -> None:
        super().__init__(parent)
        self.result = result
        self.request = dict(request or {})
        self.setWindowTitle("结果分析 — 眼图 / 频谱 / 统计")
        self.resize(1040, 720)

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("信号"))
        self.sig = QComboBox()
        best, best_span = 0, -1.0
        for i, s in enumerate(result.get("series", [])):
            self.sig.addItem(s["label"], s["expr"])
            vals = s.get("values") or []
            span = (max(vals) - min(vals)) if len(vals) > 1 else 0.0
            if span > best_span:      # 默认选"变化最大"的信号，避免一上来是常量电源
                best, best_span = i, span
        if self.sig.count():
            self.sig.setCurrentIndex(best)
        want = self.request.get("signal") or self.request.get("expr")
        if want:
            for i in range(self.sig.count()):
                if self.sig.itemData(i) == want or self.sig.itemText(i) == want:
                    self.sig.setCurrentIndex(i)
                    break
        top.addWidget(self.sig, 2)
        self.btn = QPushButton("计算")
        self.btn.setProperty("kind", "primary")
        self.btn.clicked.connect(self._compute)
        top.addWidget(self.btn)
        top.addStretch(1)
        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#6b7280;font-size:11px;")
        top.addWidget(self.hint)
        root.addLayout(top)

        self.tabs = QTabWidget()
        # 眼图
        eye = QWidget()
        ev = QVBoxLayout(eye)
        row = QHBoxLayout()
        row.addWidget(QLabel("码元周期"))
        period_text = self.request.get("ui")
        if not period_text and self.request.get("bit_rate"):
            period_text = str(1.0 / float(self.request["bit_rate"]))
        self.period = QLineEdit(str(period_text or "2n"))
        self.period.setFixedWidth(90)
        row.addWidget(self.period)
        row.addWidget(QLabel("偏移"))
        self.offset = QLineEdit(str(self.request.get("offset") or "0"))
        self.offset.setFixedWidth(90)
        row.addWidget(self.offset)
        row.addWidget(QLabel("叠加条数"))
        self.count = QSpinBox()
        self.count.setRange(5, 400)
        self.count.setValue(int(self.request.get("count") or 120))
        row.addWidget(self.count)
        row.addStretch(1)
        ev.addLayout(row)
        self.eye_plot = _Plot()
        ev.addWidget(self.eye_plot, 1)
        self.tabs.addTab(eye, "眼图")

        # 频谱
        sp = QWidget()
        sv = QVBoxLayout(sp)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("窗函数"))
        self.win = QComboBox()
        self.win.addItems(["hann", "none"])
        row2.addWidget(self.win)
        row2.addStretch(1)
        sv.addLayout(row2)
        self.fft_plot = _Plot()
        sv.addWidget(self.fft_plot, 1)
        self.tabs.addTab(sp, "频谱")

        # 统计
        st = QWidget()
        stv = QVBoxLayout(st)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["指标", "值"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        stv.addWidget(self.table, 1)
        self.tabs.addTab(st, "统计 / 测量")

        root.addWidget(self.tabs, 1)

        if result.get("measures"):
            lab = QLabel("仿真内 .meas 结果：" + "；".join(
                f"{k}={v.get('value')}" for k, v in result["measures"].items()))
            lab.setStyleSheet("color:#047857;font-size:11px;")
            root.addWidget(lab)
        self.tabs.currentChanged.connect(lambda _i: self._compute())
        self._compute()

    # ---------- 计算 ----------
    def _data(self):
        expr = self.sig.currentData()
        s = next((x for x in self.result["series"] if x["expr"] == expr), None)
        if not s:
            return None, None
        return self.result["scale"], s["values"]

    def _num(self, w: QLineEdit, default: float) -> float:
        try:
            return float(parse_value(w.text().strip()))
        except Exception:  # noqa: BLE001
            return default

    def _compute(self) -> None:
        scale, vals = self._data()
        if not scale:
            return
        idx = self.tabs.currentIndex()
        try:
            if idx == 0:
                period = self._num(self.period, 1e-9)
                start = None
                stop = None
                try:
                    if self.request.get("start") is not None:
                        start = float(parse_value(str(self.request["start"])))
                    if self.request.get("stop") is not None:
                        stop = float(parse_value(str(self.request["stop"])))
                except Exception:  # noqa: BLE001
                    start = stop = None
                d = postproc.eye(scale, vals, period, self._num(self.offset, 0.0),
                                 self.count.value(), start=start, stop=stop)
                series = [([pt[0] for pt in tr], [pt[1] for pt in tr],
                           COL[i % len(COL)]) for i, tr in enumerate(d["traces"])]
                self.eye_plot.set_data(
                    series, box=[0, period, d["levels"]["low"] - 0.05, d["levels"]["high"] + 0.05],
                    xlabel=f"相位（0~{fmt_si(period,'s',3)}）",
                    title=f"{len(d['traces'])} 条轨迹 · 交叉点 {len(d['crossings'])} 个")
                extra = ""
                try:
                    if self.request.get("reference"):
                        met = postproc.reference_eye_metrics(
                            scale, vals, ui=period,
                            reference_index=int(self.request.get("reference_index", 0)),
                            valid_bits=int(self.request.get("valid_bits", 127)),
                            sample_phase_ui=float(self.request.get("sample_phase_ui", 0.0)),
                            polarity=int(self.request.get("polarity", 1)),
                            start=start, stop=stop, phases=64)
                    else:
                        met = postproc.eye_metrics(
                            scale, vals, ui=period, offset=self._num(self.offset, 0.0),
                            start=start, stop=stop, phases=64)
                    extra = (f" · 眼高 {met['eye_height']*1e3:.1f} mV"
                             f" · 摆幅 {met['swing']*1e3:.1f} mV"
                             f" · 匹配 {met['matched_bits']}/{met['valid_bits']}")
                except Exception as _e:  # noqa: BLE001
                    extra = ""
                self.hint.setText(
                    f"低/高电平 {d['levels']['low']:.3f} / {d['levels']['high']:.3f} V{extra}")
            elif idx == 1:
                d = postproc.fft(scale, vals, self.win.currentText())
                series = [([f for f in d["freq"][1:]], [m for m in d["mag_db"][1:]], COL[1])]
                self.fft_plot.set_data(series, xlog=True, xlabel="频率 (Hz)", ylabel="dB",
                                       title=f"基波 ≈ {fmt_si(d['f0'],'Hz',3)} · THD ≈ {d['thd']:.1f}%")
                self.hint.setText(f"nfft={d['nfft']}")
            else:
                d = postproc.stats(scale, vals)
                rows = [("最小值", fmt_si(d["min"], "V", 4)), ("最大值", fmt_si(d["max"], "V", 4)),
                        ("均值", fmt_si(d["mean"], "V", 4)), ("RMS", fmt_si(d["rms"], "V", 4)),
                        ("峰峰值", fmt_si(d["pp"], "V", 4)),
                        ("上升时间 10–90%", fmt_si(d["rise"], "s", 3) if d["rise"] else "—"),
                        ("下降时间 10–90%", fmt_si(d["fall"], "s", 3) if d["fall"] else "—"),
                        ("首次过中点时刻", fmt_si(d["delay"], "s", 3) if d["delay"] is not None else "—"),
                        ("过冲", f"{d['overshoot_pct']:.1f} %"),
                        ("过中点次数", str(d["n_cross"]))]
                self.table.setRowCount(0)
                for k, v in rows:
                    r = self.table.rowCount()
                    self.table.insertRow(r)
                    self.table.setItem(r, 0, QTableWidgetItem(k))
                    self.table.setItem(r, 1, QTableWidgetItem(v))
                self.hint.setText("10–90% 边沿、过冲均按当前信号自动估计")
        except Exception as e:  # noqa: BLE001
            self.hint.setText(f"计算出错：{e}")
