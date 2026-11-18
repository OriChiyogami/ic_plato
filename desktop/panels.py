"""右侧面板：属性 / 仿真 / 历史 / AI。"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .canvas import fmt_si
from .core import Workspace, nature_label

MONO = QFont("Consolas", 9)


class ClickLabel(QLabel):
    clicked = Signal(object)

    def __init__(self, text: str, payload: dict, parent=None) -> None:
        super().__init__(text, parent)
        self.payload = payload
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("点击定位到问题位置并闪烁")

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        self.clicked.emit(self.payload)
        super().mousePressEvent(ev)


def clear_layout(lay) -> None:
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


class PropertiesPanel(QWidget):
    def __init__(self, ws: Workspace, apply_cb: Callable[[list, str], None],
                 add_wave: Callable[[str], None], select_cb: Callable[[dict | None], None],
                 focus_cb: Callable[[dict], None] | None = None) -> None:
        super().__init__()
        self.ws = ws
        self.apply_cb = apply_cb
        self.add_wave = add_wave
        self.select_cb = select_cb
        self.focus_cb = focus_cb
        self.sel: dict[str, str] | None = None
        self.result: dict[str, Any] | None = None
        self.wave_sel: set[str] = set()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.inner = QWidget()
        self.lay = QVBoxLayout(self.inner)
        self.lay.setContentsMargins(10, 8, 10, 12)
        self.lay.setSpacing(8)
        self.scroll.setWidget(self.inner)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)

    def rebuild(self, sel: dict[str, str] | None, result: dict[str, Any] | None = None,
                wave_sel: set[str] | None = None) -> None:
        self.sel = sel
        if result is not None:
            self.result = result
        if wave_sel is not None:
            self.wave_sel = wave_sel
        clear_layout(self.lay)
        if sel and sel.get("kind") == "device":
            dev = next((d for d in self.ws.doc.devices if d.id == sel["id"]), None)
            if dev:
                self._device(dev)
                self.lay.addStretch(1)
                return
        if sel and sel.get("kind") == "wire":
            self._wire(sel["id"])
            self.lay.addStretch(1)
            return
        if sel and sel.get("kind") == "label":
            self._label(sel["id"])
            self.lay.addStretch(1)
            return
        if sel and sel.get("kind") == "array":
            self._array(sel["id"])
            self.lay.addStretch(1)
            return
        if sel and sel.get("kind") == "bundle":
            self._bundle(sel["id"])
            self.lay.addStretch(1)
            return
        if sel and sel.get("kind") == "probe":
            self._probe(sel["id"])
            self.lay.addStretch(1)
            return
        self._overview()
        self.lay.addStretch(1)

    # ---------- 器件 ----------
    def _device(self, dev) -> None:
        if dev.type == "BUSTAP":
            defn = {"params": {
                "bundle": {"label": "线束名"},
                "left_groups": {"label": "左侧分组（; 分隔）"},
                "right_groups": {"label": "右侧分组（; 分隔）"},
                "members": {"label": "成员网名（逗号分隔）"},
                "start": {"label": "起始下标（未列成员时）"},
                "count": {"label": "根数（未列成员时）"},
            }, "needs_model": False}
        elif dev.type == "BLOCK":
            defn = {"params": {}, "needs_model": False}
        else:
            defn = self.ws.symbols()[dev.type]
        head = QHBoxLayout()
        name = QLineEdit(dev.name)
        name.setStyleSheet("font-weight:600;font-size:14px;")
        name.editingFinished.connect(
            lambda: self._apply([{"op": "update_device", "device_id": dev.id,
                                  "name": name.text().strip()}]))
        tag = QLabel(dev.type)
        tag.setStyleSheet("background:#f1f5f9;color:#475569;padding:2px 6px;border-radius:4px;")
        head.addWidget(name, 1)
        head.addWidget(tag)
        w = QWidget()
        w.setLayout(head)
        self.lay.addWidget(w)

        box = QGroupBox("实例参数")
        form = QFormLayout(box)
        form.setLabelAlignment(Qt.AlignRight)
        wf = dev.params.get("waveform", "dc")
        array = next((a for a in self.ws.doc.arrays if dev.id in a.device_ids), None)
        from app.arrays import evaluate, format_param

        for key, spec in defn.get("params", {}).items():
            group = spec.get("group")
            if group and group != wf:
                continue
            label = f"{spec.get('label', key)} ({spec.get('unit', '')})"
            governed = bool(array and key in array.rule.param_exprs)
            if spec.get("kind") == "enum":
                cb = QComboBox()
                cb.addItems(spec.get("choices", []))
                cb.setCurrentText(dev.params.get(key, spec.get("default", "")))
                cb.currentTextChanged.connect(
                    lambda v, k=key: self._apply([{"op": "update_device",
                                                   "device_id": dev.id, "params": {k: v}}]))
                form.addRow(label, cb)
            elif governed and array:
                idx = dev.array_index if dev.array_index is not None else 0
                base = self.ws.doc.device(array.base_device_id) or dev
                expr = array.rule.param_exprs.get(key, "")
                try:
                    array_value = format_param(key, evaluate(expr, idx)) if expr else base.params.get(key, "")
                except Exception:  # noqa: BLE001
                    array_value = dev.params.get(key, "")
                row = QWidget()
                h = QHBoxLayout(row)
                h.setContentsMargins(0, 0, 0, 0)
                h.setSpacing(4)
                av = QLabel(array_value)
                av.setStyleSheet("background:#f1f5f9;color:#334155;border-radius:4px;padding:2px 6px;")
                av.setToolTip("阵列值：由阵列规则控制，不能单独改")
                off = QLineEdit(dev.array_offsets.get(key, ""))
                off.setPlaceholderText("自身偏移，如 0.2u")
                off.setToolTip("最终值 = 阵列值 + 自身偏移；只影响这一个器件")
                off.editingFinished.connect(
                    lambda k=key, e=off: self._apply([{
                        "op": "update_device", "device_id": dev.id,
                        "array_offsets": {k: e.text().strip()}}]))
                h.addWidget(QLabel("阵列"))
                h.addWidget(av, 1)
                h.addWidget(QLabel("+偏移"))
                h.addWidget(off, 1)
                form.addRow(label, row)
            else:
                ed = QLineEdit(dev.params.get(key, ""))
                ed.editingFinished.connect(
                    lambda k=key, e=ed: self._apply([{"op": "update_device",
                                                      "device_id": dev.id, "params": {k: e.text()}}]))
                form.addRow(label, ed)
        self.lay.addWidget(box)
        if dev.type == "BLOCK":
            boxm = QGroupBox("模块属性")
            fm = QFormLayout(boxm)
            fm.addRow("模块名", QLabel(dev.block_name or "—"))
            fm.addRow("模块 id", QLabel(dev.block_module or "—"))
            fm.addRow("实例位置", QLabel(f"X={dev.layout.x:g}  Y={dev.layout.y:g}"))
            fm.addRow("封装定义", QLabel("已内嵌" if dev.block_subckt else "LOST / 未绑定"))
            hb = QHBoxLayout()
            edit = QPushButton("编辑符号…")
            edit.clicked.connect(lambda _=False, did=dev.id: self.window()._edit_block(did))
            relink = QPushButton("重新链接…")
            relink.clicked.connect(lambda _=False, did=dev.id: self.window()._relink_block(did))
            hb.addWidget(edit)
            hb.addWidget(relink)
            fm.addRow(hb)
            self.lay.addWidget(boxm)
        if array:
            box_arr = QGroupBox("阵列属性（全体成员）")
            fa = QFormLayout(box_arr)
            governed = ", ".join(sorted(array.rule.param_exprs)) or "（无）"
            count = QSpinBox()
            count.setRange(2, 256)
            count.setValue(array.rule.count)
            px = QDoubleSpinBox()
            px.setRange(-2000, 2000)
            px.setValue(array.rule.pitch_x)
            py = QDoubleSpinBox()
            py.setRange(-2000, 2000)
            py.setValue(array.rule.pitch_y)
            pair = QWidget()
            ph = QHBoxLayout(pair)
            ph.setContentsMargins(0, 0, 0, 0)
            ph.setSpacing(4)
            ph.addWidget(px)
            ph.addWidget(py)
            fa.addRow("成员数 n", count)
            fa.addRow("初始间距 X/Y", pair)
            fa.addRow("受控参数", QLabel(governed))
            note = QLabel("阵列值由规则统一控制；单个器件的差异改上面的“自身偏移”。")
            note.setWordWrap(True)
            note.setStyleSheet("color:#0f766e;font-size:11px;")
            fa.addRow(note)
            hb = QHBoxLayout()
            apply_arr = QPushButton("应用数量/间距")
            apply_arr.clicked.connect(lambda: self._apply([{
                "op": "update_array", "array_id": array.id,
                "rule": {"count": count.value(), "pitch_x": px.value(),
                         "pitch_y": py.value(),
                         "name_pattern": array.rule.name_pattern,
                         "param_exprs": array.rule.param_exprs},
            }]))
            edit_rule = QPushButton("编辑 i 表达式")
            edit_rule.clicked.connect(
                lambda _=False, aid=array.id: self.select_cb({"kind": "array", "id": aid}))
            hb.addWidget(apply_arr)
            hb.addWidget(edit_rule)
            fa.addRow(hb)
            detach = QPushButton("让此器件脱离阵列…")
            detach.setProperty("kind", "danger")
            detach.clicked.connect(lambda: self.detach_array_dialog(dev, array))
            fa.addRow(detach)
            self.lay.addWidget(box_arr)

        if defn.get("needs_model"):
            box2 = QGroupBox("工艺模型（模型参数在库文件里，不在此修改）")
            v = QVBoxLayout(box2)
            cb = QComboBox()
            opts: list[tuple[str, str, str]] = []
            for lib in self.ws.libraries():
                if lib.kind != "model":
                    continue
                for e in self.ws.descriptor(lib.id).get("devices", []):
                    if e.get("model_kind") in ("nmos", "pmos"):
                        opts.append((f"{e.get('display', e['model'])} · {lib.name}",
                                     lib.id, e["model"]))
            cb.addItem("（未绑定）", None)
            for label, lid, model in opts:
                cb.addItem(label, (lid, model))
            cur = None
            if dev.model:
                for i in range(1, cb.count()):
                    if cb.itemData(i) and cb.itemData(i)[1] == dev.model.model:
                        cur = i
                        break
            if cur is not None:
                cb.setCurrentIndex(cur)
            cb.currentIndexChanged.connect(lambda i: self._set_model(dev, cb.itemData(i)))
            v.addWidget(cb)
            if dev.model:
                lib = next((l for l in self.ws.libraries() if l.id == dev.model.library_id), None)
                note = QLabel(nature_label(lib) if lib else "")
                note.setStyleSheet("color:#92400e;font-size:11px;")
                note.setWordWrap(True)
                v.addWidget(note)
            self.lay.addWidget(box2)

        # 引脚 → 节点
        box3 = QGroupBox("SPICE 引脚 → 节点")
        v3 = QVBoxLayout(box3)
        tbl = QTableWidget(0, 3)
        tbl.setHorizontalHeaderLabels(["引脚", "网络", "网表节点"])
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        tbl.verticalHeader().setVisible(False)
        tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        tbl.setMaximumHeight(120)
        view = self.ws.view()
        for pin in dev.pin_positions():
            nid = view.pin_net.get(f"{dev.id}:{pin}")
            net = next((n for n in view.nets if n.id == nid), None)
            r = tbl.rowCount()
            tbl.insertRow(r)
            tbl.setItem(r, 0, QTableWidgetItem(pin))
            tbl.setItem(r, 1, QTableWidgetItem(net.name if net else "（未连接）"))
            tbl.setItem(r, 2, QTableWidgetItem(net.spice_name if net else "—"))
        v3.addWidget(tbl)
        if dev.type in ("NMOS", "PMOS"):
            tip = QLabel("网表顺序为 D G S B（漏/栅/源/体）。")
            tip.setStyleSheet("color:#6b7280;font-size:11px;")
            v3.addWidget(tip)
        self.lay.addWidget(box3)

        # 波形快捷
        cur = None
        if self.result:
            cur = next((s for s in self.result["series"]
                        if s.get("device_id") == dev.id and s["kind"] == "current"), None)
        if cur:
            b = QPushButton("已在波形中" if cur["expr"] in self.wave_sel else f"查看电流波形 {cur['label']}")
            b.clicked.connect(lambda: self.add_wave(cur["expr"]))
            self.lay.addWidget(b)

        # 布局
        box4 = QGroupBox("布局")
        h = QHBoxLayout(box4)
        sx = QSpinBox(); sx.setRange(-20000, 20000); sx.setSingleStep(10); sx.setValue(int(dev.layout.x))
        sy = QSpinBox(); sy.setRange(-20000, 20000); sy.setSingleStep(10); sy.setValue(int(dev.layout.y))
        sx.editingFinished.connect(lambda: self._apply([{"op": "move_device", "device_id": dev.id, "x": sx.value()}]))
        sy.editingFinished.connect(lambda: self._apply([{"op": "move_device", "device_id": dev.id, "y": sy.value()}]))
        h.addWidget(QLabel("X")); h.addWidget(sx)
        h.addWidget(QLabel("Y")); h.addWidget(sy)
        rot = QPushButton("旋转 90°")
        rot.clicked.connect(lambda: self._apply([{"op": "move_device", "device_id": dev.id,
                                                  "rot": (dev.layout.rot + 90) % 360}]))
        mir = QPushButton("镜像")
        mir.clicked.connect(lambda: self._apply([{"op": "move_device", "device_id": dev.id,
                                                  "mirror": not dev.layout.mirror}]))
        h.addWidget(rot); h.addWidget(mir)
        self.lay.addWidget(box4)

        dele = QPushButton("删除器件")
        dele.setProperty("kind", "danger")
        dele.clicked.connect(lambda: (self.select_cb(None),
                                      self._apply([{"op": "delete_device", "device_id": dev.id}])))
        self.lay.addWidget(dele)

    def _set_model(self, dev, data) -> None:
        if not data:
            return
        lid, model = data
        self._apply([{"op": "update_device", "device_id": dev.id,
                      "model": {"library_id": lid, "model": model}}])

    # ---------- 导线 ----------
    def _wire(self, wid: str) -> None:
        w = next((x for x in self.ws.doc.wires if x.id == wid), None)
        if not w:
            return
        view = self.ws.view()
        net = next((n for n in view.nets if wid in n.wire_ids), None)
        lbl = QLabel(f"导线 {wid}")
        lbl.setFont(MONO)
        self.lay.addWidget(lbl)
        form = QFormLayout()
        form.addRow("所属网络", QLabel(net.name if net else "—"))
        form.addRow("网表节点", QLabel(net.spice_name if net else "—"))
        form.addRow("折点数", QLabel(str(len(w.points))))
        box = QGroupBox("连接")
        box.setLayout(form)
        self.lay.addWidget(box)

        if net and self.result:
            s = next((x for x in self.result["series"]
                      if x.get("net_id") == net.id and x["kind"] == "voltage"), None)
            if s:
                b = QPushButton("已在波形中" if s["expr"] in self.wave_sel else f"加入波形 {s['label']}")
                b.clicked.connect(lambda: self.add_wave(s["expr"]))
                self.lay.addWidget(b)

        dele = QPushButton("删除导线")
        dele.setProperty("kind", "danger")
        dele.clicked.connect(lambda: (self.select_cb(None),
                                      self._apply([{"op": "delete_wire", "wire_id": wid}])))
        self.lay.addWidget(dele)

    # ---------- 标签 ----------
    def _label(self, lid: str) -> None:
        lb = next((x for x in self.ws.doc.labels if x.id == lid), None)
        if not lb:
            return
        box = QGroupBox("网名标签")
        form = QFormLayout(box)
        ed = QLineEdit(lb.text)
        ed.editingFinished.connect(lambda: self._apply([{"op": "update_label",
                                                         "label_id": lid, "text": ed.text().strip()}]))
        form.addRow("网名", ed)
        self.lay.addWidget(box)
        tip = QLabel("同名标签在 SPICE 里是同一个节点，会自动合并；0 表示地。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        self.lay.addWidget(tip)

        net = next((n for n in self.ws.view().nets if lid in n.label_ids), None)
        if net and self.result:
            s = next((x for x in self.result["series"]
                      if x.get("net_id") == net.id and x["kind"] == "voltage"), None)
            if s:
                b = QPushButton("已在波形中" if s["expr"] in self.wave_sel else f"加入波形 {s['label']}")
                b.clicked.connect(lambda: self.add_wave(s["expr"]))
                self.lay.addWidget(b)

        dele = QPushButton("删除标签")
        dele.setProperty("kind", "danger")
        dele.clicked.connect(lambda: (self.select_cb(None),
                                      self._apply([{"op": "delete_label", "label_id": lid}])))
        self.lay.addWidget(dele)

    def _array(self, aid: str) -> None:
        from app.arrays import ArrayExprError, evaluate, format_param

        array = next((a for a in self.ws.doc.arrays if a.id == aid), None)
        if not array:
            return
        members = [self.ws.doc.device(did) for did in array.device_ids]
        members = [d for d in members if d]
        base = self.ws.doc.device(array.base_device_id) or (members[0] if members else None)
        if base is None:
            return
        head = QLabel(f"阵列 · {array.name}")
        head.setStyleSheet("font-weight:600;font-size:14px;")
        self.lay.addWidget(head)
        box = QGroupBox("复制规则")
        form = QFormLayout(box)
        name = QLineEdit(array.name)
        count = QSpinBox(); count.setRange(2, 256); count.setValue(array.rule.count)
        px = QDoubleSpinBox(); px.setRange(-2000, 2000); px.setValue(array.rule.pitch_x)
        py = QDoubleSpinBox(); py.setRange(-2000, 2000); py.setValue(array.rule.pitch_y)
        pattern = QLineEdit(array.rule.name_pattern)
        form.addRow("名称", name)
        form.addRow("数量 n", count)
        pair = QWidget()
        pair_row = QHBoxLayout(pair)
        pair_row.setContentsMargins(0, 0, 0, 0)
        pair_row.setSpacing(4)
        pair_row.addWidget(px)
        pair_row.addWidget(py)
        form.addRow("初始间距 X/Y", pair)
        form.addRow("命名模板", pattern)
        form.addRow("基准器件", QLabel(f"{base.name} · {base.type}"))
        self.lay.addWidget(box)

        tbl = QTableWidget(0, 3)
        tbl.setHorizontalHeaderLabels(["参数", "基准值", "i 表达式"])
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.verticalHeader().setVisible(False)
        tbl.setMinimumHeight(190)
        keys = list(dict.fromkeys(list(base.params.keys()) + list(array.rule.param_exprs.keys())))
        for key in keys:
            r = tbl.rowCount()
            tbl.insertRow(r)
            tbl.setItem(r, 0, QTableWidgetItem(key))
            tbl.setItem(r, 1, QTableWidgetItem(str(base.params.get(key, ""))))
            tbl.setItem(r, 2, QTableWidgetItem(array.rule.param_exprs.get(key, "")))
        self.lay.addWidget(tbl)
        preview = QLabel("")
        preview.setWordWrap(True)
        preview.setStyleSheet("color:#475569;font-size:11px;")
        self.lay.addWidget(preview)

        def expressions() -> dict[str, str]:
            out = {}
            for r in range(tbl.rowCount()):
                key = tbl.item(r, 0).text().strip()
                expr = (tbl.item(r, 2).text() if tbl.item(r, 2) else "").strip()
                if key and expr:
                    out[key] = expr
            return out

        def refresh_preview(*_):
            exprs = expressions()
            try:
                bits = []
                for i in (0, 1, max(2, count.value() - 1)):
                    vals = [f"{k}={format_param(k, evaluate(v, i))}" for k, v in exprs.items()]
                    bits.append(f"i={i}: " + (", ".join(vals) or "沿用基准值"))
                preview.setText("预览 · " + " ｜ ".join(bits))
                preview.setStyleSheet("color:#475569;font-size:11px;")
            except ArrayExprError as e:
                preview.setText(f"表达式错误：{e}")
                preview.setStyleSheet("color:#b91c1c;font-size:11px;")

        tbl.itemChanged.connect(refresh_preview)
        count.valueChanged.connect(refresh_preview)
        refresh_preview()

        def apply_rule() -> None:
            self._apply([{
                "op": "update_array", "array_id": aid,
                "name": name.text().strip() or array.name,
                "rule": {
                    "count": count.value(),
                    "pitch_x": px.value(), "pitch_y": py.value(),
                    "name_pattern": pattern.text().strip() or "{base}_{i}",
                    "param_exprs": expressions(),
                },
            }])

        apply_btn = QPushButton("应用规则并同步全组")
        apply_btn.setProperty("kind", "primary")
        apply_btn.clicked.connect(apply_rule)
        self.lay.addWidget(apply_btn)
        tip = QLabel("表达式里 i 从 0 开始，例如 (1+i)*1u 会让第 1 个为 1u、第 2 个为 2u。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        self.lay.addWidget(tip)

        status = QLabel(f"{len(members)} 个成员 · " +
                        ("已折叠" if array.collapsed else "已展开") +
                        " · 位置可单独拖动")
        self.lay.addWidget(status)
        toggle = QPushButton("展开阵列" if array.collapsed else "折叠阵列")
        toggle.clicked.connect(lambda: self._apply([{"op": "toggle_array", "array_id": aid,
                                                       "collapsed": not array.collapsed}]))
        self.lay.addWidget(toggle)
        dele = QPushButton("解除阵列（保留器件）")
        dele.setProperty("kind", "danger")
        dele.clicked.connect(lambda: self._apply([{"op": "delete_array", "array_id": aid}]))
        self.lay.addWidget(dele)

    def _bundle(self, bid: str) -> None:
        bundle = self.ws.doc.bundle(bid)
        if not bundle:
            return
        head = QLabel(f"线束 · {bundle.name}")
        head.setStyleSheet("font-weight:600;font-size:14px;")
        self.lay.addWidget(head)
        box = QGroupBox("线束属性（成员仍是彼此独立的线）")
        form = QFormLayout(box)
        name = QLineEdit(bundle.name)
        members = QLineEdit(", ".join(bundle.members))
        count = QSpinBox()
        count.setRange(1, 256)
        count.setValue(max(1, len(bundle.members)))
        form.addRow("名称", name)
        form.addRow("成员", members)
        form.addRow("根数", count)

        # 改根数时按“名称[起始+i]”自动重写成员，不用逐个敲。
        import re as _re
        start = 0
        if bundle.members:
            m0 = _re.search(r"\[(\d+)\]", bundle.members[0])
            if m0:
                start = int(m0.group(1))

        def _sync_members(n: int) -> None:
            base = name.text().strip() or bundle.name
            members.setText(", ".join(f"{base}[{start + i}]" for i in range(n)))
        count.valueChanged.connect(_sync_members)
        form.addRow(QLabel("改根数会自动按当前名称重写成员"),)
        self.lay.addWidget(box)
        note = QLabel("线束只影响画法，不产生公共节点；分线器按成员名把线拆开/合上。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#6b7280;font-size:11px;")
        self.lay.addWidget(note)
        apply_btn = QPushButton("应用线束成员")
        apply_btn.clicked.connect(lambda: self._apply([{
            "op": "update_bundle", "bundle_id": bid,
            "name": name.text().strip() or bundle.name,
            "members": [x.strip() for x in members.text().replace(";", ",").split(",") if x.strip()],
        }]))
        self.lay.addWidget(apply_btn)
        dele = QPushButton("删除线束（导线/网络保留）")
        dele.setProperty("kind", "danger")
        dele.clicked.connect(lambda: self._apply([{"op": "delete_bundle", "bundle_id": bid}]))
        self.lay.addWidget(dele)

    def _probe(self, pid: str) -> None:
        probe = next((p for p in self.ws.doc.probes if p.id == pid), None)
        if not probe:
            return
        head = QLabel(f"探针 · {probe.label}")
        head.setStyleSheet("font-weight:600;font-size:14px;")
        self.lay.addWidget(head)
        box = QGroupBox("探针")
        form = QFormLayout(box)
        form.addRow("类型", QLabel("节点电压" if probe.kind == "voltage" else "支路电流"))
        form.addRow("表达式", QLabel(probe.expr or "（运行仿真时解析）"))
        label = QLineEdit(probe.label)
        form.addRow("显示名", label)
        self.lay.addWidget(box)
        save = QPushButton("保存显示名")
        save.clicked.connect(lambda: self._apply([{"op": "update_probe", "probe_id": pid,
                                                   "label": label.text().strip()}]))
        self.lay.addWidget(save)
        dele = QPushButton("移除探针")
        dele.setProperty("kind", "danger")
        dele.clicked.connect(lambda: self._apply([{"op": "delete_probe", "probe_id": pid}]))
        self.lay.addWidget(dele)

    # ---------- 概览 ----------
    def _overview(self) -> None:
        proj = self.ws.project
        view = self.ws.view()
        box = QGroupBox("工程")
        form = QFormLayout(box)
        form.addRow("名称", QLabel(proj.name))
        form.addRow("版本", QLabel(f"v{proj.version}"))
        form.addRow("器件 / 导线 / 标签",
                    QLabel(f"{len(self.ws.doc.devices)} / {len(self.ws.doc.wires)} / {len(self.ws.doc.labels)}"))
        form.addRow("网络数", QLabel(str(len(view.nets))))
        form.addRow("阵列 / 线束 / 探针",
                    QLabel(f"{len(self.ws.doc.arrays)} / {len(self.ws.doc.bundles)} / "
                           f"{len(self.ws.doc.probes)}"))
        form.addRow("工程目录", QLabel(str(proj.path)))
        form.addRow("电气哈希", QLabel(self.ws.doc.electrical_hash()[:12]))
        self.lay.addWidget(box)

        errs = [d for d in view.diagnostics if d.level == "error"]
        warns = [d for d in view.diagnostics if d.level == "warning"]
        box2 = QGroupBox(f"检查结果（{len(errs)} 错误 / {len(warns)} 警告）")
        v = QVBoxLayout(box2)
        if not view.diagnostics:
            v.addWidget(QLabel("没有发现问题"))
        for d in errs:
            lb = ClickLabel("✕ " + d.message, d.model_dump())
            lb.setWordWrap(True)
            lb.setStyleSheet("color:#b91c1c;font-size:11px;")
            if self.focus_cb:
                lb.clicked.connect(self.focus_cb)
            v.addWidget(lb)
        for d in warns:
            lb = ClickLabel("! " + d.message, d.model_dump())
            lb.setWordWrap(True)
            lb.setStyleSheet("color:#b45309;font-size:11px;")
            if self.focus_cb:
                lb.clicked.connect(self.focus_cb)
            v.addWidget(lb)
        self.lay.addWidget(box2)

        tip = QLabel("提示：点击器件/导线/标签查看属性；按 R 从引脚或导线开始走线，"
                     "按 N 放网名，按 B 画线束，按 P 加探针。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        self.lay.addWidget(tip)

    def detach_array_dialog(self, dev, array) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("脱离阵列")
        box.setText(
            f"{dev.name} 将脱离「{array.name}」，保留当前参数（阵列值 + 自身偏移）。\n\n"
            "其余成员怎么处理？")
        keep = box.addButton("保持原序号", QMessageBox.AcceptRole)
        fill = box.addButton("自动补位", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (keep, fill):
            return
        self._apply([{
            "op": "detach_array_member", "device_id": dev.id,
            "renumber": clicked is fill,
        }])

    def _apply(self, ops: list) -> None:
        self.apply_cb(ops, "")


class SimPanel(QWidget):
    def __init__(self, ws: Workspace, run_cb: Callable[[str, dict], None],
                 cancel_cb: Callable[[], None], refresh_nl: Callable[[], dict],
                 batch_cb: Callable[[int], None] | None = None,
                 apply_cb: Callable[[list, str], None] | None = None,
                 script_cb: Callable[[], None] | None = None) -> None:
        super().__init__()
        self.ws = ws
        self.run_cb = run_cb
        self.cancel_cb = cancel_cb
        self.refresh_nl = refresh_nl
        self.batch_cb = batch_cb
        self.apply_cb = apply_cb
        self.script_cb = script_cb
        self.run_id: str | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)

        box = QGroupBox("分析类型")
        h = QHBoxLayout(box)
        self.analysis = QComboBox()
        self.analysis.addItem("OP 工作点", "op")
        self.analysis.addItem("瞬态", "tran")
        self.analysis.addItem("AC 小信号", "ac")
        self.analysis.addItem("DC 扫描", "dc")
        self.analysis.addItem("噪声", "noise")
        self.analysis.addItem("传输函数", "xf")
        h.addWidget(self.analysis)
        lay.addWidget(box)

        box2 = QGroupBox("设置")
        form = QFormLayout(box2)
        self.tran_step = QLineEdit("10p")
        self.tran_stop = QLineEdit("2n")
        self.ac_start = QLineEdit("1k")
        self.ac_stop = QLineEdit("100Meg")
        self.dc_source = QLineEdit("V1")
        self.dc_start = QLineEdit("0")
        self.dc_stop = QLineEdit("1.2")
        self.dc_step = QLineEdit("0.01")
        self.noise_output = QLineEdit("v(out)")
        self.noise_input = QLineEdit("V1")
        self.xf_output = QLineEdit("v(out)")
        self.xf_input = QLineEdit("V1")
        self.extra = QLineEdit("")
        self.extra.setPlaceholderText("额外分析行，可留空，如：tran 1p 2n")
        self.corner = QComboBox()
        self.temp = QDoubleSpinBox(); self.temp.setRange(-55, 200); self.temp.setValue(27)
        form.addRow("步长 step", self.tran_step)
        form.addRow("终止 stop", self.tran_stop)
        form.addRow("AC 起始", self.ac_start)
        form.addRow("AC 终止", self.ac_stop)
        form.addRow("DC 源", self.dc_source)
        form.addRow("DC 起/止/步", self._triple(self.dc_start, self.dc_stop, self.dc_step))
        form.addRow("噪声 输出/输入", self._pair(self.noise_output, self.noise_input))
        form.addRow("传输 输出/输入", self._pair(self.xf_output, self.xf_input))
        form.addRow("额外分析", self.extra)
        form.addRow("工艺角", self.corner)
        form.addRow("温度 °C", self.temp)
        lay.addWidget(box2)

        boxp = QGroupBox("探针（有探针时只保存这些曲线）")
        vp = QVBoxLayout(boxp)
        self.probe_list = QListWidget()
        self.probe_list.setMaximumHeight(86)
        self.probe_list.setStyleSheet("QListWidget{font-size:11px;}")
        vp.addWidget(self.probe_list)
        hp = QHBoxLayout()
        b_rm = QPushButton("移除选中探针")
        b_rm.setProperty("kind", "ghost")
        b_rm.clicked.connect(self._remove_probe)
        hp.addWidget(b_rm)
        hp.addStretch(1)
        vp.addLayout(hp)
        lay.addWidget(boxp)

        h2 = QHBoxLayout()
        self.btn_run = QPushButton("运行仿真")
        self.btn_run.setProperty("kind", "primary")
        self.btn_cancel = QPushButton("终止")
        self.btn_cancel.setEnabled(False)
        self.btn_run.clicked.connect(self._run)
        self.btn_cancel.clicked.connect(self.cancel_cb)
        h2.addWidget(self.btn_run, 2)
        h2.addWidget(self.btn_cancel, 1)
        lay.addLayout(h2)

        import os as _os
        h3 = QHBoxLayout()
        h3.addWidget(QLabel("并发数"))
        self.parallel = QSpinBox()
        self.parallel.setRange(1, max(1, _os.cpu_count() or 4))
        self.parallel.setValue(min(4, max(1, _os.cpu_count() or 4)))
        self.parallel.setToolTip("批量跑多个分析/工艺角时同时开几个 ngspice 进程")
        self.btn_batch = QPushButton("批量 / 工艺角…")
        self.btn_batch.setProperty("kind", "ghost")
        self.btn_batch.clicked.connect(
            lambda: self.batch_cb(self.parallel.value()) if self.batch_cb else None)
        h3.addWidget(self.parallel)
        h3.addWidget(self.btn_batch, 2)
        lay.addLayout(h3)

        h4 = QHBoxLayout()
        b_save = QPushButton("保存 sim.json")
        b_save.setToolTip("把当前仿真设置写进工程目录的 sim.json，AI 可直接读取")
        b_save.clicked.connect(self._save_setup)
        b_load = QPushButton("从 sim.json 载入")
        b_load.setProperty("kind", "ghost")
        b_load.clicked.connect(self._load_setup)
        h4.addWidget(b_save, 1)
        h4.addWidget(b_load, 1)
        if script_cb:
            b_script = QPushButton("自定义脚本…")
            b_script.clicked.connect(script_cb)
            h4.addWidget(b_script, 1)
        lay.addLayout(h4)

        self.status = QLabel("就绪")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size:11px;color:#374151;")
        lay.addWidget(self.status)

        self.op_table = QTableWidget(0, 4)
        self.op_table.setHorizontalHeaderLabels(["器件", "电流", "Vgs", "Vth"])
        self.op_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.op_table.verticalHeader().setVisible(False)
        self.op_table.setMaximumHeight(150)
        lay.addWidget(self.op_table)

        self.tabs = QTabWidget()
        self.nl = QPlainTextEdit()
        self.nl.setFont(MONO)
        self.nl.setReadOnly(True)
        self.log = QPlainTextEdit()
        self.log.setFont(MONO)
        self.log.setReadOnly(True)
        self.tabs.addTab(self.nl, "网表")
        self.tabs.addTab(self.log, "日志")
        lay.addWidget(self.tabs, 1)

        self.analysis.currentIndexChanged.connect(self._sync_fields)
        self._sync_fields()

    def sync_from_doc(self) -> None:
        sim = self.ws.doc.sim
        self.tran_step.setText(sim.tran_step)
        self.tran_stop.setText(sim.tran_stop)
        self.ac_start.setText(sim.ac_fstart)
        self.ac_stop.setText(sim.ac_fstop)
        self.dc_source.setText(sim.dc_source)
        self.dc_start.setText(sim.dc_start)
        self.dc_stop.setText(sim.dc_stop)
        self.dc_step.setText(sim.dc_step)
        self.noise_output.setText(sim.noise_output)
        self.noise_input.setText(sim.noise_input)
        self.xf_output.setText(sim.xf_output)
        self.xf_input.setText(sim.xf_input)
        self.extra.setText("; ".join(sim.extra_analyses))
        idx = {"op": 0, "tran": 1, "ac": 2, "dc": 3, "noise": 4, "xf": 5}.get(sim.analysis, 1)
        self.analysis.setCurrentIndex(idx)
        self.temp.setValue(float(sim.temperature))
        self.corner.clear()
        self.corner.addItem("（库默认）", None)
        seen = set()
        for lib in self.ws.libraries():
            for c in self.ws.descriptor(lib.id).get("corners", []):
                name = c.get("name")
                if name and name not in seen:
                    seen.add(name)
                    self.corner.addItem(name, name)
        if sim.corner:
            i = self.corner.findData(sim.corner)
            if i >= 0:
                self.corner.setCurrentIndex(i)
        self._sync_fields()
        self.refresh_netlist()

    def _pair(self, a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        h.addWidget(a)
        h.addWidget(b)
        return w

    def _triple(self, a: QWidget, b: QWidget, c: QWidget) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        h.addWidget(a)
        h.addWidget(b)
        h.addWidget(c)
        return w

    def refresh_probes(self) -> None:
        self.probe_list.clear()
        for probe in self.ws.doc.probes:
            item = QListWidgetItem(
                f"{'V' if probe.kind == 'voltage' else 'I'} · {probe.label}")
            item.setData(Qt.UserRole, probe.id)
            self.probe_list.addItem(item)

    def _remove_probe(self) -> None:
        item = self.probe_list.currentItem()
        if not item or not self.apply_cb:
            return
        self.apply_cb([{"op": "delete_probe", "probe_id": item.data(Qt.UserRole)}],
                      "移除探针")

    def _save_setup(self) -> None:
        try:
            self.ws.project.save_sim_setup()
            self.status.setText(f"已保存仿真设置：{self.ws.project.sim_file}")
            self.status.setStyleSheet("font-size:11px;color:#047857;")
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"保存失败：{e}")
            self.status.setStyleSheet("font-size:11px;color:#b91c1c;")

    def _load_setup(self) -> None:
        import json

        f = self.ws.project.sim_file
        if not f.exists():
            self.status.setText("sim.json 还不存在，先保存一次")
            return
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            settings = data.get("settings") or data
            if self.apply_cb:
                self.apply_cb([{"op": "set_sim", "sim": settings}], "载入仿真设置")
                self.sync_from_doc()
                self.status.setText(f"已载入 {f.name}")
                self.status.setStyleSheet("font-size:11px;color:#047857;")
        except Exception as e:  # noqa: BLE001
            self.status.setText(f"载入失败：{e}")
            self.status.setStyleSheet("font-size:11px;color:#b91c1c;")

    def _sync_fields(self) -> None:
        a = self.analysis.currentData()
        for w in (self.tran_step, self.tran_stop):
            w.setEnabled(a == "tran")
        for w in (self.ac_start, self.ac_stop):
            w.setEnabled(a == "ac")
        for w in (self.dc_source, self.dc_start, self.dc_stop, self.dc_step):
            w.setEnabled(a == "dc")
        for w in (self.noise_output, self.noise_input):
            w.setEnabled(a == "noise")
        for w in (self.xf_output, self.xf_input):
            w.setEnabled(a == "xf")
        self.refresh_netlist()

    def refresh_netlist(self) -> None:
        try:
            nl = self.refresh_nl()
        except Exception as e:  # noqa: BLE001
            self.nl.setPlainText(f"网表生成失败：{e}")
            return
        self.nl.setPlainText(nl["text"])
        self.refresh_probes()
        if nl["errors"]:
            self.status.setText("网表错误：" + "；".join(nl["errors"][:3]))
            self.status.setStyleSheet("font-size:11px;color:#b91c1c;")

    def _run(self) -> None:
        a = self.analysis.currentData()
        settings = {
            "tran_step": self.tran_step.text().strip(),
            "tran_stop": self.tran_stop.text().strip(),
            "ac_fstart": self.ac_start.text().strip(),
            "ac_fstop": self.ac_stop.text().strip(),
            "dc_source": self.dc_source.text().strip(),
            "dc_start": self.dc_start.text().strip(),
            "dc_stop": self.dc_stop.text().strip(),
            "dc_step": self.dc_step.text().strip(),
            "noise_output": self.noise_output.text().strip(),
            "noise_input": self.noise_input.text().strip(),
            "xf_output": self.xf_output.text().strip(),
            "xf_input": self.xf_input.text().strip(),
            "extra_analyses": [x.strip() for x in self.extra.text().split(";") if x.strip()],
            "temperature": self.temp.value(),
            "corner": self.corner.currentData(),
        }
        self.run_cb(a, settings)

    def set_running(self, running: bool) -> None:
        self.btn_run.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        self.btn_run.setText("仿真中…" if running else "运行仿真")

    def show_status(self, info: dict | None, result: dict | None) -> None:
        if not info:
            return
        snap = info.get("snapshot") or {}
        st = info.get("status")
        color = "#047857" if st == "done" else "#b91c1c" if st in ("failed", "cancelled") else "#374151"
        parts = [f"状态：{st}"]
        if snap:
            parts.append(f"绑定 v{snap.get('doc_version')}")
            parts.append(f"{snap.get('corner') or '默认'} / {snap.get('temperature')}°C")
            parts.append(str(snap.get("ngspice_version") or ""))
        if info.get("error"):
            parts.append(info["error"][:200])
        self.status.setText(" · ".join(p for p in parts if p))
        self.status.setStyleSheet(f"font-size:11px;color:{color};")

        self.op_table.setRowCount(0)
        if result and result.get("op"):
            for _nid, nd in (result["op"].get("nodes") or {}).items():
                r = self.op_table.rowCount()
                self.op_table.insertRow(r)
                self.op_table.setItem(r, 0, QTableWidgetItem(nd["name"]))
                self.op_table.setItem(r, 1, QTableWidgetItem(f"{nd['v']:.4f} V"))
            for _did, dd in (result["op"].get("devices") or {}).items():
                r = self.op_table.rowCount()
                self.op_table.insertRow(r)
                self.op_table.setItem(r, 0, QTableWidgetItem(dd.get("name", "")))
                self.op_table.setItem(r, 1, QTableWidgetItem(fmt_si(dd.get("i"), "A", 3)))
                self.op_table.setItem(r, 2, QTableWidgetItem(
                    f"{dd['vgs']:.3f}" if "vgs" in dd else "—"))
                self.op_table.setItem(r, 3, QTableWidgetItem(
                    f"{dd['vth']:.3f}" if "vth" in dd else "—"))

    def set_log(self, text: str) -> None:
        self.log.setPlainText(text)


class HistoryPanel(QWidget):
    def __init__(self, ws: Workspace, undo_cb, redo_cb, restore_cb) -> None:
        super().__init__()
        self.ws = ws
        self.undo_cb = undo_cb
        self.redo_cb = redo_cb
        self.restore_cb = restore_cb

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        h = QHBoxLayout()
        b1 = QPushButton("撤销")
        b2 = QPushButton("重做")
        b1.clicked.connect(undo_cb)
        b2.clicked.connect(redo_cb)
        h.addWidget(b1)
        h.addWidget(b2)
        lay.addLayout(h)

        self.list = QListWidget()
        self.list.setStyleSheet("QListWidget{font-size:11px;}")
        self.list.itemClicked.connect(self._pick)
        lay.addWidget(self.list, 1)

        self.diff = QTableWidget(0, 2)
        self.diff.setHorizontalHeaderLabels(["版本差异", ""])
        self.diff.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.diff.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.diff.verticalHeader().setVisible(False)
        self.diff.setMaximumHeight(190)
        lay.addWidget(self.diff)

        self.btn_restore = QPushButton("恢复到选中版本")
        self.btn_restore.setEnabled(False)
        self.btn_restore.clicked.connect(self._restore)
        lay.addWidget(self.btn_restore)
        self._picked: int | None = None

    def refresh(self) -> None:
        self.list.clear()
        for r in self.ws.history():
            tag = "AI" if r.author == "ai" else ("人" if r.author == "human" else r.author)
            it = QListWidgetItem(f"v{r.version}  [{tag}]  {r.summary}")
            it.setData(Qt.UserRole, r.version)
            it.setToolTip(r.ts)
            self.list.addItem(it)

    def _pick(self, item: QListWidgetItem) -> None:
        v = item.data(Qt.UserRole)
        self._picked = v
        self.btn_restore.setEnabled(v > 0)
        try:
            d = self.ws.diff(max(0, v - 1), v)
        except Exception as e:  # noqa: BLE001
            self.diff.setRowCount(0)
            return
        self.diff.setRowCount(0)
        rows: list[tuple[str, str, str]] = []
        for x in d["devices"]["added"]:
            rows.append(("+ 器件", f"{x['name']} ({x['type']})", "#047857"))
        for x in d["devices"]["removed"]:
            rows.append(("− 器件", f"{x['name']} ({x['type']})", "#b91c1c"))
        for x in d["devices"]["changed"]:
            txt = []
            for k, val in x["changes"].items():
                if k == "params":
                    txt += [f"{pk}: {pv['from']} → {pv['to']}" for pk, pv in val.items()]
                else:
                    txt.append(f"{k}: {val['from']} → {val['to']}")
            rows.append(("改 " + x["name"], "; ".join(txt), "#b45309"))
        for x in d["wires"]["added"]:
            rows.append(("+ 导线", "", "#047857"))
        for x in d["wires"]["removed"]:
            rows.append(("− 导线", "", "#b91c1c"))
        for x in d["labels"]["added"]:
            rows.append(("+ 标签", x["text"], "#047857"))
        for x in d["labels"]["removed"]:
            rows.append(("− 标签", x["text"], "#b91c1c"))
        for a, b, col in rows:
            r = self.diff.rowCount()
            self.diff.insertRow(r)
            i1 = QTableWidgetItem(a)
            i2 = QTableWidgetItem(b)
            i1.setForeground(QColor(col))
            i2.setForeground(QColor(col))
            self.diff.setItem(r, 0, i1)
            self.diff.setItem(r, 1, i2)

    def _restore(self) -> None:
        if self._picked is not None:
            self.restore_cb(self._picked)


class AiPanel(QWidget):
    def __init__(self, ws: Workspace, policy_cb, review_cb, open_review_cb=None,
                 help_cb=None, http_cb=None, selfcheck_cb=None, log_cb=None) -> None:
        super().__init__()
        self.ws = ws
        self.policy_cb = policy_cb
        self.review_cb = review_cb
        self.open_review_cb = open_review_cb
        self.help_cb = help_cb
        self.http_cb = http_cb
        self.selfcheck_cb = selfcheck_cb
        self.log_cb = log_cb

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(10, 8, 10, 10)
        scroller.setWidget(inner)
        outer.addWidget(scroller)

        box = QGroupBox("AI 权限策略")
        v = QVBoxLayout(box)
        self.cb_preview = QCheckBox("AI 改动先出对比图（不直接应用）")
        self.cb_preview.toggled.connect(self._toggle_preview)
        v.addWidget(self.cb_preview)
        self.p_param = QCheckBox("参数修改自动应用")
        self.p_topo = QCheckBox("拓扑修改自动应用（不勾选则需人工审阅）")
        self.p_meta = QCheckBox("工程设置自动应用")
        for cb, key in ((self.p_param, "param"), (self.p_topo, "topology"), (self.p_meta, "meta")):
            cb.toggled.connect(lambda on, k=key: self.policy_cb(k, "auto" if on else "review"))
            v.addWidget(cb)
        lay.addWidget(box)

        box2 = QGroupBox("待审阅修改")
        v2 = QVBoxLayout(box2)
        self.rev_list = QListWidget()
        self.rev_list.setMaximumHeight(120)
        v2.addWidget(self.rev_list)
        h = QHBoxLayout()
        b0 = QPushButton("打开对比审阅…")
        b0.setProperty("kind", "primary")
        b1 = QPushButton("直接应用")
        b2 = QPushButton("拒绝")
        b0.clicked.connect(self._open_selected)
        b1.clicked.connect(lambda: self._review(True))
        b2.clicked.connect(lambda: self._review(False))
        h.addWidget(b0)
        h.addWidget(b1)
        h.addWidget(b2)
        v2.addLayout(h)
        lay.addWidget(box2)

        box3 = QGroupBox("AI 接口（随软件自动开启，关闭软件即停）")
        v3 = QVBoxLayout(box3)
        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setFont(MONO)
        txt.setMaximumHeight(112)
        txt.setPlainText(
            "GET  http://127.0.0.1:8017/api/ai/circuit\n"
            "GET  /api/ai/query?kind=devices|nets|pins|diagnostics\n"
            "POST /api/ai/apply   {base_version, ops, author:\"ai\"}\n"
            "POST /api/ai/simulate {analysis, settings}\n"
            "GET  /api/ai/results/{run_id}\n\n"
            "示例客户端：examples/ai_client.py"
        )
        self.http_state = QLabel("接口状态：检查中…")
        self.http_state.setWordWrap(True)
        self.http_state.setStyleSheet("font-size:11px;color:#6b7280;")
        self.http_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.http_state.setStyleSheet(
            "font-size:12px;background:#eef2ff;border:1px solid #c7d2fe;"
            "border-radius:8px;padding:8px 10px;")
        v3.addWidget(self.http_state)
        hint = QLabel("接口细节放在「帮助」里；这里只显示 AI 名字和它用人类语言写的进展。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6b7280;font-size:11px;")
        v3.addWidget(hint)

        hb = QHBoxLayout()
        self.btn_http = QPushButton("启动 AI 接口")
        self.btn_http.clicked.connect(self._toggle_http)
        b_check = QPushButton("自检")
        b_check.setToolTip("真实请求一次 health / help / circuit，确认外部 AI 能不能连")
        b_check.clicked.connect(lambda: self.selfcheck_cb() if self.selfcheck_cb else None)
        b_help = QPushButton("帮助")
        b_help.clicked.connect(lambda: self.help_cb() if self.help_cb else None)
        hb.addWidget(self.btn_http, 2)
        hb.addWidget(b_check, 1)
        hb.addWidget(b_help, 1)
        v3.addLayout(hb)

        self.ai_online = QLabel("在线 AI：—")
        self.ai_online.setWordWrap(True)
        self.ai_online.setStyleSheet(
            "font-size:12px;background:#ecfdf5;border:1px solid #a7f3d0;"
            "border-radius:8px;padding:6px 8px;color:#065f46;")
        v3.addWidget(self.ai_online)
        self.ai_feed = QListWidget()
        self.ai_feed.setMaximumHeight(150)
        self.ai_feed.setStyleSheet("QListWidget{font-size:11px;}")
        v3.addWidget(self.ai_feed)
        self.ai_log = QPlainTextEdit()   # 仅供“详细日志”导出，不在界面显示命令行
        self.ai_log.setVisible(False)
        lay.insertWidget(0, box3)      # 接口状态放最上面，不用滚动就能看到

        box4 = QGroupBox("把这个复制给别的 AI（它自己会找入口）")
        v4 = QVBoxLayout(box4)
        try:
            from app.help import entry as _entry

            _prompt = _entry()["prompt"]
        except Exception as e:  # noqa: BLE001
            _prompt = f"（生成失败：{e}）\n先 GET http://127.0.0.1:8017/api/ai/help"
        self.entry_text = QPlainTextEdit()
        self.entry_text.setReadOnly(True)
        self.entry_text.setFont(MONO)
        self.entry_text.setMaximumHeight(118)
        self.entry_text.setPlainText(_prompt)
        self._entry_base = "http://127.0.0.1:8017"
        v4.addWidget(self.entry_text)
        h4 = QHBoxLayout()
        b_copy = QPushButton("复制接入说明")
        b_copy.setProperty("kind", "primary")
        b_copy.clicked.connect(self._copy_entry)
        h4.addWidget(b_copy, 2)
        h4.addStretch(1)
        v4.addLayout(h4)
        self.entry_tip = QLabel("也可以直接从接口取：GET /api/ai/entry")
        self.entry_tip.setStyleSheet("color:#6b7280;font-size:11px;")
        v4.addWidget(self.entry_tip)
        lay.addWidget(box4)

        tip = QLabel("桌面版内置了同一个 HTTP 服务，AI 可随时接入；"
                     "版本号冲突会被拒绝，不会互相覆盖。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        lay.addWidget(tip)
        lay.addStretch(1)

    def _toggle_preview(self, on: bool) -> None:
        for k in ("param", "topology", "meta"):
            self.policy_cb(k, "review" if on else ("review" if k == "topology" else "auto"))
        self.refresh()

    def _copy_entry(self) -> None:
        QApplication.clipboard().setText(self.entry_text.toPlainText())
        self.entry_tip.setText("已复制。粘给任意 AI 即可，它会先访问 /api/ai/help。")
        self.entry_tip.setStyleSheet("color:#047857;font-size:11px;")

    def _toggle_http(self) -> None:
        if self.http_cb:
            self.set_http_status(self.http_cb())

    def set_http_status(self, st: dict) -> None:
        """按真实状态更新按钮与提示（由主窗口定时调用）。"""
        state = (st or {}).get("state", "off")
        url = (st or {}).get("url", "http://127.0.0.1:8017")
        lan = (st or {}).get("lan_url")
        err = (st or {}).get("error", "")
        label = {"on": "运行中", "starting": "启动中…", "stopping": "停止中…",
                 "off": "已关闭", "error": "异常"}.get(state, state)
        self.btn_http.setText("关闭 AI 接口" if state in ("on", "starting")
                              else "启动 AI 接口")
        self.btn_http.setProperty("kind", "danger" if state in ("on",) else "ghost")
        self.btn_http.style().unpolish(self.btn_http)
        self.btn_http.style().polish(self.btn_http)
        color = {"on": "#047857", "starting": "#b45309",
                 "error": "#b91c1c"}.get(state, "#6b7280")
        text = f"接口状态：<b>{label}</b> · <span style='font-family:Consolas'>{url}</span>"
        if lan:
            text += f"<br>局域网：<span style='font-family:Consolas'>{lan}</span>"
        if err:
            text += f"<br><span style='color:#b91c1c'>{err}</span>"
        self.http_state.setText(text)
        self.http_state.setStyleSheet(f"font-size:11px;color:{color};")
        target = lan or url
        if target and getattr(self, "_entry_base", "") != target:
            try:
                from app.help import entry as _entry

                self.entry_text.setPlainText(_entry(target)["prompt"])
                self._entry_base = target
            except Exception:  # noqa: BLE001
                pass
        if self.isVisible():
            self.poll_presence()

    def poll_presence(self) -> None:
        """直接读同进程内的在线名单与人类语言进展（不显示命令行/状态码）。"""
        try:
            from app.main import AI_FEED, AI_PRESENCE

            now = __import__("time").time()
            items = sorted(AI_PRESENCE.values(), key=lambda x: x.get("last_seen", 0),
                           reverse=True)
            online = [x for x in items if now - float(x.get("last_seen", 0)) < 300]
            if online:
                self.ai_online.setText("在线 AI：" + "、".join(
                    f"{x['name']}（{int(now - x['last_seen'])} 秒前活动）" for x in online))
            else:
                self.ai_online.setText("在线 AI：暂无（AI 调用 /api/ai/hello 后会显示名字）")
            self.ai_feed.clear()
            for entry in AI_FEED[-25:]:
                self.ai_feed.addItem(f"{entry.get('ts', '')}  {entry.get('name', 'AI')}：{entry.get('text', '')}")
            self.ai_feed.scrollToBottom()
        except Exception:  # noqa: BLE001
            pass

    def _open_selected(self) -> None:
        it = self.rev_list.currentItem()
        if it and self.open_review_cb:
            self.open_review_cb(it.data(Qt.UserRole))

    def refresh(self) -> None:
        pol = self.ws.policy()
        self.cb_preview.blockSignals(True)
        self.cb_preview.setChecked(all(pol.get(k) == "review" for k in ("param", "topology", "meta")))
        self.cb_preview.blockSignals(False)
        for cb, key in ((self.p_param, "param"), (self.p_topo, "topology"), (self.p_meta, "meta")):
            cb.blockSignals(True)
            cb.setChecked(pol.get(key) == "auto")
            cb.blockSignals(False)
        self.rev_list.clear()
        for r in self.ws.reviews():
            it = QListWidgetItem(r["summary"])
            it.setData(Qt.UserRole, r["id"])
            self.rev_list.addItem(it)

    def _review(self, ok: bool) -> None:
        it = self.rev_list.currentItem()
        if not it:
            return
        self.review_cb(it.data(Qt.UserRole), ok)


class NetPanel(QWidget):
    """网络浏览器：列出全部网络；点一条网络，画布只高亮该网络的引脚和导线。"""

    def __init__(self, ws: Workspace, canvas, parent=None) -> None:
        super().__init__(parent)
        self.ws = ws
        self.canvas = canvas
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        tip = QLabel("点击网络名：连接在该网络上的引脚会亮圈，所属导线会整体高亮。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#64748b;font-size:11px;")
        lay.addWidget(tip)
        self.list = QListWidget()
        self.list.setStyleSheet("QListWidget{font-size:12px;}")
        self.list.itemClicked.connect(self._pick)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        clear = QPushButton("清除网络高亮")
        clear.clicked.connect(self.clear)
        row.addWidget(clear)
        lay.addLayout(row)

    def refresh(self) -> None:
        current = self.canvas.highlight_net_id
        self.list.blockSignals(True)
        self.list.clear()
        try:
            nets = sorted(self.ws.view().nets, key=lambda n: (n.name.lower(), n.id))
        except Exception:  # noqa: BLE001
            nets = []
        for n in nets:
            pins = len(n.pins)
            label = f"{n.name}    {pins} pin" + ("s" if pins != 1 else "")
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, n.id)
            item.setToolTip(f"SPICE: {n.spice_name}\n导线: {len(n.wire_ids)}")
            self.list.addItem(item)
            if n.id == current:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if not nets:
            self.list.addItem("（当前没有网络）")

    def _pick(self, item: QListWidgetItem) -> None:
        nid = item.data(Qt.UserRole)
        if nid:
            self.canvas.set_highlight_net(str(nid))

    def clear(self) -> None:
        self.canvas.set_highlight_net(None)
        self.list.clearSelection()


class GlobalAiPanel(QWidget):
    """全局 AI 控制台：不随活动工程切换，管理接口、在线状态和全局信任。"""

    def __init__(self, http_cb, selfcheck_cb, help_cb, review_cb,
                 trust_getter, trust_setter, log_cb=None, parent=None) -> None:
        super().__init__(parent)
        self.http_cb = http_cb
        self.selfcheck_cb = selfcheck_cb
        self.help_cb = help_cb
        self.review_cb = review_cb
        self.trust_getter = trust_getter
        self.trust_setter = trust_setter
        self.log_cb = log_cb
        self._entry_base = "http://127.0.0.1:8017"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(10, 8, 10, 10)
        scroller.setWidget(inner)
        outer.addWidget(scroller)

        box = QGroupBox("AI 接口（全局，不依赖当前工程）")
        v = QVBoxLayout(box)
        self.http_state = QLabel("接口状态：检查中…")
        self.http_state.setWordWrap(True)
        self.http_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.http_state.setStyleSheet(
            "font-size:12px;background:#eef2ff;border:1px solid #c7d2fe;"
            "border-radius:8px;padding:8px 10px;")
        v.addWidget(self.http_state)
        hb = QHBoxLayout()
        self.btn_http = QPushButton("启动 AI 接口")
        self.btn_http.clicked.connect(lambda: self.set_http_status(self.http_cb()))
        b_check = QPushButton("自检")
        b_check.clicked.connect(lambda: self.selfcheck_cb())
        b_help = QPushButton("接口帮助")
        b_help.clicked.connect(lambda: self.help_cb())
        hb.addWidget(self.btn_http, 2)
        hb.addWidget(b_check, 1)
        hb.addWidget(b_help, 1)
        v.addLayout(hb)
        lay.addWidget(box)

        trust = QGroupBox("全局 AI 信任（跨工程、跨重启保存）")
        tv = QVBoxLayout(trust)
        self.cb_trust = QPushButton("完全信任 AI（全局，跳过审阅）")
        self.cb_trust.setCheckable(True)
        self.cb_trust.setStyleSheet("font-weight:600;color:#b91c1c;padding:6px 10px;")
        self.cb_trust.toggled.connect(self._toggle_trust)
        tv.addWidget(self.cb_trust)
        warn = QLabel("开启后 AI 可以删除工程、改拓扑、覆盖设置，不再弹审阅。"
                      "只在你完全信任当前 AI 时打开。")
        warn.setWordWrap(True)
        warn.setStyleSheet("color:#b45309;font-size:11px;")
        tv.addWidget(warn)
        b_review = QPushButton("打开当前工程待审阅修改…")
        b_review.clicked.connect(lambda: self.review_cb())
        tv.addWidget(b_review)
        lay.addWidget(trust)

        online = QGroupBox("在线 AI 与进展")
        ov = QVBoxLayout(online)
        self.ai_online = QLabel("在线 AI：—")
        self.ai_online.setWordWrap(True)
        self.ai_online.setStyleSheet(
            "font-size:12px;background:#ecfdf5;border:1px solid #a7f3d0;"
            "border-radius:8px;padding:6px 8px;color:#065f46;")
        ov.addWidget(self.ai_online)
        self.ai_feed = QListWidget()
        self.ai_feed.setMaximumHeight(180)
        self.ai_feed.setStyleSheet("QListWidget{font-size:11px;}")
        ov.addWidget(self.ai_feed)
        lay.addWidget(online)

        box4 = QGroupBox("把接入说明复制给别的 AI")
        v4 = QVBoxLayout(box4)
        self.entry_text = QPlainTextEdit()
        self.entry_text.setReadOnly(True)
        self.entry_text.setFont(MONO)
        self.entry_text.setMaximumHeight(110)
        try:
            from app.help import entry as _entry

            self.entry_text.setPlainText(_entry()["prompt"])
        except Exception as e:  # noqa: BLE001
            self.entry_text.setPlainText(f"（生成失败：{e}）")
        v4.addWidget(self.entry_text)
        row = QHBoxLayout()
        b_copy = QPushButton("复制接入说明")
        b_copy.setProperty("kind", "primary")
        b_copy.clicked.connect(self._copy_entry)
        row.addWidget(b_copy)
        row.addStretch(1)
        v4.addLayout(row)
        lay.addWidget(box4)
        lay.addStretch(1)
        self.refresh_trust()

    def refresh_trust(self) -> None:
        try:
            on = bool(self.trust_getter())
        except Exception:  # noqa: BLE001
            on = False
        self.cb_trust.blockSignals(True)
        self.cb_trust.setChecked(on)
        self.cb_trust.setText("完全信任 AI：已开启（跳过审阅）" if on
                              else "完全信任 AI（全局，跳过审阅）")
        self.cb_trust.setStyleSheet(
            "font-weight:600;padding:6px 10px;"
            + ("background:#fee2e2;color:#991b1b;" if on else "color:#b91c1c;"))
        self.cb_trust.blockSignals(False)

    def _toggle_trust(self, on: bool) -> None:
        self.trust_setter(bool(on))
        self.refresh_trust()

    def _copy_entry(self) -> None:
        QApplication.clipboard().setText(self.entry_text.toPlainText())

    def set_http_status(self, st: dict) -> None:
        state = (st or {}).get("state", "off")
        url = (st or {}).get("url", "http://127.0.0.1:8017")
        lan = (st or {}).get("lan_url")
        err = (st or {}).get("error", "")
        label = {"on": "运行中", "starting": "启动中…", "stopping": "停止中…",
                 "off": "已关闭", "error": "异常"}.get(state, state)
        self.btn_http.setText("关闭 AI 接口" if state in ("on", "starting")
                              else "启动 AI 接口")
        self.btn_http.setProperty("kind", "danger" if state == "on" else "ghost")
        self.btn_http.style().unpolish(self.btn_http)
        self.btn_http.style().polish(self.btn_http)
        color = {"on": "#047857", "starting": "#b45309",
                 "error": "#b91c1c"}.get(state, "#6b7280")
        text = f"状态：<b>{label}</b> · <span style='font-family:Consolas'>{url}</span>"
        if lan:
            text += f"<br>局域网：<span style='font-family:Consolas'>{lan}</span>"
        if err:
            text += f"<br><span style='color:#b91c1c'>{err}</span>"
        self.http_state.setText(text)
        self.http_state.setStyleSheet(f"font-size:11px;color:{color};")
        target = lan or url
        if target and self._entry_base != target:
            try:
                from app.help import entry as _entry

                self.entry_text.setPlainText(_entry(target)["prompt"])
                self._entry_base = target
            except Exception:  # noqa: BLE001
                pass
        if self.isVisible():
            self.poll_presence()

    def poll_presence(self) -> None:
        try:
            from app.main import AI_FEED, AI_PRESENCE

            now = __import__("time").time()
            items = sorted(AI_PRESENCE.values(), key=lambda x: x.get("last_seen", 0),
                           reverse=True)
            online = [x for x in items if now - float(x.get("last_seen", 0)) < 300]
            if online:
                self.ai_online.setText("在线 AI：" + "、".join(
                    f"{x['name']}（{int(now - x['last_seen'])} 秒前活动）" for x in online))
            else:
                self.ai_online.setText("在线 AI：暂无（AI 调用 /api/ai/hello 后会显示名字）")
            self.ai_feed.clear()
            for entry in AI_FEED[-25:]:
                self.ai_feed.addItem(
                    f"{entry.get('ts', '')}  {entry.get('name', 'AI')}：{entry.get('text', '')}")
            self.ai_feed.scrollToBottom()
        except Exception:  # noqa: BLE001
            pass
