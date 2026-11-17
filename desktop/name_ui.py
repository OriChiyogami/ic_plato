"""连续网名模板：IN{i}、IN{i+1}、A{char(i)}。"""
from __future__ import annotations

import ast
import re
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout,
)

_PLACE = re.compile(r"\{([^{}]+)\}")


def _safe_int(expr: str, i: int) -> int:
    node = ast.parse(expr.strip(), mode="eval").body

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return int(n.value)
        if isinstance(n, ast.Name) and n.id == "i":
            return i
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod)):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            if b == 0:
                raise ValueError("除数为 0")
            return a // b if isinstance(n.op, ast.FloorDiv) else a % b
        raise ValueError("只支持整数、i、+ - * // %")

    return ev(node)


def _eval_placeholder(expr: str, i: int) -> str:
    raw = expr.strip()
    m = re.match(r"^char\((.*)\)$", raw, re.I)
    if m:
        # char(i) 以 A 为起点；char(65+i) 按显式 ASCII 值处理
        inner = m.group(1).strip()
        if inner == "i":
            v = 65 + i
        else:
            v = _safe_int(inner, i)
        return chr(max(0, min(0x10FFFF, v)))
    return str(_safe_int(raw, i))


def format_name_template(template: str, i: int) -> str:
    def sub(m):
        try:
            return _eval_placeholder(m.group(1), i)
        except Exception:  # noqa: BLE001
            return m.group(0)
    return _PLACE.sub(sub, template)


def is_template(text: str) -> bool:
    return bool(_PLACE.search(text or ""))


class LabelNameDialog(QDialog):
    def __init__(self, parent=None, initial: str = "OUT") -> None:
        super().__init__(parent)
        self.setWindowTitle("网名")
        self.resize(480, 240)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "可以直接写 <code>OUT</code>，也可以插入连续命名块："
            "<code>IN{i}</code> → IN0、IN1…；<code>A{char(i)}</code> → AA、AB…。"
            "连续模式下按 Esc 退出。")
        tip.setWordWrap(True)
        tip.setTextFormat(Qt.RichText)
        lay.addWidget(tip)
        form = QFormLayout()
        self.edit = QLineEdit(initial)
        form.addRow("节点名", self.edit)
        row = QHBoxLayout()
        b_i = QPushButton("插入 {i}")
        b_c = QPushButton("插入 {char(i)}")
        b_i.clicked.connect(lambda: self._insert("{i}"))
        b_c.clicked.connect(lambda: self._insert("{char(i)}"))
        row.addWidget(b_i)
        row.addWidget(b_c)
        row.addStretch(1)
        form.addRow("算法块", row)
        lay.addLayout(form)
        self.preview = QLabel("")
        self.preview.setStyleSheet("color:#475569;font-size:11px;")
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview)
        self.edit.textChanged.connect(self._update)
        self._update()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _insert(self, token: str) -> None:
        self.edit.insert(token)

    def _update(self) -> None:
        t = self.edit.text()
        if not is_template(t):
            self.preview.setText("单次网名；插入 {i} 或 {char(i)} 后自动连续。")
            return
        vals = [format_name_template(t, i) for i in (0, 1, 2)]
        self.preview.setText("预览：" + " → ".join(vals))

    def value(self) -> str:
        return self.edit.text().strip()

    def template(self) -> bool:
        return is_template(self.value())
