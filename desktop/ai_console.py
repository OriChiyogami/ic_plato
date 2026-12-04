"""Global AI connection, activity and permissions dock; independent of the inspector."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QGroupBox, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit,
    QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)


class GlobalAiPanel(QWidget):
    """全局 AI 控制台：不随活动工程切换，管理接口、在线状态和全局信任。"""

    def __init__(self, http_cb, selfcheck_cb, help_cb, review_cb,
                 trust_getter, trust_setter, parent=None) -> None:
        super().__init__(parent)
        self.http_cb = http_cb
        self.selfcheck_cb = selfcheck_cb
        self.help_cb = help_cb
        self.review_cb = review_cb
        self.trust_getter = trust_getter
        self.trust_setter = trust_setter
        self._feed_rows = []
        self._entry_base = "http://127.0.0.1:8017"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        tabs = QTabWidget()
        outer.addWidget(tabs)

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

        online = QWidget()
        ov = QVBoxLayout(online)
        self.ai_online = QLabel("等待 AI 连接")
        self.ai_online.setWordWrap(True)
        self.ai_online.setStyleSheet(
            "font-size:12px;background:#ecfdf5;border:1px solid #a7f3d0;"
            "border-radius:8px;padding:6px 8px;color:#065f46;")
        ov.addWidget(self.ai_online)
        self.ai_feed = QListWidget()
        self.ai_feed.setMaximumHeight(180)
        self.ai_feed.setStyleSheet("QListWidget{font-size:11px;}")
        ov.addWidget(self.ai_feed)
        self.ai_feed.hide()
        self.empty_feed = QLabel("暂无协作记录")
        self.empty_feed.setWordWrap(True)
        self.empty_feed.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.empty_feed.setStyleSheet("color:#526477; padding:5px 8px;")
        ov.addWidget(self.empty_feed, 1)

        box4 = QGroupBox("把接入说明复制给别的 AI")
        v4 = QVBoxLayout(box4)
        self.entry_text = QPlainTextEdit()
        self.entry_text.setReadOnly(True)
        self.entry_text.setFont(QFont("Consolas", 9))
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
        tabs.addTab(online, "协作动态")
        settings = QWidget()
        settings_layout = QHBoxLayout(settings)
        settings_layout.addWidget(box, 1)
        settings_layout.addWidget(trust, 1)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setWidget(settings)
        tabs.addTab(scroller, "接口与权限")
        tabs.addTab(box4, "接入说明")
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
        kind = "danger" if state == "on" else "ghost"
        if self.btn_http.property("kind") != kind:
            self.btn_http.setProperty("kind", kind)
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
                self.ai_online.setText("等待 AI 连接")
            rows = [f"{e.get('ts', '')}  {e.get('name', 'AI')}：{e.get('text', '')}" for e in AI_FEED[-25:]]
            if rows != self._feed_rows:
                self._feed_rows = rows
                self.ai_feed.clear()
                self.ai_feed.addItems(rows)
                self.ai_feed.scrollToBottom()
                self.ai_feed.setVisible(bool(rows))
                self.empty_feed.setVisible(not rows)
        except Exception:  # noqa: BLE001
            pass
