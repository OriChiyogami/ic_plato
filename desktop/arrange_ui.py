"""Read-only before/after comparison for the sheet arrangement command."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QTabWidget, QVBoxLayout

from app.connectivity import build_view
from app.ops import apply_ops
from .canvas import SchematicCanvas
from .core import registry


class ArrangeDialog(QDialog):
    def __init__(self, parent, ws, source, device_ids=None):
        super().__init__(parent)
        self.operation = {"op": "arrange_sheet"}
        if device_ids is not None:
            self.operation["device_ids"] = sorted(device_ids)
        self.setWindowTitle("局部智能重排" if device_ids is not None else "智能重排")
        self.resize(1040, 690)
        self.source = source
        self.planned = None
        outer = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.original = SchematicCanvas(ws)
        self.preview = SchematicCanvas(ws)
        for canvas in (self.original, self.preview):
            canvas.read_only = True
            canvas.fit_device_ids = device_ids
        self.original.set_override(source, ws.view())
        self.tabs.addTab(self.original, "原图")
        self.tabs.addTab(self.preview, "重排预览")
        self.tabs.setTabEnabled(1, False)
        self.tabs.currentChanged.connect(lambda i: QTimer.singleShot(0, self.tabs.widget(i).fit))
        outer.addWidget(self.tabs, 1)
        self.status = QLabel("正在计算选区布局与走线…" if device_ids is not None else "正在计算整图布局与走线…")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        button_box = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        self.apply_button = button_box.button(QDialogButtonBox.Apply)
        self.apply_button.setText("应用重排")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.accept)
        button_box.rejected.connect(self.reject)
        outer.addWidget(button_box)

        self._pool = ThreadPoolExecutor(max_workers=1)
        self._job = self._pool.submit(self._compute, source, self.operation)
        self._poll = QTimer(self, interval=45)
        self._poll.timeout.connect(self._finished)
        self._poll.start()
        self.finished.connect(self._close_job)

    @staticmethod
    def _compute(source, operation):
        planned = apply_ops(source, [operation], registry)
        return planned, build_view(planned.doc)

    def _close_job(self, _result):
        self._poll.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _finished(self):
        if not self._job.done():
            return
        self._poll.stop()
        try:
            self.planned, view = self._job.result()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        doc = self.planned.doc
        self.preview.set_override(doc, view)
        self.tabs.setTabEnabled(1, True)
        self.tabs.setCurrentIndex(1)
        moved = sum(a.layout != b.layout for a, b in zip(self.source.devices, doc.devices))
        self.status.setText(f"{moved} 个器件调整   ·   导线 {len(self.source.wires)} → {len(doc.wires)}"
                            f"   ·   网标 {len(self.source.labels)} → {len(doc.labels)}   ·   网络已核对")
        self.apply_button.setEnabled(doc != self.source)
