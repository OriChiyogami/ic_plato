"""Preview ordered scalar connections before committing a bus operation."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from app.bus import plan_bus


class BusEndpoint(QGroupBox):
    def __init__(self, title, doc, *, optional=False):
        super().__init__(title)
        self.doc = doc
        form = QFormLayout(self)
        self.target = QComboBox()
        self.target.setMinimumContentsLength(22)
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        if optional:
            self.target.addItem("仅接入命名总线", None)
        for array in doc.arrays:
            self.target.addItem(f"{array.name}（{len(array.device_ids)} 个）", ("array_id", array.id))
        for dev in doc.devices:
            if dev.type == "BLOCK" and dev.block_pins:
                self.target.addItem(dev.name, ("device_id", dev.id))
        self.target.setToolTip("选择器件阵列或含多个标量引脚的模块")
        self.pin = QComboBox()
        self.span = QLineEdit()
        self.span_label = QLabel("下标")
        form.addRow("对象", self.target)
        form.addRow("引脚", self.pin)
        form.addRow(self.span_label, self.span)
        self.target.currentIndexChanged.connect(self._changed_target)
        self._changed_target()

    def _changed_target(self):
        selection = self.target.currentData()
        is_array = bool(selection and selection[0] == "array_id")
        self.pin.setVisible(is_array)
        self.layout().labelForField(self.pin).setVisible(is_array)
        self.pin.clear()
        self.span.setEnabled(bool(selection))
        if is_array:
            array = next(a for a in self.doc.arrays if a.id == selection[1])
            members = [self.doc.device(did) for did in array.device_ids]
            pins = set.intersection(*(set(d.pin_positions()) for d in members if d)) if any(members) else set()
            self.pin.addItems(sorted(pins))
            self.span_label.setText("下标")
            self.span.setPlaceholderText("7:0")
            self.span.setText(self.default_span())
            self.span.setToolTip("按输入的顺序接线，例如 7:0 或 0:7")
        else:
            self.span_label.setText("有序引脚")
            self.span.setPlaceholderText("D[7:0] 或 D7, D6, …")
            self.span.clear()
            dev = self.doc.device(selection[1]) if selection else None
            self.span.setToolTip("、".join(dev.pin_positions()) if dev else "")

    def default_span(self):
        selection = self.target.currentData()
        if selection and selection[0] == "array_id":
            array = next(a for a in self.doc.arrays if a.id == selection[1])
            indices = [d.array_index if d.array_index is not None else i
                       for i, did in enumerate(array.device_ids) if (d := self.doc.device(did))]
            if indices:
                return f"{max(indices)}:{min(indices)}"
        return ""

    def endpoint(self):
        selection = self.target.currentData()
        if selection is None:
            return None
        key, value = selection
        span = self.span.text().strip()
        if key == "array_id":
            return {key: value, "pin": self.pin.currentText(), "indices": span}
        pins = [name.strip() for name in span.split(",") if name.strip()] if "," in span else span
        if isinstance(pins, str) and "[" not in pins:
            pins = [pins] if pins else []
        return {key: value, "pins": pins}


class BusDialog(QDialog):
    def __init__(self, doc, selection, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.setWindowTitle("批量连线")
        self.resize(770, 510)
        root = QVBoxLayout(self)
        endpoints = QHBoxLayout()
        self.source = BusEndpoint("端点 A", doc)
        self.target = BusEndpoint("端点 B", doc, optional=True)
        for endpoint in (self.source, self.target):
            endpoints.addWidget(endpoint, 1)
        for index in range(self.source.target.count()):
            if self.source.target.itemData(index) == selection:
                self.source.target.setCurrentIndex(index)
                break
        root.addLayout(endpoints)

        self.bus = QLineEdit()
        self.bus.setPlaceholderText("DATA[7:0]")
        span = self.source.default_span()
        if span:
            self.bus.setText(f"DATA[{span}]")
        form = QFormLayout()
        form.addRow("总线网名", self.bus)
        root.addLayout(form)

        self.preview = QTreeWidget()
        self.preview.setHeaderLabels(["数据位", "端点 A", "端点 B"])
        self.preview.setRootIsDecorated(False)
        self.preview.setAlternatingRowColors(True)
        self.preview.header().setSectionResizeMode(QHeaderView.Stretch)
        root.addWidget(self.preview, 1)
        self.state = QLabel()
        self.state.setWordWrap(True)
        root.addWidget(self.state)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        self.submit = buttons.button(QDialogButtonBox.Ok)
        self.submit.setText("连接")
        self.submit.setProperty("kind", "primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        root.addWidget(buttons)

        self.timer = QTimer(self, singleShot=True, interval=140)
        self.timer.timeout.connect(self._preview)
        self.bus.textChanged.connect(self._queue_preview)
        for endpoint in (self.source, self.target):
            endpoint.target.currentIndexChanged.connect(self._queue_preview)
            endpoint.pin.currentIndexChanged.connect(self._queue_preview)
            endpoint.span.textChanged.connect(self._queue_preview)
        self._preview()

    def payload(self):
        return {"op": "connect_bus", "bus": self.bus.text(),
                "from": self.source.endpoint(), "to": self.target.endpoint()}

    def _queue_preview(self):
        self.submit.setEnabled(False)
        self.timer.start()

    def _preview(self):
        self.preview.clear()
        try:
            rows, labels = plan_bus(self.doc, self.payload())
        except ValueError as exc:
            self.state.setText(str(exc))
            self.submit.setEnabled(False)
            return
        for bit, pins in rows:
            item = QTreeWidgetItem([bit, *pins])
            for col, pin in enumerate(pins, 1):
                item.setToolTip(col, pin)
            self.preview.addTopLevelItem(item)
        self.state.setText(f"{len(rows)} 位 · 新增 {len(labels)} 个网名" if labels else "这些连接已存在")
        self.submit.setEnabled(bool(labels))
