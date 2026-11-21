"""工程封装层次思维导图。

不是列表：每个封装工程是一张卡片，父子用曲线连接；可单节点展开/收起，
默认只展开当前工程一层，另有全部展开/收起、适配窗口、复制节点。
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QBrush, QPolygonF
from PySide6.QtWidgets import (
    QDialog, QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QVBoxLayout,
)

CARD_W = 210.0
CARD_H = 58.0
GAP_Y = 20.0
STEP_X = 280.0
COLORS = [QColor("#4f46e5"), QColor("#0891b2"), QColor("#059669"),
          QColor("#d97706"), QColor("#db2777")]


class MindNode(QGraphicsItem):
    def __init__(self, node: dict[str, Any], depth: int, parent_dialog: "ProjectMindMap"):
        super().__init__()
        self.node_data = node
        self.depth = depth
        self.dialog = parent_dialog
        self.card_w = CARD_W
        self.card_h = CARD_H
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsFocusable)
        self.setAcceptHoverEvents(True)
        self._hover = False

    def boundingRect(self) -> QRectF:
        return QRectF(-3, -3, self.card_w + 6, self.card_h + 6)

    def paint(self, p: QPainter, option, widget=None) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.card_w, self.card_h)
        checked = bool(self.node_data.get("checked"))
        own_dirty = bool(self.node_data.get("own_dirty"))
        child_dirty = bool(self.node_data.get("child_dirty"))
        border = QColor("#cbd5e1")
        if own_dirty and not checked:
            border = QColor("#dc2626")
        elif child_dirty:
            border = QColor("#2563eb")
        elif checked:
            border = QColor("#059669")
        p.setPen(QPen(border, 2 if self._hover or self.isSelected() else 1.4))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawRoundedRect(r, 12, 12)
        # 左侧色条
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(COLORS[self.depth % len(COLORS)]))
        p.drawRoundedRect(QRectF(0, 0, 5, self.card_h), 2, 2)
        name = str(self.node_data.get("name") or self.node_data.get("instance_name") or "?")
        f = QFont("Microsoft YaHei UI", 9)
        f.setBold(self.depth == 0)
        p.setFont(f)
        p.setPen(QColor("#0f172a"))
        fm = p.fontMetrics()
        p.drawText(QRectF(14, 7, self.card_w - 42, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(name, Qt.ElideRight, int(self.card_w - 44)))
        p.setFont(QFont("Microsoft YaHei UI", 7))
        p.setPen(QColor("#64748b"))
        meta = f"v{self.node_data.get('version', '?')} · ×{self.node_data.get('count', 1)}"
        p.drawText(QRectF(14, 29, self.card_w - 42, 18), Qt.AlignLeft | Qt.AlignVCenter, meta)
        # 状态
        if own_dirty and not checked:
            p.setBrush(QColor("#dc2626")); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(18, 48), 3, 3)
        elif child_dirty:
            p.setBrush(QColor("#2563eb")); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(18, 48), 3, 3)
        elif checked:
            p.setBrush(QColor("#059669")); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(18, 48), 3, 3)
        # 折叠/展开按钮
        has = bool(self.node_data.get("children"))
        if has:
            bx = self.card_w - 24
            p.setPen(QPen(QColor("#94a3b8"), 1))
            p.setBrush(QColor("#f8fafc"))
            p.drawRoundedRect(QRectF(bx - 9, 7, 18, 18), 5, 5)
            p.setPen(QPen(QColor("#475569"), 1.5))
            if self.dialog.is_expanded(self.node_data):
                p.drawLine(QPointF(bx - 5, 16), QPointF(bx + 5, 16))
            else:
                p.drawLine(QPointF(bx - 5, 16), QPointF(bx + 5, 16))
                p.drawLine(QPointF(bx, 11), QPointF(bx, 21))
            if not self.dialog.is_expanded(self.node_data):
                n = len(self.node_data.get("children") or [])
                p.setFont(QFont("Microsoft YaHei UI", 7))
                p.setPen(QColor("#64748b"))
                p.drawText(QRectF(42, 48, self.card_w - 48, 12),
                           Qt.AlignLeft | Qt.AlignVCenter, f"+{n} 个封装")

    def hoverEnterEvent(self, e):
        self._hover = True; self.update(); super().hoverEnterEvent(e)

    def hoverLeaveEvent(self, e):
        self._hover = False; self.update(); super().hoverLeaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            bx = self.card_w - 24
            if self.node_data.get("children") and bx - 10 <= e.pos().x() <= bx + 10 and e.pos().y() <= 28:
                self.dialog.toggle_node(self.node_data)
                e.accept(); return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.dialog.open_node(self.node_data)
            e.accept(); return
        super().mouseDoubleClickEvent(e)


class ProjectMindMap(QDialog):
    def __init__(self, ws, open_cb: Callable[[str], None],
                 copy_block_cb: Callable[[str], None] | None = None, parent=None):
        super().__init__(parent)
        self.ws = ws
        self.open_cb = open_cb
        self.copy_block_cb = copy_block_cb
        self.setWindowTitle("封装工程结构 · 思维导图")
        self.resize(1080, 700)
        self._data: dict[str, Any] = {}
        self._expanded: dict[str, bool] = {}
        root = QVBoxLayout(self)
        tip = QLabel("点击卡片右上角 +/− 展开；双击卡片进入封装工程；状态点：红=自身未 check，蓝=子层未 check，绿=checked。")
        tip.setStyleSheet("color:#64748b;font-size:11px;")
        root.addWidget(tip)
        self.view = QGraphicsView()
        self.view.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.view.setDragMode(QGraphicsView.ScrollHandDrag)
        self.view.setBackgroundBrush(QBrush(QColor("#f8fafc")))
        self.scene = QGraphicsScene(self)
        self.view.setScene(self.scene)
        root.addWidget(self.view, 1)
        row = QHBoxLayout()
        for text, fn in (("全部展开", self.expand_all), ("全部收起", self.collapse_all),
                         ("适应窗口", self.fit_view)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        b_copy = QPushButton("复制选中节点")
        b_copy.clicked.connect(self.copy_selected)
        row.addWidget(b_copy)
        b_close = QPushButton("关闭")
        b_close.clicked.connect(self.reject)
        row.addWidget(b_close)
        root.addLayout(row)
        self.refresh()

    def _key(self, n: dict[str, Any]) -> str:
        return str(n.get("project_id") or n.get("instance_name") or n.get("name"))

    def is_expanded(self, n: dict[str, Any]) -> bool:
        return self._expanded.get(self._key(n), False)

    def refresh(self) -> None:
        from app.main import store
        from app import project_tree
        self._data = project_tree.build_tree(store, self.ws.project.id).get("root") or {}
        self._expanded = {self._key(self._data): True} if self._data else {}
        self._rebuild()

    def _rebuild(self) -> None:
        self.scene.clear()
        if not self._data:
            return
        # 先算每棵子树高度，再画卡片
        positions: dict[str, tuple[float, float]] = {}

        def measure(n: dict[str, Any]) -> float:
            kids = n.get("children") or []
            if not kids or not self.is_expanded(n):
                return CARD_H
            return max(CARD_H, sum(measure(c) for c in kids) + GAP_Y * (len(kids) - 1))

        def place(n: dict[str, Any], depth: int, top: float) -> None:
            h = measure(n)
            x = depth * STEP_X
            y = top + (h - CARD_H) / 2
            positions[self._key(n)] = (x, y)
            if self.is_expanded(n):
                cy = top
                for c in n.get("children") or []:
                    ch = measure(c)
                    place(c, depth + 1, cy)
                    cy += ch + GAP_Y

        place(self._data, 0, 0)
        # edges
        pen = QPen(QColor("#cbd5e1"), 1.6)
        for n in self._walk(self._data):
            if not self.is_expanded(n):
                continue
            p = positions.get(self._key(n))
            if not p:
                continue
            for c in n.get("children") or []:
                q = positions.get(self._key(c))
                if not q:
                    continue
                x1, y1 = p[0] + CARD_W, p[1] + CARD_H / 2
                x2, y2 = q
                path = QPainterPath(QPointF(x1, y1))
                mid = (x1 + x2) / 2
                path.cubicTo(QPointF(mid, y1), QPointF(mid, y2), QPointF(x2, y2))
                self.scene.addPath(path, pen)
        # nodes
        for n in self._walk(self._data):
            p = positions.get(self._key(n))
            if not p:
                continue
            item = MindNode(n, int(p[0] // STEP_X), self)
            item.setPos(p[0], p[1])
            self.scene.addItem(item)
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-30, -30, 30, 30))

    def _walk(self, n: dict[str, Any]):
        yield n
        if self.is_expanded(n):
            for c in n.get("children") or []:
                yield from self._walk(c)

    def toggle_node(self, n: dict[str, Any]) -> None:
        k = self._key(n)
        self._expanded[k] = not self.is_expanded(n)
        self._rebuild()

    def expand_all(self) -> None:
        for n in self._walk_all(self._data):
            self._expanded[self._key(n)] = True
        self._rebuild()

    def _walk_all(self, n: dict[str, Any]):
        yield n
        for c in n.get("children") or []:
            yield from self._walk_all(c)

    def collapse_all(self) -> None:
        for n in self._walk_all(self._data):
            self._expanded[self._key(n)] = False
        if self._data:
            self._expanded[self._key(self._data)] = True
        self._rebuild()

    def fit_view(self) -> None:
        r = self.scene.itemsBoundingRect()
        if not r.isEmpty():
            self.view.fitInView(r.adjusted(-20, -20, 20, 20), Qt.KeepAspectRatio)

    def open_node(self, n: dict[str, Any]) -> None:
        pid = n.get("project_id")
        if pid:
            self.open_cb(str(pid))
            self.accept()
        else:
            QMessageBox.information(
                self, "无法进入封装工程",
                "这个节点没有 source_project_id，通常是旧模块没有绑定源工程。\n"
                "请先在源工程重新封装一次，或使用工程管理器打开对应工程。")

    def copy_selected(self) -> None:
        for it in self.scene.selectedItems():
            if isinstance(it, MindNode):
                pid = it.node_data.get("project_id")
                if pid and self.copy_block_cb:
                    self.copy_block_cb(str(pid))
                return


# QPainterPath import kept local to avoid Qt binding differences
from PySide6.QtGui import QPainterPath  # noqa: E402
