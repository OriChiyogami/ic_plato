"""封装工程层次树：父子调用、实例数、检查状态。"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout,
)


class ProjectTreeDialog(QDialog):
    def __init__(self, ws, open_cb: Callable[[str], None],
                 copy_block_cb: Callable[[str], None] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.open_cb = open_cb
        self.copy_block_cb = copy_block_cb
        self.setWindowTitle("封装工程结构树")
        self.resize(860, 620)
        root = QVBoxLayout(self)
        tip = QLabel("红色 ! = 本工程未 check；蓝色 ! = 子封装存在未 check；双击进入工程。")
        tip.setStyleSheet("color:#64748b;font-size:11px;")
        root.addWidget(tip)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["工程 / 封装", "实例数", "版本", "状态"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setAnimated(True)
        self.tree.itemDoubleClicked.connect(lambda it, _col=0: self._open_item(it))
        root.addWidget(self.tree, 1)
        row = QHBoxLayout()
        b_expand = QPushButton("全部展开")
        b_expand.clicked.connect(self.tree.expandAll)
        b_collapse = QPushButton("全部收起")
        b_collapse.clicked.connect(self.tree.collapseAll)
        b_copy = QPushButton("复制节点")
        b_copy.clicked.connect(self._copy)
        b_open = QPushButton("进入工程")
        b_open.setProperty("kind", "primary")
        b_open.clicked.connect(self._open)
        row.addWidget(b_expand)
        row.addWidget(b_collapse)
        row.addStretch(1)
        row.addWidget(b_copy)
        row.addWidget(b_open)
        root.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        self.tree.clear()
        try:
            from app.main import store
            from app import project_tree
            data = project_tree.build_tree(store, self.ws.project.id)
        except Exception as e:  # noqa: BLE001
            self.tree.addTopLevelItem(QTreeWidgetItem([f"构建失败：{e}", "", "", ""]))
            return
        root = data.get("root")
        if root:
            self._add(root, None, level=0)

    def _add(self, node: dict[str, Any], parent: QTreeWidgetItem | None, level: int) -> QTreeWidgetItem:
        mark = "!"
        if node.get("checked"):
            mark = ""
        elif node.get("child_dirty"):
            mark = "!"
        name = str(node.get("name") or node.get("instance_name") or "?")
        inst = node.get("instance_name")
        if inst and inst != name:
            name = f"{name}  ({inst})"
        item = QTreeWidgetItem([name, str(node.get("count", 1)),
                                f"v{node.get('version', '?')}", mark])
        item.setData(0, Qt.UserRole, node.get("project_id"))
        if mark == "!":
            item.setForeground(3, Qt.GlobalColor.red if node.get("own_dirty") else Qt.GlobalColor.blue)
        if parent:
            parent.addChild(item)
        else:
            self.tree.addTopLevelItem(item)
        if level == 0:
            item.setExpanded(True)
        for c in node.get("children") or []:
            self._add(c, item, level + 1)
        return item

    def _open_item(self, it: QTreeWidgetItem | None) -> None:
        if it is None:
            return
        pid = it.data(0, Qt.UserRole)
        if pid:
            self.open_cb(str(pid))
            self.accept()

    def _open(self) -> None:
        self._open_item(self.tree.currentItem())

    def _copy(self) -> None:
        it = self.tree.currentItem()
        pid = it.data(0, Qt.UserRole) if it else None
        if pid and self.copy_block_cb:
            self.copy_block_cb(str(pid))
