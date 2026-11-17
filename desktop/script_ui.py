"""AI 自定义仿真脚本编辑器。

脚本格式 ic_plato.simscript/1：分析类型 + 设置 + 采集向量 + .meas/control + 绘图指令。
"""
from __future__ import annotations

import json
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QPushButton, QVBoxLayout,
)

from .core import Workspace
from .panels import MONO

TEMPLATE = {
    "format": "ic_plato.simscript/1",
    "name": "my_sim",
    "title": "我的自定义仿真",
    "analysis": "tran",
    "settings": {
        "tran_step": "5p",
        "tran_stop": "2n",
        "temperature": 27,
    },
    "vectors": [
        {"expr": "v(out)", "label": "VOUT", "kind": "voltage"},
    ],
    "measures": [],
    "control": [],
    "plots": [
        {"kind": "wave", "title": "输出波形", "y": ["VOUT"]},
    ],
}


class ScriptDialog(QDialog):
    def __init__(self, ws: Workspace, run_cb: Callable[[dict], None], parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.run_cb = run_cb
        self.setWindowTitle("自定义仿真脚本（AI 可写）")
        self.resize(820, 620)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("已保存脚本"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(220)
        self.combo.currentTextChanged.connect(self._load)
        top.addWidget(self.combo, 1)
        b_new = QPushButton("新建")
        b_del = QPushButton("删除")
        b_new.clicked.connect(self._new)
        b_del.clicked.connect(self._delete)
        top.addWidget(b_new)
        top.addWidget(b_del)
        lay.addLayout(top)

        self.editor = QPlainTextEdit()
        self.editor.setFont(MONO)
        self.editor.setPlainText(json.dumps(TEMPLATE, indent=2, ensure_ascii=False))
        lay.addWidget(self.editor, 1)

        tip = QLabel(
            "vectors 里写 ngspice 表达式（v(out)、@m1[id]、i(v1)…）；"
            "measures 写 .meas 语句；control 追加到 .control；plots 是给界面绘图的提示。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        lay.addWidget(tip)

        self.status = QLabel("")
        self.status.setStyleSheet("font-size:11px;color:#475569;")
        lay.addWidget(self.status)

        bottom = QHBoxLayout()
        b_save = QPushButton("保存到工程")
        b_save.clicked.connect(self._save)
        b_run = QPushButton("运行仿真")
        b_run.setProperty("kind", "primary")
        b_run.clicked.connect(self._run)
        b_close = QPushButton("关闭")
        b_close.clicked.connect(self.reject)
        bottom.addWidget(b_save)
        bottom.addWidget(b_run)
        bottom.addStretch(1)
        bottom.addWidget(b_close)
        lay.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        cur = self.combo.currentText()
        self.combo.blockSignals(True)
        self.combo.clear()
        for item in self.ws.project.list_sim_scripts():
            self.combo.addItem(item["name"])
        if cur:
            idx = self.combo.findText(cur)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)

    def _load(self, name: str) -> None:
        if not name:
            return
        data = self.ws.project.load_sim_script(name)
        if data:
            self.editor.setPlainText(json.dumps(data, indent=2, ensure_ascii=False))
            self.status.setText(f"已载入 {name}.json")

    def _new(self) -> None:
        data = dict(TEMPLATE)
        data["name"] = "my_sim"
        self.editor.setPlainText(json.dumps(data, indent=2, ensure_ascii=False))
        self.status.setText("新脚本：保存时会用 name 字段作为文件名")

    def _parse(self) -> dict | None:
        try:
            data = json.loads(self.editor.toPlainText())
        except json.JSONDecodeError as e:
            QMessageBox.warning(self, "JSON 错误", f"{e.line} 行 {e.col}: {e.msg}")
            return None
        if not isinstance(data, dict):
            QMessageBox.warning(self, "脚本错误", "脚本必须是 JSON 对象")
            return None
        if data.get("analysis") not in ("op", "tran", "ac", "dc", "noise", "xf"):
            QMessageBox.warning(self, "脚本错误", "analysis 必须是 op/tran/ac/dc/noise/xf")
            return None
        return data

    def _save(self) -> None:
        data = self._parse()
        if not data:
            return
        name = str(data.get("name") or self.combo.currentText() or "my_sim")
        path = self.ws.project.save_sim_script(name, data)
        self.refresh()
        self.status.setText(f"已保存 {path.name}")
        self.combo.setCurrentText(name)

    def _delete(self) -> None:
        name = self.combo.currentText()
        if not name:
            return
        if QMessageBox.question(self, "删除脚本", f"删除 {name}.json？") != QMessageBox.Yes:
            return
        self.ws.project.delete_sim_script(name)
        self.refresh()
        self.status.setText(f"已删除 {name}")

    def _run(self) -> None:
        data = self._parse()
        if not data:
            return
        self.run_cb(data)
        self.status.setText(f"已启动：{data.get('name') or 'custom'}")
