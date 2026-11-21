"""Worktree 管理器：完整电路副本，选中版本作为封装源。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QVBoxLayout,
)


class WorktreeDialog(QDialog):
    def __init__(self, ws, parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.setWindowTitle("Worktree 管理器（完整独立电路）")
        self.resize(560, 380)
        self.changed = False
        root = QVBoxLayout(self)
        tip = QLabel("每个 Worktree 保存完整 CircuitDoc；切换只改变 active，不覆盖其他草稿。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#64748b;font-size:11px;")
        root.addWidget(tip)
        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        self.list.itemDoubleClicked.connect(lambda *_: self._switch())
        root.addWidget(self.list, 1)
        row = QHBoxLayout()
        b_new = QPushButton("新建 Worktree…")
        b_new.clicked.connect(self._create)
        b_switch = QPushButton("切换到选中")
        b_switch.setProperty("kind", "primary")
        b_switch.clicked.connect(self._switch)
        b_close = QPushButton("关闭")
        b_close.clicked.connect(self.reject)
        row.addWidget(b_new)
        row.addWidget(b_switch, 1)
        row.addWidget(b_close)
        root.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        try:
            items = self.ws.worktrees()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "读取 Worktree 失败", str(e))
            return
        for wt in items:
            status = "checked" if wt.get("checked_version") == wt.get("version") else "draft"
            mark = "● " if wt.get("active") else "  "
            it = QListWidgetItem(
                f"{mark}{wt.get('name') or wt['id']}   v{wt.get('version')}   {status}")
            it.setData(Qt.UserRole, wt["id"])
            if wt.get("active"):
                f = it.font(); f.setBold(True); it.setFont(f)
            self.list.addItem(it)

    def _create(self) -> None:
        name, ok = QInputDialog.getText(self, "新建 Worktree", "名称：", text="experiment")
        if not ok or not name.strip():
            return
        try:
            self.ws.create_worktree(name.strip())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "新建失败", str(e))
            return
        self.refresh()

    def _switch(self) -> None:
        it = self.list.currentItem()
        if not it:
            return
        wid = it.data(Qt.UserRole)
        try:
            self.ws.switch_worktree(wid)
        except Exception as e:  # noqa: BLE001
            ans = QMessageBox.question(
                self, "Worktree 引脚发生变化",
                str(e) + "\n\n仍要切换吗？切换后请重新检查/重新封装父工程。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            try:
                self.ws.switch_worktree(wid, force=True)
            except Exception as e2:  # noqa: BLE001
                QMessageBox.warning(self, "切换失败", str(e2))
                return
        self.changed = True
        self.accept()
