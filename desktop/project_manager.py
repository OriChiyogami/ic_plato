"""工程文件管理器：按名称分组、搜索、打开/删除，替代长下拉列表。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)


class ProjectManagerDialog(QDialog):
    def __init__(self, ws, open_cb: Callable[[str], None],
                 new_cb: Callable[[], None], delete_cb: Callable[[str], None],
                 parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.open_cb = open_cb
        self.new_cb = new_cb
        self.delete_cb = delete_cb
        self.setWindowTitle("工程文件管理器")
        self.resize(760, 520)
        self._projects: list[dict[str, Any]] = []

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索工程名 / id …")
        self.search.textChanged.connect(self.refresh)
        top.addWidget(QLabel("筛选"))
        top.addWidget(self.search, 1)
        b_new = QPushButton("新建工程…")
        b_new.clicked.connect(self._new)
        b_del = QPushButton("删除选中")
        b_del.setProperty("kind", "danger")
        b_del.clicked.connect(self._delete)
        top.addWidget(b_new)
        top.addWidget(b_del)
        root.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["工程", "版本", "状态", "修改时间", "ID"])
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemDoubleClicked.connect(lambda *_: self._open())
        root.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        self.count = QLabel("")
        self.count.setStyleSheet("color:#64748b;font-size:11px;")
        bottom.addWidget(self.count, 1)
        b_cancel = QPushButton("关闭")
        b_cancel.clicked.connect(self.reject)
        b_open = QPushButton("打开")
        b_open.setProperty("kind", "primary")
        b_open.clicked.connect(self._open)
        bottom.addWidget(b_cancel)
        bottom.addWidget(b_open)
        root.addLayout(bottom)
        self.refresh()

    def refresh(self) -> None:
        q = self.search.text().strip().lower()
        try:
            projects = self.ws.projects()
        except Exception:  # noqa: BLE001
            projects = []
        self._projects = [p for p in projects
                          if not q or q in str(p.get("name", "")).lower()
                          or q in str(p.get("id", "")).lower()]
        self.tree.clear()
        groups: dict[str, list[dict[str, Any]]] = {}
        for p in self._projects:
            name = str(p.get("name") or p.get("id"))
            key = name.split()[0] if name.split() else "其他"
            groups.setdefault(key, []).append(p)
        for key in sorted(groups, key=lambda s: s.lower()):
            g = QTreeWidgetItem([f"{key}  ({len(groups[key])})", "", "", "", ""])
            g.setFirstColumnSpanned(True)
            g.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(g)
            for p in sorted(groups[key], key=lambda x: str(x.get("name", "")).lower()):
                mod = p.get("modified") or ""
                cv = p.get("checked_version")
                status = "checked" if cv == p.get("version") else "draft"
                item = QTreeWidgetItem([str(p.get("name") or ""),
                                        f"v{p.get('version', '?')}", status,
                                        str(mod), str(p.get("id", ""))])
                item.setData(0, Qt.UserRole, p.get("id"))
                g.addChild(item)
        self.tree.expandAll()
        self.count.setText(f"{len(self._projects)} / {len(projects)} 个工程")

    def _selected_id(self) -> str | None:
        it = self.tree.currentItem()
        if not it:
            return None
        return it.data(0, Qt.UserRole)

    def _open(self) -> None:
        pid = self._selected_id()
        if not pid:
            return
        self.open_cb(str(pid))
        self.accept()

    def _new(self) -> None:
        self.new_cb()
        self.refresh()

    def _delete(self) -> None:
        pid = self._selected_id()
        if not pid:
            return
        self.delete_cb(str(pid))
        self.refresh()
