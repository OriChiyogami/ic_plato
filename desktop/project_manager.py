"""Open circuit documents from the project catalog, independent of BLOCK hierarchy."""
from __future__ import annotations

from PySide6.QtCore import QDateTime, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QTabBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from app.project_catalog import UNFILED


class ProjectManagerDialog(QDialog):
    def __init__(self, ws, recent_ids, new_cb, delete_cb, parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.recent_ids = recent_ids
        self.new_cb = new_cb
        self.delete_cb = delete_cb
        self.setWindowTitle("项目管理器")
        self.resize(920, 560)
        self.chosen = None
        self._expanded: set[str] = set()
        self._reload_catalog()

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索项目、电路图名或 ID")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._open)
        top.addWidget(self.search, 1)
        b_new = QPushButton("新建项目…")
        b_new.clicked.connect(self._new_group)
        top.addWidget(b_new)
        self.new_circuit_button = QPushButton("新建电路图…")
        self.new_circuit_button.clicked.connect(lambda: self._new(self._selected_group()))
        top.addWidget(self.new_circuit_button)
        root.addLayout(top)

        self.tabs = QTabBar()
        for title in ("项目", "最近打开", "已归档"):
            self.tabs.addTab(title)
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self._filter)
        root.addWidget(self.tabs)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["项目 / 电路图", "版本", "状态", "最近修改"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemActivated.connect(lambda *_: self._open())
        self.tree.itemExpanded.connect(lambda item: self._remember_expansion(item, True))
        self.tree.itemCollapsed.connect(lambda item: self._remember_expansion(item, False))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._project_menu)
        root.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        self.count = QLabel("")
        self.count.setStyleSheet("color:#64748b;font-size:11px;")
        bottom.addWidget(self.count, 1)
        b_cancel = QPushButton("关闭")
        b_cancel.clicked.connect(self.reject)
        self.open_button = QPushButton("打开电路图")
        self.open_button.setProperty("kind", "primary")
        self.open_button.clicked.connect(self._open)
        self.tree.currentItemChanged.connect(lambda *_: self.open_button.setEnabled(bool(self._selected_id())))
        bottom.addWidget(b_cancel)
        bottom.addWidget(self.open_button)
        root.addLayout(bottom)
        self._filter()
        self.search.setFocus()

    def _reload_catalog(self) -> None:
        self._projects = self.ws.catalog.tree(include_archived=True)

    def _remember_expansion(self, item, expanded: bool) -> None:
        if self.tabs.currentIndex() == 0 and not self.search.text():
            gid = item.data(0, Qt.UserRole)
            if expanded:
                self._expanded.add(gid)
            else:
                self._expanded.discard(gid)

    def _filter(self) -> None:
        query = self.search.text().casefold().split()
        tab = self.tabs.currentIndex()
        selected = self._selected_id() or (self._selected_group() if self.tree.currentItem() else None)
        recent = {pid: index for index, pid in enumerate(self.recent_ids)}
        self.tree.blockSignals(True)
        self.tree.clear()
        target, first_circuit, priority = None, None, len(recent)
        total = 0
        for group in self._projects:
            gid, name, archived = group["id"], group["name"], group["archived"]
            group_matches = all(term in f"{name} {gid}".casefold() for term in query)
            circuits = []
            for c in group["circuits"]:
                is_archived = archived or c["archived"]
                if is_archived != (tab == 2) or (tab == 1 and c["id"] not in recent):
                    continue
                haystack = f"{name} {gid} {c['name']} {c['id']}".casefold()
                if all(term in haystack for term in query):
                    circuits.append(c)
            if not circuits and not (group_matches and gid != UNFILED and
                                     ((tab == 0 and not archived) or (tab == 2 and archived))):
                continue
            if tab == 1:
                circuits.sort(key=lambda c: recent[c["id"]])
            node = QTreeWidgetItem([f"{name} ({len(circuits)})", "", "已归档" if archived else "", ""])
            node.setData(0, Qt.UserRole, gid)
            self.tree.addTopLevelItem(node)
            if selected == gid and not query and tab == 0:
                target = node
            for c in circuits:
                modified = QDateTime.fromString(c.get("modified") or "", Qt.ISODate)
                status = "已检查" if c.get("checked_version") == c["version"] else "草稿"
                if archived or c["archived"]:
                    status = "已归档" if c["archived"] else "所属项目已归档"
                if c.get("active"):
                    status = f"当前 · {status}"
                child = QTreeWidgetItem([c["name"], f"v{c['version']}", status,
                                         modified.toLocalTime().toString("yyyy-MM-dd HH:mm") or "—"])
                child.setData(0, Qt.UserRole, c["id"])
                child.setToolTip(0, f"{c['name']}\n{c['id']}")
                node.addChild(child)
                if c["id"] == selected and not query and tab == 0 and gid in self._expanded:
                    target = child
                if tab == 1 and recent[c["id"]] < priority:
                    first_circuit, priority = child, recent[c["id"]]
                elif first_circuit is None:
                    first_circuit = child
            total += len(circuits)
            node.setExpanded(bool(query or tab != 0 or gid in self._expanded))
        self.tree.setCurrentItem(target or (first_circuit if query or tab != 0 else self.tree.topLevelItem(0)))
        self.tree.blockSignals(False)
        self.open_button.setEnabled(bool(self._selected_id()))
        self.new_circuit_button.setEnabled(tab != 2)
        projects = self.tree.topLevelItemCount()
        self.count.setText(f"{projects} 组 · {total} 张电路图" if projects else "没有匹配的项目或电路图")

    def _selected_id(self) -> str | None:
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item and item.parent() else None

    def _selected_group(self) -> str:
        item = self.tree.currentItem()
        return (item.parent() or item).data(0, Qt.UserRole) if item else UNFILED

    def _open(self) -> None:
        pid = self._selected_id()
        if pid:
            self.chosen = pid
            self.accept()
        elif (item := self.tree.currentItem()) is not None:
            item.setExpanded(not item.isExpanded())

    def _new(self, gid: str) -> None:
        if self.new_cb and self.new_cb(gid):
            self.accept()

    def _change(self, cb) -> None:
        try:
            cb()
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "更新项目目录失败", str(e))
            return
        self._reload_catalog()
        self._filter()

    def _new_group(self) -> None:
        name, ok = QInputDialog.getText(self, "新建项目", "项目名称：")
        if ok and name.strip():
            self._change(lambda: self.ws.catalog.create_project(name))

    def _rename_group(self, group) -> None:
        name, ok = QInputDialog.getText(self, "重命名项目", "项目名称：", text=group["name"])
        if ok and name.strip():
            self._change(lambda: self.ws.catalog.update_project(group["id"], name=name))

    def _delete_group(self, group) -> None:
        count = len(group["circuits"])
        if QMessageBox.question(self, "删除项目", f"删除项目「{group['name']}」？\n"
                               f"{count} 张电路图将移到「未归类」，保留原理图、历史和仿真结果。") == QMessageBox.Yes:
            self._change(lambda: self.ws.catalog.delete_project(group["id"]))

    def _project_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        gid, pid = self._selected_group(), self._selected_id()
        group = next(p for p in self._projects if p["id"] == gid)
        menu = QMenu(self)
        if pid is None:
            menu.addAction("收起" if item.isExpanded() else "展开", self._open)
            if not group["archived"]:
                menu.addAction("新建电路图…", lambda: self._new(gid))
            if gid != UNFILED:
                menu.addAction("重命名项目…", lambda: self._rename_group(group))
                menu.addAction("恢复项目" if group["archived"] else "归档项目", lambda: self._change(
                    lambda: self.ws.catalog.update_project(gid, archived=not group["archived"])))
                menu.addAction("删除项目…", lambda: self._delete_group(group))
        else:
            circuit = next(c for c in group["circuits"] if c["id"] == pid)
            menu.addAction("打开电路图", self._open)
            menu.addAction("打开所在文件夹", lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self.ws.data_root / "projects" / pid))))
            move = menu.addMenu("移动到项目")
            for target in self._projects:
                if target["id"] != gid and not target["archived"]:
                    move.addAction(target["name"], lambda _checked=False, t=target["id"]: self._change(
                        lambda: self.ws.catalog.update_circuit(pid, group_id=t)))
            move.setEnabled(bool(move.actions()))
            menu.addAction("恢复电路图" if circuit["archived"] else "归档电路图", lambda: self._change(
                lambda: self.ws.catalog.update_circuit(pid, archived=not circuit["archived"])))
            menu.addSeparator()
            menu.addAction("删除电路图…", lambda: self._change(lambda: self.delete_cb(pid)))
        menu.exec(self.tree.viewport().mapToGlobal(pos))
