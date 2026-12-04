"""搜索、打开和管理工程，不改变工作树或封装层级。"""
from __future__ import annotations

from PySide6.QtCore import QDateTime, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton, QTabBar,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)


class ProjectManagerDialog(QDialog):
    def __init__(self, ws, recent_ids, new_cb, delete_cb, parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.recent_ids = recent_ids
        self.new_cb = new_cb
        self.delete_cb = delete_cb
        self.setWindowTitle("打开工程")
        self.resize(920, 560)
        self.chosen = None
        self._projects = self.ws.projects()

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索工程名或 ID")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open)
        top.addWidget(self.search, 1)
        b_new = QPushButton("新建工程…")
        b_new.clicked.connect(self._new)
        top.addWidget(b_new)
        root.addLayout(top)

        self.tabs = QTabBar()
        self.tabs.addTab("全部工程")
        self.tabs.addTab("最近打开")
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self._filter)
        root.addWidget(self.tabs)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["工程", "版本", "状态", "最近修改"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tree.itemActivated.connect(lambda *_: self._open())
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._project_menu)
        root.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        self.count = QLabel("")
        self.count.setStyleSheet("color:#64748b;font-size:11px;")
        bottom.addWidget(self.count, 1)
        b_cancel = QPushButton("关闭")
        b_cancel.clicked.connect(self.reject)
        self.open_button = QPushButton("打开")
        self.open_button.setProperty("kind", "primary")
        self.open_button.clicked.connect(self._open)
        self.tree.currentItemChanged.connect(lambda *_: self.open_button.setEnabled(bool(self._selected_id())))
        bottom.addWidget(b_cancel)
        bottom.addWidget(self.open_button)
        root.addLayout(bottom)
        self._filter()
        self.search.setFocus()

    def _filter(self) -> None:
        query = self.search.text().casefold().split()
        all_projects = {p["id"]: p for p in self._projects}
        projects = self._projects if self.tabs.currentIndex() == 0 else [
            all_projects[pid] for pid in self.recent_ids if pid in all_projects]
        selected = self._selected_id()
        self.tree.clear()
        target = None
        for p in projects:
            pid, name = p["id"], p["name"]
            if not all(term in f"{name} {pid}".casefold() for term in query):
                continue
            modified = QDateTime.fromString(p.get("modified") or "", Qt.ISODate)
            status = "已检查" if p.get("checked_version") == p["version"] else "草稿"
            if p.get("active"):
                status = f"当前 · {status}"
            item = QTreeWidgetItem([name, f"v{p['version']}", status,
                                    modified.toLocalTime().toString("yyyy-MM-dd HH:mm") or "—"])
            item.setData(0, Qt.UserRole, pid)
            item.setToolTip(0, f"{name}\n{pid}")
            self.tree.addTopLevelItem(item)
            if pid == selected and not query:
                target = item
        self.tree.setCurrentItem(target or self.tree.topLevelItem(0))
        self.open_button.setEnabled(bool(self._selected_id()))
        n = self.tree.topLevelItemCount()
        self.count.setText(f"{n} / {len(projects)} 个工程" if n else "没有匹配的工程")

    def _selected_id(self) -> str | None:
        it = self.tree.currentItem()
        if not it:
            return None
        return it.data(0, Qt.UserRole)

    def _open(self) -> None:
        pid = self._selected_id()
        if pid:
            self.chosen = pid
            self.accept()

    def _new(self) -> None:
        if self.new_cb():
            self.accept()

    def _project_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        pid = item.data(0, Qt.UserRole)
        menu = QMenu(self)
        menu.addAction("打开", self._open)
        menu.addAction("打开所在文件夹", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.ws.data_root / "projects" / pid))))
        menu.addSeparator()
        delete = menu.addAction("删除工程…")
        if menu.exec(self.tree.viewport().mapToGlobal(pos)) == delete:
            self.delete_cb(pid)
            self._projects = self.ws.projects()
            self._filter()
