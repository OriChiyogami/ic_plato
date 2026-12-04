"""封装层级：每条父子路径有自己的展开和选中状态。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

CARD_W, CARD_H, STEP_X, GAP_Y = 296, 78, 342, 16
STATUS = {
    "checked": ("已检查并保存", "#087766"),
    "valid": ("校验通过 · 未保存", "#087766"),
    "issues": ("有校验问题", "#a13b24"),
    "draft": ("未检查", "#64748b"),
    "embedded": ("仅封装网表", "#795712"),
    "missing": ("缺少源电路", "#a13b24"),
}


class HierarchyView(QGraphicsView):
    def wheelEvent(self, event):  # noqa: N802
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            if 0.25 <= self.transform().m11() * factor <= 2:
                self.scale(factor, factor)
            event.accept()
        else:
            super().wheelEvent(event)


class MindNode(QGraphicsItem):
    def __init__(self, key, node, dialog):
        super().__init__()
        self.key, self.node, self.dialog = key, node, dialog
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setToolTip(node["name"])

    def boundingRect(self):  # noqa: N802
        return QRectF(-1, -1, CARD_W + 2, CARD_H + 2)

    def paint(self, p, option, widget=None):
        node = self.node
        status, color = STATUS[node["status"]]
        selected = self.isSelected()
        p.setPen(QPen(QColor("#138574" if selected else "#ced8df"), 1.5 if selected else 1))
        p.setBrush(QColor("#eaf5f1" if selected else "#ffffff"))
        p.drawRoundedRect(QRectF(0, 0, CARD_W, CARD_H), 7, 7)
        font = self.dialog.font()
        font.setBold(True)
        p.setFont(font)

        def text(value, y, width, ink):
            p.setPen(QColor(ink))
            value = p.fontMetrics().elidedText(value, Qt.ElideRight, width)
            p.drawText(QRectF(13, y, width, 19), Qt.AlignLeft | Qt.AlignVCenter, value)

        text(node["name"], 8, CARD_W - 49, "#18232d")
        p.setFont(self.dialog.font())
        if self.key:
            instances = node["instances"]
            subtitle = instances[0] if len(instances) == 1 else f"{instances[0]} 等 {len(instances)} 个实例"
        else:
            subtitle = "当前原理图"
        text(subtitle, 29, CARD_W - 26, "#506171")
        if node.get("worktree_name"):
            status += f"  ·  {node['worktree_name']}  ·  v{node['version']}"
        if node.get("cyclic"):
            status += "  ·  循环引用"
        text(status, 50, CARD_W - 26, color)
        if node["children"]:
            p.setPen(QPen(QColor("#4b6269"), 1.6))
            x = CARD_W - 21
            p.drawLine(QPointF(x - 5, 18), QPointF(x + 5, 18))
            if self.key not in self.dialog.expanded:
                p.drawLine(QPointF(x, 13), QPointF(x, 23))

    def mousePressEvent(self, event):  # noqa: N802
        if (event.button() == Qt.LeftButton and self.node["children"]
                and event.pos().x() >= CARD_W - 35 and event.pos().y() < 31):
            self.setSelected(True)
            event.accept()
            QTimer.singleShot(0, lambda key=self.key: self.dialog.toggle(key))
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.scene().clearSelection()
            self.setSelected(True)
            self.dialog.open_selected()
            event.accept()


class ProjectMindMap(QDialog):
    def __init__(self, root_node, copy_block_cb, parent=None):
        super().__init__(parent)
        self.setWindowTitle("封装层级")
        self.resize(1100, 640)
        self.nodes = {}
        self.expanded = {()}
        self.chosen = None
        self.copy_block_cb = copy_block_cb

        def index(node, key):
            self.nodes[key] = node
            for child in node["children"]:
                index(child, (*key, child["device_id"]))

        if root_node:
            index(root_node, ())

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        tools = QHBoxLayout()
        for title, slot in (("展开全部", self.expand_all), ("收起", self.collapse_all),
                            ("适应窗口", self.fit_view)):
            button = QPushButton(title)
            button.clicked.connect(slot)
            tools.addWidget(button)
        tools.addStretch()
        self.count = QLabel()
        tools.addWidget(self.count)
        outer.addLayout(tools)

        body = QHBoxLayout()
        self.scene = QGraphicsScene(self)
        self.view = HierarchyView(self.scene)
        self.view.setFrameShape(QFrame.NoFrame)
        self.view.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.view.setDragMode(QGraphicsView.ScrollHandDrag)
        self.view.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.view.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.view.setBackgroundBrush(QColor("#f1f5f5"))
        self.view.setToolTip("Ctrl + 滚轮缩放")
        body.addWidget(self.view, 1)
        detail = QScrollArea()
        detail.setWidgetResizable(True)
        detail.setFrameShape(QFrame.NoFrame)
        detail.setFixedWidth(278)
        panel = QWidget()
        side = QVBoxLayout(panel)
        side.setContentsMargins(12, 8, 8, 8)
        self.name = QLabel()
        self.name.setStyleSheet("font-size:15px;font-weight:600;")
        self.detail = QLabel()
        for label in (self.name, self.detail):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            side.addWidget(label)
        side.addStretch()
        detail.setWidget(panel)
        body.addWidget(detail)
        outer.addLayout(body, 1)

        actions = QHBoxLayout()
        self.copy_button = QPushButton("复制模块")
        self.copy_button.clicked.connect(self.copy_selected)
        actions.addWidget(self.copy_button)
        actions.addStretch()
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        self.open_button = QPushButton("打开原理图")
        self.open_button.setProperty("kind", "primary")
        self.open_button.clicked.connect(self.open_selected)
        actions.addWidget(self.open_button)
        outer.addLayout(actions)
        self.scene.selectionChanged.connect(self._show_selection)
        self._rebuild()

    def _selected(self):
        items = self.scene.selectedItems()
        return items[0] if items else None

    def _show_selection(self):
        item = self._selected()
        node = item.node if item else None
        self.open_button.setEnabled(bool(item and item.key and node["status"] != "missing"))
        self.open_button.setText("查看封装网表" if node and node["status"] == "embedded" else "打开原理图")
        self.copy_button.setEnabled(bool(node and node.get("module_id")))
        self.name.setText(node["name"] if node else "未选中节点")
        lines = []
        if node:
            lines.append(STATUS[node["status"]][0])
            if node.get("worktree_name"):
                lines.append(f"工作树：{node['worktree_name']} · v{node['version']}")
            if node.get("instances"):
                lines += [f"模块：{node['instance_name']}", "实例：" + "、".join(node["instances"])]
            if node.get("cyclic"):
                lines.append("循环引用，不再展开")
            if node.get("errors"):
                lines.extend(["", *node["errors"]])
        self.detail.setText("\n".join(lines))

    def _rebuild(self):
        selected = self._selected()
        target = selected.key if selected else ()
        self.scene.blockSignals(True)
        self.scene.clear()
        items = {}

        def place(key, top):
            node = self.nodes[key]
            children = []
            end = top
            if key in self.expanded:
                for child in node["children"]:
                    child_key = (*key, child["device_id"])
                    end = place(child_key, end)
                    children.append(items[child_key])
            end = max(end, top + CARD_H + GAP_Y)
            x, y = len(key) * STEP_X, (top + end - CARD_H - GAP_Y) / 2
            item = MindNode(key, node, self)
            item.setPos(x, y)
            self.scene.addItem(item)
            items[key] = item
            for child in children:
                a, b = QPointF(x + CARD_W, y + CARD_H / 2), child.pos() + QPointF(0, CARD_H / 2)
                path = QPainterPath(a)
                mid = (a.x() + b.x()) / 2
                path.cubicTo(mid, a.y(), mid, b.y(), b.x(), b.y())
                self.scene.addPath(path, QPen(QColor("#a7b9bd"), 1.4)).setZValue(-1)
            return end

        if self.nodes:
            place((), 0)
            while target not in items:
                target = target[:-1]
            items[target].setSelected(True)
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-18, -18, 18, 18))
        self.scene.blockSignals(False)
        self.count.setText(f"{len(items)} / {len(self.nodes)} 个节点")
        self._show_selection()

    def toggle(self, key):
        self.expanded.symmetric_difference_update({key})
        self._rebuild()

    def expand_all(self):
        self.expanded = set(self.nodes)
        self._rebuild()

    def collapse_all(self):
        self.expanded = {()}
        self._rebuild()
        self.view.resetTransform()

    def fit_view(self):
        if self.nodes:
            self.view.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)
            if self.view.transform().m11() > 1:
                self.view.resetTransform()

    def open_selected(self):
        if self.open_button.isEnabled():
            self.chosen = self._selected().node
            self.accept()

    def copy_selected(self):
        self.copy_block_cb(self._selected().node["module_id"])
        self.reject()
