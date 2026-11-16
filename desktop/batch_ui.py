"""并发批量仿真：分析 × 工艺角，多进程并行跑，结果汇总成一张表。

每个仿真都是独立的 ngspice 进程，所以并行数 > 1 时能真正吃满多核；
UI 只轮询内存里的任务状态，不参与计算。
"""
from __future__ import annotations

import os
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QProgressBar, QPushButton, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import core  # noqa: F401  确保 backend 在 sys.path 上

from app.main import registry  # noqa: E402

ANALYSES = [("op", "OP 工作点"), ("tran", "瞬态"), ("ac", "AC 小信号")]


def available_corners() -> list[str]:
    out: list[str] = []
    for lib in registry.libs.values():
        if lib.kind != "model":
            continue
        for name in registry.corner_names(lib.id):
            if name not in out:
                out.append(name)
    return out or ["tt"]


class BatchDialog(QDialog):
    def __init__(self, ws, settings: dict[str, Any],
                 default_analysis: str = "tran", parallel: int = 0,
                 open_cb: Callable[[str], None] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.settings = settings
        self.open_cb = open_cb
        self.batch = None

        self.setWindowTitle("并发批量仿真（分析 × 工艺角）")
        self.resize(720, 560)
        v = QVBoxLayout(self)

        top = QHBoxLayout()
        b_ana = QGroupBox("分析")
        ga = QGridLayout(b_ana)
        self.ana_boxes: dict[str, QCheckBox] = {}
        for i, (key, label) in enumerate(ANALYSES):
            cb = QCheckBox(label)
            cb.setChecked(key == default_analysis)
            self.ana_boxes[key] = cb
            ga.addWidget(cb, i // 2, i % 2)
        top.addWidget(b_ana, 3)

        b_cor = QGroupBox("工艺角")
        gc = QGridLayout(b_cor)
        self.corner_boxes: dict[str, QCheckBox] = {}
        for i, name in enumerate(available_corners()):
            cb = QCheckBox(name)
            cb.setChecked(True)
            self.corner_boxes[name] = cb
            gc.addWidget(cb, i // 3, i % 3)
        top.addWidget(b_cor, 2)

        b_par = QGroupBox("并发")
        gp = QVBoxLayout(b_par)
        self.spin = QSpinBox()
        cpu = os.cpu_count() or 4
        self.spin.setRange(1, max(1, cpu))
        self.spin.setValue(parallel or min(4, max(1, cpu)))
        self.spin.setSuffix(f" / {cpu} 核")
        gp.addWidget(self.spin)
        gp.addWidget(QLabel("每个任务一个 ngspice 进程"))
        top.addWidget(b_par, 2)
        v.addLayout(top)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["分析", "工艺角", "状态", "指标", "任务"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.itemDoubleClicked.connect(self._open_row)
        v.addWidget(self.table, 1)

        self.bar = QProgressBar()
        self.bar.setValue(0)
        v.addWidget(self.bar)

        h = QHBoxLayout()
        self.btn_run = QPushButton("开始并发")
        self.btn_run.setProperty("kind", "primary")
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setEnabled(False)
        self.btn_close = QPushButton("关闭")
        self.btn_run.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_close.clicked.connect(self.reject)
        h.addWidget(self.btn_run, 2)
        h.addWidget(self.btn_stop, 1)
        h.addStretch(1)
        h.addWidget(self.btn_close, 1)
        v.addLayout(h)

        self.tip = QLabel("双击某一行可把该结果载入主窗口的波形面板。")
        self.tip.setStyleSheet("color:#6b7280;font-size:11px;")
        v.addWidget(self.tip)

        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._refresh)

    # ------------------------------------------------------------------
    def _start(self) -> None:
        analyses = [k for k, cb in self.ana_boxes.items() if cb.isChecked()]
        corners = [n for n, cb in self.corner_boxes.items() if cb.isChecked()]
        if not analyses or not corners:
            self.tip.setText("至少选一个分析和一种工艺角。")
            return
        self.batch = self.ws.start_batch(analyses, corners, self.settings,
                                         parallel=self.spin.value())
        self.table.setRowCount(len(self.batch.runs))
        for i, r in enumerate(self.batch.runs):
            self.table.setItem(i, 0, QTableWidgetItem(r.analysis.upper()))
            self.table.setItem(i, 1, QTableWidgetItem(r.corner or "默认"))
            self.table.setItem(i, 2, QTableWidgetItem("排队"))
        self.bar.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.timer.start()

    def _stop(self) -> None:
        if self.batch:
            self.batch.cancel()
            self.tip.setText("已请求停止（正在运行的进程会被终止）。")
            self._refresh()

    def _refresh(self) -> None:
        b = self.batch
        if not b:
            return
        for i, r in enumerate(b.runs):
            st = {"queued": "排队", "preparing": "准备", "running": "运行中",
                  "done": "完成", "failed": "失败", "cancelled": "已停止"}.get(r.state, r.state)
            self.table.setItem(i, 2, QTableWidgetItem(st))
            self.table.setItem(i, 3, QTableWidgetItem(r.metric or r.error[:60]))
            self.table.setItem(i, 4, QTableWidgetItem(r.run_id or ""))
            color = {"done": "#047857", "failed": "#b91c1c",
                     "cancelled": "#6b7280"}.get(r.state)
            if color:
                for c in (2,):
                    it = self.table.item(i, c)
                    if it:
                        it.setForeground(QColor(color))
        self.bar.setMaximum(max(1, b.total))
        self.bar.setValue(b.done_count)
        self.tip.setText(f"完成 {b.done_count}/{b.total} · 并发 {self.spin.value()} · "
                         "双击结果行可载入波形")
        if b.finished:
            self.timer.stop()
            self.btn_run.setEnabled(True)
            self.btn_stop.setEnabled(False)

    def _open_row(self, item: QTableWidgetItem) -> None:
        r = self.batch.runs[item.row()] if self.batch else None
        if r and r.run_id and r.state == "done" and self.open_cb:
            self.open_cb(r.run_id)

    def closeEvent(self, ev) -> None:  # noqa: N802
        if self.batch and not self.batch.finished:
            self.batch.cancel()
        super().closeEvent(ev)
