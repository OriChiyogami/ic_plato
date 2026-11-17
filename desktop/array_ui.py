"""规则阵列与线束对话框。"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
    QMessageBox, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QHBoxLayout,
)

from app.arrays import ArrayExprError, evaluate, format_param


class ArrayDialog(QDialog):
    """以选中器件为基准，按 i 表达式批量复制。"""

    def __init__(self, device, parent=None) -> None:
        super().__init__(parent)
        self.device = device
        self.setWindowTitle(f"创建阵列 — 以 {device.name} 为基准")
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "i 从 0 开始。表达式可写 <code>(1+i)*1u</code>、<code>30n</code>、"
            "<code>i*2p</code>；留空表示全组统一使用基准值。<br>"
            "阵列只同步参数/模型，器件在画布上的位置仍可自由移动。")
        tip.setWordWrap(True)
        tip.setTextFormat(Qt.RichText)
        lay.addWidget(tip)

        form = QFormLayout()
        self.name = QLineEdit(f"{device.name}_阵列")
        self.count = QSpinBox()
        self.count.setRange(2, 256)
        self.count.setValue(4)
        self.pitch_x = QDoubleSpinBox()
        self.pitch_x.setRange(-2000, 2000)
        self.pitch_x.setDecimals(1)
        self.pitch_x.setValue(120)
        self.pitch_x.setSuffix(" px")
        self.pitch_y = QDoubleSpinBox()
        self.pitch_y.setRange(-2000, 2000)
        self.pitch_y.setDecimals(1)
        self.pitch_y.setValue(0)
        self.pitch_y.setSuffix(" px")
        self.pattern = QLineEdit("{base}_{i}")
        form.addRow("阵列名称", self.name)
        form.addRow("数量 n", self.count)
        form.addRow("X 间距", self.pitch_x)
        form.addRow("Y 间距", self.pitch_y)
        form.addRow("命名模板", self.pattern)
        lay.addLayout(form)

        lay.addWidget(QLabel("参数规则（表达式里可用 i）"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["参数", "基准值", "i 表达式（留空=统一）"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(220)
        skip = {"waveform"}
        for key, value in device.params.items():
            if key in skip:
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(key))
            self.table.setItem(row, 1, QTableWidgetItem(str(value)))
            self.table.setItem(row, 2, QTableWidgetItem(""))
        lay.addWidget(self.table, 1)

        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("color:#475569;font-size:11px;")
        lay.addWidget(self.preview)
        self.count.valueChanged.connect(self._update_preview)
        self.table.itemChanged.connect(lambda *_: self._update_preview())
        self._update_preview()

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def expressions(self) -> dict[str, str]:
        out = {}
        for row in range(self.table.rowCount()):
            key = self.table.item(row, 0).text().strip()
            expr = (self.table.item(row, 2).text() if self.table.item(row, 2) else "").strip()
            if key and expr:
                out[key] = expr
        return out

    def _update_preview(self) -> None:
        exprs = self.expressions()
        try:
            values = []
            for i in (0, 1, max(2, self.count.value() - 1)):
                parts = []
                for key, expr in exprs.items():
                    parts.append(f"{key}={format_param(key, evaluate(expr, i))}")
                values.append(f"i={i}: " + (", ".join(parts) or "全部沿用基准值"))
            self.preview.setText("预览 · " + " ｜ ".join(values))
            self.preview.setStyleSheet("color:#475569;font-size:11px;")
        except ArrayExprError as e:
            self.preview.setText(f"表达式错误：{e}")
            self.preview.setStyleSheet("color:#b91c1c;font-size:11px;")

    def _accept(self) -> None:
        try:
            self._update_preview()
            exprs = self.expressions()
            for i in range(self.count.value()):
                for key, expr in exprs.items():
                    format_param(key, evaluate(expr, i))
        except ArrayExprError as e:
            QMessageBox.warning(self, "表达式错误", str(e))
            return
        self.accept()

    def payload(self) -> dict[str, Any]:
        return {
            "name": self.name.text().strip() or f"{self.device.name}_阵列",
            "count": self.count.value(),
            "pitch_x": self.pitch_x.value(),
            "pitch_y": self.pitch_y.value(),
            "name_pattern": self.pattern.text().strip() or "{base}_{i}",
            "param_exprs": self.expressions(),
        }


def expand_members(text: str, bundle_name: str) -> list[str]:
    """把 Q[0:40] / Q[0],Q[1] / 逗号列表展开成成员名。"""
    raw = (text or "").strip()
    if not raw:
        return []
    out: list[str] = []
    for token in raw.replace(";", ",").split(","):
        token = token.strip()
        if not token:
            continue
        low = token.find("[")
        high = token.find(":", low + 1)
        if low > 0 and high > low and token.endswith("]"):
            prefix = token[:low].strip() or bundle_name
            a = int(token[low + 1:high].strip() or 0)
            b = int(token[high + 1:-1].strip() or 0)
            for k in range(min(a, b), max(a, b) + 1):
                out.append(f"{prefix}[{k}]")
        else:
            out.append(token)
    return out


class BundleDialog(QDialog):
    """线束：n 根彼此独立的线画成一条粗线。"""

    def __init__(self, points: list[list[float]], parent=None,
                 default: dict[str, Any] | None = None) -> None:
        super().__init__(parent)
        self.points = points
        default = default or {}
        self.setWindowTitle("绘制线束")
        self.resize(480, 280)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "线束只是把多根<strong>彼此独立</strong>的线并排画成一条粗线，"
            "不产生公共节点。成员名相同的分线器引脚属于同一根线。")
        tip.setWordWrap(True)
        tip.setTextFormat(Qt.RichText)
        lay.addWidget(tip)
        form = QFormLayout()
        self.name = QLineEdit(str(default.get("name") or "Q"))
        members = default.get("members") or []
        self.members = QLineEdit(", ".join(str(x) for x in members) if members else "Q[0:7]")
        form.addRow("线束名", self.name)
        form.addRow("成员（支持 Q[0:40]）", self.members)
        lay.addLayout(form)
        self.count_label = QLabel("")
        lay.addWidget(self.count_label)
        h = QHBoxLayout()
        h.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        h.addWidget(bb)
        lay.addLayout(h)
        self.members.textChanged.connect(self._update)
        self.name.textChanged.connect(self._update)
        self._update()

    def _update(self) -> None:
        try:
            members = expand_members(self.members.text(), self.name.text().strip() or "Q")
            self.count_label.setText(f"{len(members)} 根独立线：" +
                                     ", ".join(members[:6]) +
                                     (" …" if len(members) > 6 else ""))
        except ValueError:
            self.count_label.setText("成员格式无法解析")

    def _accept(self) -> None:
        members = expand_members(self.members.text(), self.name.text().strip() or "Q")
        if not members:
            QMessageBox.warning(self, "线束", "至少需要一个成员")
            return
        if len(set(members)) != len(members):
            QMessageBox.warning(self, "线束", "成员名不能重复")
            return
        self.accept()

    def payload(self) -> dict[str, Any]:
        name = self.name.text().strip() or "Q"
        return {"op": "add_bundle", "name": name,
                "members": expand_members(self.members.text(), name),
                "points": self.points}


class TapDialog(QDialog):
    """放置束线器前配置两端分组。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("配置束线器分组")
        self.resize(560, 300)
        lay = QVBoxLayout(self)
        tip = QLabel(
            "两侧都可以自由分组：每组写 <code>Q[1:3]</code>（一组 3 根）或 <code>Q[7]</code>（单根）。"
            "用分号分隔。例如左侧 <code>Q[1:3]; Q[4:6]; Q[7]; Q[8]</code>，"
            "右侧 <code>Q[1:5]; Q[6:7]; Q[8]</code>。")
        tip.setWordWrap(True)
        tip.setTextFormat(Qt.RichText)
        lay.addWidget(tip)
        form = QFormLayout()
        self.left = QLineEdit("Q[1]; Q[2]; Q[3]; Q[4]")
        self.right = QLineEdit("Q[1:4]")
        form.addRow("左侧分组", self.left)
        form.addRow("右侧分组", self.right)
        lay.addLayout(form)
        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("color:#475569;font-size:11px;")
        lay.addWidget(self.preview)
        self.left.textChanged.connect(self._update)
        self.right.textChanged.connect(self._update)
        self._update()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _groups(self):
        from app.model import parse_tap_groups
        return parse_tap_groups(self.left.text()), parse_tap_groups(self.right.text())

    def _update(self) -> None:
        left, right = self._groups()
        if not left and not right:
            self.preview.setText("两端至少要有一组")
            return
        self.preview.setText(
            f"左：{len(left)} 组 / {sum(len(g['members']) for g in left)} 根；"
            f"右：{len(right)} 组 / {sum(len(g['members']) for g in right)} 根")

    def _accept(self) -> None:
        left, right = self._groups()
        if not left and not right:
            QMessageBox.warning(self, "束线器", "两端至少要有一组")
            return
        self.accept()

    def payload(self) -> dict[str, Any]:
        left, right = self._groups()
        members = []
        for g in left + right:
            for m in g["members"]:
                if m not in members:
                    members.append(m)
        name = (left or right)[0]["name"]
        return {"bundle": name, "left_groups": self.left.text().strip(),
                "right_groups": self.right.text().strip(),
                "members": ", ".join(members), "count": str(len(members))}
