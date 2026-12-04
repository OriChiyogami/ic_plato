"""AI 修改审阅：左右两幅电路、红绿高亮差异、两边各自仿真、应用或放弃。"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .canvas import SchematicCanvas
from .core import Workspace
from .waveform import WaveformPanel

MONO = QFont("Consolas", 9)


class _Pane(QWidget):
    """一侧电路：标题 + 画布 + 运行按钮 + 状态。"""

    def __init__(self, ws: Workspace, title: str, subtitle: str) -> None:
        super().__init__()
        self.ws = ws
        self.run_id: str | None = None
        self.result: dict[str, Any] | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        head = QHBoxLayout()
        t = QLabel(title)
        t.setStyleSheet("font-weight:600;font-size:13px;")
        s = QLabel(subtitle)
        s.setStyleSheet("color:#6b7280;font-size:11px;")
        head.addWidget(t)
        head.addWidget(s)
        head.addStretch(1)
        lay.addLayout(head)

        self.canvas = SchematicCanvas(ws)
        self.canvas.read_only = True
        self.canvas.set_tool({"kind": "select"})
        lay.addWidget(self.canvas, 1)

        bar = QHBoxLayout()
        self.btn_op = QPushButton("运行 OP")
        self.btn_tran = QPushButton("运行瞬态")
        self.status = QLabel("未仿真")
        self.status.setStyleSheet("color:#6b7280;font-size:11px;")
        bar.addWidget(self.btn_op)
        bar.addWidget(self.btn_tran)
        bar.addWidget(self.status, 1)
        lay.addLayout(bar)

    def set_circuit(self, doc, view, highlight) -> None:
        self.canvas.set_override(doc, view, highlight)

    def run(self, analysis: str, on_done) -> None:
        if self.result is None:
            pass
        doc = self.canvas.doc
        self.status.setText("运行中…")
        self.status.setStyleSheet("color:#2563eb;font-size:11px;")
        self.run_id = self.ws.simulate_doc(doc, analysis, {})
        self._on_done = on_done
        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def _poll(self) -> None:
        info = self.ws.sim_info(self.run_id) if self.run_id else None
        if not info:
            return
        st = info["status"]
        if st in ("queued", "running"):
            return
        self._timer.stop()
        if st != "done":
            self.status.setText(f"{st}：{(info.get('error') or '')[:80]}")
            self.status.setStyleSheet("color:#b91c1c;font-size:11px;")
            return
        self.result = self.ws.sim_result(self.run_id)
        self.canvas.set_op(self.result.get("op") if self.result else None, True)
        self._on_done(self, self.result)
        a = self.result["analysis"].upper() if self.result else ""
        n = len(self.result["scale"]) if self.result else 0
        self.status.setText(f"{a} 完成 · {n} 点")
        self.status.setStyleSheet("color:#047857;font-size:11px;")


class ReviewDialog(QDialog):
    def __init__(self, ws: Workspace, review: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.review = review
        self.project_id = ws.project.id
        self.setWindowTitle("AI 修改审阅")
        self.resize(1420, 860)

        try:
            proposed, applied, diff = ws.proposal(review["ops"])
        except Exception as e:  # noqa: BLE001
            proposed, applied, diff = None, None, {"summary": f"无法试算：{e}"}
        self.proposed = proposed
        self.diff = diff

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        # 顶部
        head = QHBoxLayout()
        title = QLabel("AI 提出了修改")
        title.setStyleSheet("font-size:15px;font-weight:700;")
        sub = QLabel(diff.get("summary", ""))
        sub.setStyleSheet("color:#6b7280;")
        head.addWidget(title)
        head.addWidget(sub)
        head.addStretch(1)
        self.btn_apply = QPushButton("应用这些修改")
        self.btn_apply.setProperty("kind", "primary")
        self.btn_reject = QPushButton("放弃")
        self.btn_apply.clicked.connect(lambda: self._close(True))
        self.btn_reject.clicked.connect(lambda: self._close(False))
        head.addWidget(self.btn_apply)
        head.addWidget(self.btn_reject)
        root.addLayout(head)

        # 两幅电路
        split = QSplitter(Qt.Horizontal)
        self.left = _Pane(ws, "当前电路", f"v{ws.version}")
        self.right = _Pane(ws, "AI 提案", "尚未应用")
        split.addWidget(self.left)
        split.addWidget(self.right)
        split.setSizes([700, 700])
        root.addWidget(split, 1)

        # 差异列表
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["变更", "细节"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMaximumHeight(120)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table)

        # 波形（后跑哪边就显示哪边）
        self.wave_title = QLabel("仿真结果")
        self.wave_title.setStyleSheet("color:#6b7280;font-size:11px;")
        self.wave = WaveformPanel()
        self.wave.setMaximumHeight(190)
        root.addWidget(self.wave_title)
        root.addWidget(self.wave)
        self.wave.hide()
        self.wave_title.hide()

        self._fill_diff()
        self._build_circuits()

        self.left.btn_op.clicked.connect(lambda: self.left.run("op", self._on_result))
        self.left.btn_tran.clicked.connect(lambda: self.left.run("tran", self._on_result))
        self.right.btn_op.clicked.connect(lambda: self.right.run("op", self._on_result))
        self.right.btn_tran.clicked.connect(lambda: self.right.run("tran", self._on_result))

    # ---------- 构建 ----------
    def _sets(self, key: str) -> set[str]:
        return {x["id"] for x in self.diff.get("devices", {}).get(key, [])}

    def _build_circuits(self) -> None:
        from app.connectivity import build_view

        cur_doc = self.ws.doc
        cur_view = build_view(cur_doc)
        removed = self._sets("removed")
        changed_d = self._sets("changed")
        added = self._sets("added")
        moved = {x["id"] for x in self.diff.get("devices", {}).get("moved", [])}
        w_added = {x["id"] for x in self.diff.get("wires", {}).get("added", [])}
        w_removed = {x["id"] for x in self.diff.get("wires", {}).get("removed", [])}

        self.left.set_circuit(cur_doc, cur_view, {
            "removed": removed, "changed": changed_d, "added": set(),
        })
        if self.proposed is not None:
            self.right.set_circuit(self.proposed, build_view(self.proposed), {
                "added": added, "changed": changed_d | moved, "removed": set(),
            })

        # 差异表
        rows: list[tuple[str, str, str]] = []
        for d in self.diff.get("devices", {}).get("added", []):
            rows.append(("＋ 器件", f"{d['name']} ({d['type']})", "#047857"))
        for d in self.diff.get("devices", {}).get("removed", []):
            rows.append(("－ 器件", f"{d['name']} ({d['type']})", "#b91c1c"))
        for d in self.diff.get("devices", {}).get("changed", []):
            parts = []
            for k, v in d["changes"].items():
                if k == "params":
                    parts += [f"{pk}: {pv['from']} → {pv['to']}" for pk, pv in v.items()]
                else:
                    parts.append(f"{k}: {v['from']} → {v['to']}")
            rows.append((f"改 {d['name']}", "; ".join(parts), "#b45309"))
        for m in self.diff.get("devices", {}).get("moved", []):
            rows.append((f"移动 {m['name']}", "位置变化", "#6b7280"))
        if self.diff.get("wires", {}).get("added"):
            rows.append(("＋ 导线", f"{len(self.diff['wires']['added'])} 条", "#047857"))
        if self.diff.get("wires", {}).get("removed"):
            rows.append(("－ 导线", f"{len(self.diff['wires']['removed'])} 条", "#b91c1c"))
        for lb in self.diff.get("labels", {}).get("added", []):
            rows.append(("＋ 标签", lb["text"], "#047857"))
        for lb in self.diff.get("labels", {}).get("removed", []):
            rows.append(("－ 标签", lb["text"], "#b91c1c"))

        self.table.setRowCount(0)
        for a, b, col in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            i1, i2 = QTableWidgetItem(a), QTableWidgetItem(b)
            i1.setForeground(QColor(col))
            i2.setForeground(QColor(col))
            self.table.setItem(r, 0, i1)
            self.table.setItem(r, 1, i2)

    def _fill_diff(self) -> None:
        pass

    # ---------- 仿真结果 ----------
    def _on_result(self, pane: _Pane, result: dict[str, Any]) -> None:
        title = "左侧：当前电路" if pane is self.left else "右侧：AI 提案"
        self.wave_title.setText(f"仿真结果 · {title} · {result['analysis'].upper()}")
        self.wave_title.show()
        if result["analysis"] == "op":
            self.wave.hide()
            return
        self.wave.set_chosen({s["expr"] for s in result["series"] if s["kind"] == "voltage"
                              and s["expr"].startswith("v(")} or
                             {s["expr"] for s in result["series"][:2]})
        self.wave.set_result(result)
        self.wave.show()

    # ---------- 结束 ----------
    def _close(self, ok: bool) -> None:
        try:
            self.ws.approve(self.review["id"], ok, self.project_id)
        except ValueError as exc:
            QMessageBox.warning(self, "审阅未生效", str(exc))
            self.reject()
            return
        self.accept() if ok else self.reject()
