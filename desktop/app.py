"""ic_plato 桌面版主窗口。

单进程：Qt 界面 + 内嵌 HTTP 服务（供 AI 调用），共享同一个 Store。

主要职责（建议重构时拆 controller）：
- 菜单/工具栏/工程切换；
- canvas 与 ops 的连接（apply_ops）；
- 仿真轮询、结果窗口；
- API -> Qt 主线程 UI 队列；
- 全局 AI 控制台、工程树/Worktree 对话框。
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QSizePolicy, QStatusBar, QTabWidget, QToolBar, QToolButton, QVBoxLayout,
    QWidget,
)

from .canvas import SchematicCanvas
from .style import QSS
from .core import Workspace, nature_label
from .panels import GlobalAiPanel, HistoryPanel, NetPanel, PropertiesPanel, SimPanel
from .ai_server import AiServer
from .analysis_ui import AnalysisDialog
from .module_ui import PackageDialog, SymbolEditor
from .project_manager import ProjectManagerDialog
from .project_mindmap_ui import ProjectMindMap
from .worktree_ui import WorktreeDialog
from .review import ReviewDialog
from .waveform import WaveformPanel

APP_TITLE = "ic_plato — 晶体管级原理图与仿真"


def asset_path(name: str):
    """源码运行与打包运行都能找到 assets/。"""
    from pathlib import Path as _P
    if getattr(sys, "frozen", False):
        base = _P(getattr(sys, "_MEIPASS", _P(sys.executable).parent))
        p = base / "assets" / name
        if p.exists():
            return p
        return _P(sys.executable).parent / "assets" / name
    return _P(__file__).resolve().parents[1] / "assets" / name


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.ws = Workspace()
        self.data_root = self.ws.data_root
        self.run_id: str | None = None
        self.result: dict[str, Any] | None = None
        self.wave_sel: set[str] = set()
        self.job: Any = None                 # 当前后台仿真任务
        self.jobs: list[Any] = []            # 之前仍在后台跑的任务
        self.batch: Any = None               # 并发批量任务
        self._auto_http = True               # 接口随软件自动启停
        self._http_retries = 0
        self.ai_server = AiServer()
        from PySide6.QtCore import QSettings
        self.settings = QSettings("ic_plato", "desktop")
        try:
            self._recent_ids = json.loads(self.settings.value("recent_projects", "[]") or "[]")
        except Exception:  # noqa: BLE001
            self._recent_ids = []

        self.setWindowTitle(APP_TITLE)
        self.resize(1520, 940)

        self.canvas = SchematicCanvas(self.ws)
        # API -> Qt 主线程的结果显示队列。HTTP 线程只投递 Future，绝不在后台线程碰 QWidget。
        self._ui_queue: queue.Queue = queue.Queue()
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(60)
        self._ui_timer.timeout.connect(self._poll_api_ui)
        self._ui_timer.start()
        try:
            import app.main as _api_main
            _api_main.set_ui_handler(self._api_ui_request)
        except Exception:  # noqa: BLE001
            pass
        self.canvas.label_threshold = float(self.settings.value("label_threshold", 0.62))
        self.setCentralWidget(self.canvas)

        self.ws.probe_ngspice()
        self._build_menu()
        self._build_toolbar()
        self._build_left()
        self._build_right()
        self._build_ai_dock()
        self._build_wave_dock()
        self.setStatusBar(QStatusBar())
        self._wire()

        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._poll)

        self._seen_reviews: set[str] = {x["id"] for x in self.ws.reviews()}
        self.watch = QTimer(self)
        self.watch.setInterval(1200)
        self.watch.timeout.connect(self._watch_reviews)
        self.watch.start()

        self.canvas.requestApply.connect(self.apply_ops)
        self.canvas.editBlock.connect(self._edit_block)
        self.canvas.bundleRequested.connect(self._create_bundle)
        self.canvas.modeRequested.connect(self._set_tool_kind)
        self.canvas.arrayDetachRequested.connect(self._detach_array_by_id)
        self.canvas.propertiesRequested.connect(lambda: self.tabs.setCurrentWidget(self.props))
        self.canvas.relinkRequested.connect(self._relink_block)
        self.canvas.tapRequested.connect(self._place_tap)
        import os as _os
        want = _os.environ.get("ICPLATO_OPEN")
        if not want and getattr(sys, "frozen", False):
            want = "02_cmos_inverter"
        if want:
            for pr in self.ws.projects():
                if str(pr["name"]).startswith(want):
                    try:
                        self.ws.open_project(pr["id"])
                    except Exception:  # noqa: BLE001
                        pass
                    break
        self.reload_all(initial=True)
        QTimer.singleShot(120, self.canvas.auto_fit)
        # AI 接口默认开启（只监听本机），保证外部 AI 随时能连上。
        # 不想开就设 ICPLATO_NO_HTTP=1。
        if os.environ.get("ICPLATO_NO_HTTP") != "1":
            self.start_http()
        self.http_timer = QTimer(self)
        self.http_timer.setInterval(1200)
        self.http_timer.timeout.connect(self._refresh_http_status)
        self.http_timer.start()
        self.presence_timer = QTimer(self)
        self.presence_timer.setInterval(2000)
        self.presence_timer.timeout.connect(self.ai_global.poll_presence)
        self.presence_timer.start()

    # ---------------- 构建 ----------------
    def _build_menu(self) -> None:
        mb = self.menuBar()
        m_file = mb.addMenu("文件(&F)")
        m_file.addAction("新建工程…", self._new_project)
        m_file.addAction("工程管理器…", self._open_project_manager)
        m_file.addAction("Worktree 管理器…", self._open_worktree_manager)
        m_file.addAction("封装工程思维导图…", self._open_project_tree)
        m_file.addAction("删除当前工程…", self._delete_project)
        m_file.addAction("保存草稿", self._save).setShortcut("Ctrl+S")
        m_file.addAction("检查并保存（Check and Save）", self._check_save).setShortcut("Ctrl+Shift+S")
        m_file.addSeparator()
        m_file.addAction("退出", self.close).setShortcut("Ctrl+Q")

        m_edit = mb.addMenu("编辑(&E)")
        a = m_edit.addAction("撤销", self._undo); a.setShortcut("Ctrl+Z")
        a = m_edit.addAction("重做", self._redo); a.setShortcut("Ctrl+Shift+Z")
        m_edit.addSeparator()
        a = m_edit.addAction("删除选中", self._delete_selection); a.setShortcut("Del")
        a = m_edit.addAction("旋转 90°", self._rotate_selection); a.setShortcut("Ctrl+R")
        a = m_edit.addAction("适应窗口", self.canvas.fit); a.setShortcut("F")
        m_edit.addAction("设置标签显示阈值…", self._set_label_threshold)
        m_edit.addSeparator()
        m_edit.addAction("选择工具 (S)", lambda: self._set_tool_kind("select"))
        m_edit.addAction("走线工具 (R)", lambda: self._set_tool_kind("wire"))
        m_edit.addAction("网名工具 (N)", lambda: self._set_tool_kind("label"))
        m_edit.addAction("线束工具 (B)", lambda: self._set_tool_kind("bundle"))
        m_edit.addAction("探针工具 (P)", lambda: self._set_tool_kind("probe"))
        m_edit.addSeparator()
        m_edit.addAction("封装为模块…", self._package_module)
        a = m_edit.addAction("修改当前器件符号…", self._edit_symbol_current)
        a.setShortcut("Shift+E")
        m_edit.addAction("以选中器件批量生成阵列…", self._create_array)

        m_view = mb.addMenu("显示(&V)")
        self.m_view = m_view
        a = m_view.addAction("显示引脚网络名")
        a.setCheckable(True)
        a.setChecked(True)
        a.toggled.connect(lambda on: (setattr(self.canvas, "show_pin_nets", bool(on)),
                                      self.canvas.update()))
        m_view.addAction("清除网络高亮", lambda: self.canvas.set_highlight_net(None))
        m_view.addAction("清理未连接线束…", self._cleanup_bundles)

        m_sim = mb.addMenu("仿真(&S)")
        m_sim.addAction("运行 OP", lambda: self._run("op", {}))
        m_sim.addAction("运行瞬态", lambda: self._run("tran", {}))
        m_sim.addAction("运行 AC", lambda: self._run("ac", {}))
        m_sim.addAction("运行 DC 扫描", lambda: self._run("dc", {}))
        m_sim.addAction("运行噪声", lambda: self._run("noise", {}))
        m_sim.addAction("运行传输函数", lambda: self._run("xf", {}))
        m_sim.addAction("终止", self._cancel)
        m_sim.addSeparator()
        m_sim.addAction("打开仿真结果…", self._choose_run)
        m_sim.addAction("从 CSV 加载结果…", self._load_csv_result)
        m_sim.addAction("运行自定义仿真脚本…", self._open_script_dialog)
        m_sim.addAction("导入 .subckt…", self._import_subckt)

        m_help = mb.addMenu("帮助(&H)")
        m_help.addAction("关于", self._about)

    def _build_toolbar(self) -> None:
        tb = QToolBar("主工具栏")
        tb.setMovable(False)
        tb.setIconSize(tb.iconSize())
        self.addToolBar(tb)

        self.proj_combo = QComboBox()
        self.proj_combo.setMinimumWidth(200)
        self.proj_combo.currentIndexChanged.connect(self._switch_project)
        logo = QPixmap(str(asset_path("ic_plato_64.png")))
        if not logo.isNull():
            lb = QLabel()
            lb.setPixmap(logo.scaled(20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            lb.setToolTip("ic_plato")
            lb.setStyleSheet("padding: 0 2px;")
            tb.addWidget(lb)
        brand = QLabel("ic_plato")
        brand.setStyleSheet("font-size:13px;font-weight:700;letter-spacing:.3px;padding:0 8px 0 2px;")
        tb.addWidget(brand)
        tb.addWidget(QLabel(" 工程 "))
        tb.addWidget(self.proj_combo)
        self.btn_projects = QToolButton()
        self.btn_projects.setText("工程…")
        self.btn_projects.setToolTip("打开工程文件管理器（搜索、分组、删除）")
        self.btn_projects.clicked.connect(self._open_project_manager)
        tb.addWidget(self.btn_projects)
        self.btn_recent = QToolButton()
        self.btn_recent.setText("近期 ▾")
        self.btn_recent.setToolTip("只显示最近打开的几个工程")
        self.btn_recent.setPopupMode(QToolButton.InstantPopup)
        self.btn_recent.setMenu(QMenu(self.btn_recent))
        self.btn_recent.menu().aboutToShow.connect(self._fill_recent_menu)
        tb.addWidget(self.btn_recent)

        self.ver_label = QLabel(" v0 ")
        self.ver_label.setStyleSheet(
            "color:#3730a3;background:#eef2ff;border-radius:9px;padding:2px 8px;"
            "font-family:Consolas;font-size:11px;")
        tb.addWidget(self.ver_label)
        self.check_label = QLabel("")
        self.check_label.setToolTip("绿色=已 check and save；红色=草稿未检查")
        self.check_label.setStyleSheet("font-size:12px;padding:0 4px;")
        tb.addWidget(self.check_label)

        tb.addSeparator()
        self.act_undo = QAction("↶ 撤销", self)
        self.act_redo = QAction("↷ 重做", self)
        self.act_save = QAction("保存草稿", self)
        self.act_check = QAction("检查并保存", self)
        self.act_check.setToolTip("ERC/网表零错误后标记 checked；草稿自动保存不变")
        self.act_check.triggered.connect(self._check_save)
        tb.addAction(self.act_undo)
        tb.addAction(self.act_redo)
        tb.addAction(self.act_save)
        tb.addAction(self.act_check)

        tb.addSeparator()
        self.act_op = QAction("OP 标注", self)
        self.act_op.setCheckable(True)
        self.act_op.setChecked(True)
        self.act_op.setEnabled(False)
        tb.addAction(self.act_op)

        self.act_fit = QAction("适应窗口", self)
        tb.addAction(self.act_fit)
        self.act_ana = QAction("分析 / 眼图", self)
        self.act_ana.setToolTip("没有仿真结果时会提示先运行瞬态/AC；有结果时打开眼图/频谱/统计")
        self.act_ana.triggered.connect(self._open_analysis)
        tb.addAction(self.act_ana)

        self.act_review = QAction("AI 审阅", self)
        self.act_review.setVisible(False)
        self.act_review.triggered.connect(lambda: self.open_review())
        tb.addAction(self.act_review)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        self.run_btn = QPushButton("运行仿真")
        self.run_btn.setProperty("kind", "primary")
        self.run_btn.setMinimumWidth(96)
        tb.addWidget(self.run_btn)

    def _build_left(self) -> None:
        dock = QDockWidget("器件与工艺库", self)
        dock.setFeatures(QDockWidget.DockWidgetMovable)
        dock.setMinimumWidth(170)
        dock.setMaximumWidth(520)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        lay.addWidget(self._section("器件"))
        grid = QGridLayout()
        grid.setSpacing(4)
        items = [
            ("R", "电阻"), ("C", "电容"), ("L", "电感"), ("V", "电压源"),
            ("I", "电流源"), ("NMOS", "NMOS"), ("PMOS", "PMOS"), ("GND", "地"),
            ("BUSTAP", "线束分线器"),
        ]
        self.palette_btns: list[QToolButton] = []
        for i, (t, label) in enumerate(items):
            b = QToolButton()
            b.setText(label)
            b.setCheckable(True)
            b.setToolButtonStyle(Qt.ToolButtonTextOnly)
            b.setProperty("kind", "card")
            b.setMinimumHeight(30)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, tt=t: self._pick_tool(tt))
            grid.addWidget(b, i // 2, i % 2)
            self.palette_btns.append(b)
        lay.addLayout(grid)

        lay.addWidget(self._section("工具"))
        h = QHBoxLayout()
        self.btn_select = QPushButton("选择")
        self.btn_wire = QPushButton("走线 R")
        self.btn_label = QPushButton("网名 N")
        self.btn_bundle = QPushButton("线束 B")
        self.btn_probe = QPushButton("探针 P")
        for b, kind in ((self.btn_select, "select"), (self.btn_wire, "wire"),
                        (self.btn_label, "label"), (self.btn_bundle, "bundle"),
                        (self.btn_probe, "probe")):
            b.setCheckable(True)
            b.setStyleSheet("font-size:11px;padding:4px 2px;")
            b.clicked.connect(lambda _=False, k=kind: self._set_tool_kind(k))
            h.addWidget(b)
        lay.addLayout(h)
        hint = QLabel("S 选择 · R 走线 · N 网名 · B 线束 · P 探针")
        hint.setStyleSheet("color:#94a3b8;font-size:10px;")
        lay.addWidget(hint)

        lay.addWidget(self._section("工艺库"))
        self.lib_list = QListWidget()
        self.lib_list.setStyleSheet("QListWidget{font-size:11px;}")
        self.lib_list.itemClicked.connect(self._pick_library_entry)
        lay.addWidget(self.lib_list, 1)

        lay.addWidget(self._section("模块（封装后可直接放置）"))
        self.module_list = QListWidget()
        self.module_list.setStyleSheet("QListWidget{font-size:11px;}")
        self.module_list.setMaximumHeight(150)
        self.module_list.itemClicked.connect(self._pick_module)
        self.module_list.itemDoubleClicked.connect(self._place_module)
        lay.addWidget(self.module_list)
        h2 = QHBoxLayout()
        b_pack = QPushButton("封装当前电路")
        b_pack.clicked.connect(self._package_module)
        b_ref = QPushButton("刷新")
        b_ref.setProperty("kind", "ghost")
        b_ref.clicked.connect(self._reload_modules)
        b_del = QPushButton("删除模块")
        b_del.setProperty("kind", "danger")
        b_del.clicked.connect(self._delete_module)
        h2.addWidget(b_pack, 2)
        h2.addWidget(b_ref, 1)
        h2.addWidget(b_del, 1)
        lay.addLayout(h2)

        lay.addWidget(self._section("工程"))
        self.btn_new = QPushButton("＋ 新建工程")
        self.btn_new.clicked.connect(self._new_project)
        lay.addWidget(self.btn_new)

        dock.setWidget(body)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.left_dock = dock

    def _build_right(self) -> None:
        dock = QDockWidget("检查器", self)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        dock.setMinimumWidth(300)
        self.tabs = QTabWidget()
        self.props = PropertiesPanel(
            self.ws, self.apply_ops, self._add_wave, self.canvas.set_selection,
            self.canvas.focus_diagnostic)
        self.sim = SimPanel(self.ws, self._run, self._cancel, self._netlist,
                            self._open_batch, self.apply_ops, self._open_script_dialog)
        self.history = HistoryPanel(self.ws, self._undo, self._redo, self._restore)
        self.nets = NetPanel(self.ws, self.canvas)
        self.tabs.addTab(self.props, "属性")
        self.tabs.addTab(self.nets, "网络")
        self.tabs.addTab(self.sim, "仿真")
        self.tabs.addTab(self.history, "历史")
        dock.setWidget(self.tabs)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self.right_dock = dock

    def _build_ai_dock(self) -> None:
        """AI 控制台独立于检查器和工程，固定在底部 dock，可浮动/关闭。"""
        from app.main import get_ai_trust, set_ai_trust
        dock = QDockWidget("AI 控制台（全局）", self)
        dock.setObjectName("ai_global_console")
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
                         | QDockWidget.DockWidgetClosable)
        panel = GlobalAiPanel(
            self._toggle_http, self._selfcheck_http, self._show_help,
            lambda: self.open_review(), get_ai_trust, set_ai_trust,
            self._ai_log_tail, self)
        dock.setWidget(panel)
        dock.setMinimumHeight(230)
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        self.ai_global = panel
        self.ai_global_dock = dock
        act = dock.toggleViewAction()
        act.setText("AI 控制台（全局）")
        act.setShortcut("Ctrl+Alt+A")
        self.m_view.addAction(act)

    def _build_wave_dock(self) -> None:
        self.setCorner(Qt.BottomLeftCorner, Qt.LeftDockWidgetArea)
        self.setCorner(Qt.BottomRightCorner, Qt.RightDockWidgetArea)
        dock = QDockWidget("波形", self)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetClosable)
        self.wave = WaveformPanel()
        self.wave.on_analyze = self._open_analysis
        dock.setWidget(self.wave)
        dock.setMinimumHeight(210)
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        self.wave_dock = dock
        dock.hide()

    def _section(self, text: str) -> QLabel:
        lb = QLabel(text.upper())
        lb.setStyleSheet("color:#6b7280;font-size:10px;font-weight:600;letter-spacing:1px;")
        return lb

    def _wire(self) -> None:
        self.act_undo.triggered.connect(self._undo)
        self.act_redo.triggered.connect(self._redo)
        self.act_save.triggered.connect(self._save)
        self.act_fit.triggered.connect(self.canvas.fit)
        self.act_op.toggled.connect(self._toggle_op)
        self.run_btn.clicked.connect(self._run_current)
        self.canvas.selectionChanged.connect(self._on_select)
        self.canvas.message.connect(lambda m: self.statusBar().showMessage(m, 6000))

    # ---------------- 刷新 ----------------
    def reload_all(self, initial: bool = False) -> None:
        proj = self.ws.project
        if self.result is not None:
            try:
                self.result["is_current"] = (
                    self.result.get("electrical_hash") == self.ws.doc.electrical_hash())
            except Exception:  # noqa: BLE001
                pass
        self.ver_label.setText(f" v{proj.version} ")
        if proj.checked_version == proj.version:
            self.check_label.setText("✓")
            self.check_label.setStyleSheet("color:#047857;font-size:12px;padding:0 4px;")
        else:
            self.check_label.setText("!")
            self.check_label.setStyleSheet("color:#b91c1c;font-size:12px;padding:0 4px;")
        self._fill_projects()
        if initial:
            self._fill_libraries()
            self._reload_modules()
            self.sim.sync_from_doc()
        self.canvas.refresh()
        self.props.rebuild(self.canvas.selection, self.result, self.wave_sel)
        self.history.refresh()
        self.ai_global.refresh_trust()
        self.sim.refresh_netlist()
        self.nets.refresh()
        self._update_title()
        self._displayed_project = (proj.id, proj.version)

    def _fill_projects(self) -> None:
        cur = self.ws.project.id
        self.proj_combo.blockSignals(True)
        self.proj_combo.clear()
        for p in self.ws.projects():
            self.proj_combo.addItem(p["name"], p["id"])
        for i in range(self.proj_combo.count()):
            if self.proj_combo.itemData(i) == cur:
                self.proj_combo.setCurrentIndex(i)
        self.proj_combo.blockSignals(False)

    def _fill_libraries(self) -> None:
        self.lib_list.clear()
        for lib in self.ws.libraries():
            self.lib_list.addItem(self._lib_header(lib))
            item = self.lib_list.item(self.lib_list.count() - 1)
            item.setFlags(Qt.NoItemFlags)
            item.setForeground(QColor("#6b7280"))
            if lib.kind != "model":
                it = QListWidgetItem(f"   .subckt 单元 {len(lib.subckts)} 个（导入时展开）")
                it.setFlags(Qt.NoItemFlags)
                it.setForeground(QColor("#9ca3af"))
                self.lib_list.addItem(it)
                continue
            for e in self.ws.descriptor(lib.id).get("devices", []):
                if e.get("model_kind") not in ("nmos", "pmos"):
                    continue
                it = QListWidgetItem(f"   {e.get('display', e['model'])}")
                it.setData(Qt.UserRole, {"lib": lib.id, "model": e["model"],
                                         "entry": e.get("entry_id"),
                                         "kind": e["model_kind"]})
                self.lib_list.addItem(it)

    def _lib_header(self, lib) -> str:
        return f"{lib.name}  ·  {nature_label(lib)}"

    def _update_title(self) -> None:
        proj = self.ws.project
        dirty = "*" if self.canvas.selection else ""
        self.setWindowTitle(f"{APP_TITLE} — {proj.name}{dirty}")

    def _on_select(self, sel: dict | None) -> None:
        self.props.rebuild(sel, self.result, self.wave_sel)
        self.tabs.setCurrentWidget(self.props)

    # ---------------- 操作 ----------------
    def apply_ops(self, ops: list, note: str = "") -> None:
        try:
            r = self.ws.apply(ops, note)
        except ValueError as e:
            QMessageBox.warning(self, "操作被拒绝", str(e))
            return
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "内部错误", f"{type(e).__name__}: {e}")
            return
        self.canvas.refresh()
        self.ver_label.setText(f" v{self.ws.version} ")
        created = r.get("created") or {}
        if note.startswith("粘贴") and created:
            self.canvas.select_many(set(created))
        elif len(created) == 1:
            cid = next(iter(created))
            if cid.startswith("dev_"):
                self.canvas.set_selection({"kind": "device", "id": cid})
        QTimer.singleShot(0, lambda: self.props.rebuild(
            self.canvas.selection, self.result, self.wave_sel))
        self.history.refresh()
        self.sim.refresh_netlist()
        self.nets.refresh()
        self._update_title()
        if r["diff"].get("summary"):
            self.statusBar().showMessage(r["diff"]["summary"], 4000)

    def _delete_selection(self) -> None:
        if not self.canvas.selection and not self.canvas.multi_selection:
            return
        devices = self.canvas.selected_by_kind("device")
        wires = self.canvas.selected_by_kind("wire")
        labels = self.canvas.selected_by_kind("label")
        bundles = self.canvas.selected_by_kind("bundle")
        probes = self.canvas.selected_by_kind("probe")
        arrays = self.canvas.selected_by_kind("array")
        if not any((devices, wires, labels, bundles, probes, arrays)):
            return
        op = {
            "op": "delete_selection",
            "device_ids": sorted(devices), "wire_ids": sorted(wires),
            "label_ids": sorted(labels), "bundle_ids": sorted(bundles),
            "probe_ids": sorted(probes), "array_ids": sorted(arrays),
        }
        self.canvas.set_selection(None)
        self.apply_ops([op], "删除选中对象")

    def _set_label_threshold(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        value, ok = QInputDialog.getDouble(
            self, "标签显示阈值", "缩放比例低于此值时隐藏器件标签：",
            self.canvas.label_threshold, 0.15, 2.0, 2)
        if ok:
            self.canvas.label_threshold = value
            self.settings.setValue("label_threshold", value)
            self.canvas.update()

    def _create_array(self) -> None:
        from .array_ui import ArrayDialog

        sel = self.canvas.selection
        dev = None
        if sel and sel.get("kind") == "device":
            dev = self.ws.doc.device(sel["id"])
        if dev is None:
            ids = self.canvas.selected_by_kind("device")
            dev = self.ws.doc.device(next(iter(ids))) if ids else None
        if dev is None:
            QMessageBox.information(
                self, "创建阵列",
                "请先用选择工具单击一个器件作为基准（可再按 Ctrl 加选，但阵列以基准器件为准）。")
            return
        if self.ws.doc.array_of(dev.id):
            QMessageBox.information(self, "创建阵列", f"{dev.name} 已在阵列中，请在属性面板编辑阵列规则。")
            return
        dlg = ArrayDialog(dev, self)
        if not dlg.exec():
            return
        payload = dlg.payload()
        op = {"op": "create_array", "device_id": dev.id, **payload}
        self.apply_ops([op], f"批量生成阵列 {payload['name']}")

    def _detach_array_by_id(self, device_id: str) -> None:
        dev = self.ws.doc.device(device_id)
        array = self.ws.doc.array_of(device_id) if dev else None
        if not dev or not array:
            return
        self.canvas.set_selection({"kind": "device", "id": device_id})
        self.tabs.setCurrentWidget(self.props)
        self.props.detach_array_dialog(dev, array)

    def _place_tap(self, x: float, y: float) -> None:
        from .array_ui import TapDialog
        dlg = TapDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        params = dlg.payload()
        self.apply_ops([{
            "op": "add_device", "type": "BUSTAP", "name": params.get("bundle", "B") + "_TAP",
            "params": params,
            "layout": {"x": x, "y": y, "rot": 0, "mirror": False},
        }], "放置束线器")

    def _create_bundle(self, points: list) -> None:
        from .array_ui import BundleDialog

        default = getattr(self.canvas, "bundle_default", None) or {}
        if default.get("members"):
            # 从已有线束/数组端口/数组标签起画：直接继承名称和成员，不再弹窗。
            self.apply_ops([{"op": "add_bundle",
                             "name": default.get("name") or "Q",
                             "members": list(default["members"]),
                             "points": points}], "绘制线束")
            self.canvas.bundle_default = None
            return
        dlg = BundleDialog(points, self, default=default)
        if not dlg.exec():
            self.canvas.bundle_default = None
            return
        self.apply_ops([dlg.payload()], "绘制线束")
        self.canvas.bundle_default = None

    def _rotate_selection(self) -> None:
        ids = self.canvas.selected_by_kind("device")
        if not ids and self.canvas.selection and self.canvas.selection.get("kind") == "device":
            ids = {self.canvas.selection["id"]}
        ops = []
        for did in ids:
            dev = self.ws.doc.device(did)
            if dev and not dev.locked:
                ops.append({"op": "move_device", "device_id": did,
                            "rot": (dev.layout.rot + 90) % 360})
        if ops:
            self.apply_ops(ops, f"旋转 {len(ops)} 个器件")

    def _about(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            self, "关于 ic_plato",
            "ic_plato — 晶体管级原理图与仿真\n\n"
            "• 原理图编辑 / 参数编辑 / 工作点标注\n"
            "• 真实 ngspice 仿真（OP / 瞬态 / AC / DC / 噪声 / 传输函数）\n"
            "• 界面与 AI 共用同一份电路与同一套操作\n"
            f"• ngspice：{self.ws.ngspice_info().get('version') or '未找到'}\n"
            "• AI 接口：http://127.0.0.1:8017")

    def _undo(self) -> None:
        try:
            self.ws.undo()
        except ValueError as e:
            self.statusBar().showMessage(str(e), 4000)
            return
        self.reload_all()

    def _redo(self) -> None:
        try:
            self.ws.redo()
        except ValueError as e:
            self.statusBar().showMessage(str(e), 4000)
            return
        self.reload_all()

    def _restore(self, v: int) -> None:
        try:
            self.ws.restore(v)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "恢复失败", str(e))
            return
        self.reload_all()

    def _save(self) -> None:
        self.ws.save()
        self.statusBar().showMessage("已保存草稿到工程目录", 3000)

    def _check_save(self) -> None:
        from app.main import _run_check
        out = _run_check(self.ws.project, True)
        if out["ok"]:
            self.statusBar().showMessage(
                f"Check and Save 通过：v{out['version']} 已标记 checked", 5000)
        else:
            self.statusBar().showMessage(
                f"Check 未通过：{len(out['errors'])} 个错误，仍是草稿", 6000)
        self.reload_all()

    def _import_subckt(self) -> None:
        from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QVBoxLayout, QLabel
        from app.main import registry
        from app.spice_import import ImportError_, build_ops, flatten

        options = []
        for lib in self.ws.libraries():
            if lib.kind != "subckt":
                continue
            for sc in lib.subckts:
                options.append((f"{lib.name} / {sc['name']}   ({len(sc['ports'])} 端口)", lib, sc["name"]))
        if not options:
            QMessageBox.information(self, "导入 .subckt", "没有已注册的 .subckt 单元库")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("导入 .subckt（展开为晶体管级）")
        dlg.resize(460, 190)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("选择要展开的单元（端口 vss/gnd 自动接到节点 0）："))
        combo = QComboBox()
        for o in options:
            combo.addItem(o[0])
        v.addWidget(combo)
        tip = QLabel("导入后会生成普通器件 + 导线 + 网名标签，可继续手工调整。\n"
                     "遇到不支持的 SPICE 语法会直接报错，不会静默丢弃。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        v.addWidget(tip)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        v.addWidget(btns)
        if dlg.exec() != QDialog.Accepted:
            return

        _label, lib, name = options[combo.currentIndex()]
        port_map = {"vss": "0", "gnd": "0"}
        try:
            flat = flatten(registry, lib, name, port_map=port_map)
            ops, warns = build_ops(flat, registry, lib, port_map)
        except ImportError_ as e:
            QMessageBox.warning(self, "不支持的语法", str(e))
            return
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "导入失败", f"{type(e).__name__}: {e}")
            return
        self.apply_ops(ops, f"导入 {lib.name}/{name}（{len(flat.devices)} 器件）")
        self.canvas.fit()
        QMessageBox.information(
            self, "导入完成",
            f"已展开 {name}：{len(flat.devices)} 个器件、{len(flat.nets)} 个网络。\n"
            + ("\n".join(warns[:5]) if warns else ""))

    def open_review(self, rid: str | None = None) -> None:
        reviews = self.ws.reviews()
        if not reviews:
            return
        r = next((x for x in reviews if x["id"] == rid), reviews[0])
        dlg = ReviewDialog(self.ws, r, self)
        dlg.exec()
        self.reload_all()
        self._seen_reviews = {x["id"] for x in self.ws.reviews()}

    def _watch_reviews(self) -> None:
        proj = self.ws.project
        displayed = self._displayed_project
        if (proj.id, proj.version) != displayed:
            self.ws.invalidate()
            if proj.id != displayed[0]:
                self._show_current_project()
            else:
                self.reload_all()
        ids = {x["id"] for x in self.ws.reviews()}
        new = ids - getattr(self, "_seen_reviews", set())
        self.act_review.setVisible(bool(ids))
        self.act_review.setText(f"AI 审阅 ({len(ids)})")
        if new and not getattr(self, "_review_open", False):
            self._seen_reviews = ids
            self.open_review(sorted(new)[0])

    def _reload_modules(self) -> None:
        from app.modules import list_modules
        self.module_list.clear()
        for m in list_modules():
            it = QListWidgetItem(f"{m['name']}   · {len(m['pins'])} 引脚")
            it.setData(Qt.UserRole, m)
            it.setToolTip("双击放置到画布中央")
            self.module_list.addItem(it)

    def _delete_module(self) -> None:
        item = self.module_list.currentItem()
        if not item:
            self.statusBar().showMessage("先在模块列表里选中一个模块", 5000)
            return
        mod = item.data(Qt.UserRole) or {}
        if QMessageBox.question(
                self, "删除模块",
                f"从模块库删除「{mod.get('name')}」？\n已放置的实例仍保留内嵌 .subckt，只是不能再新建。") != QMessageBox.Yes:
            return
        from app.modules import delete_module
        delete_module(str(mod.get("id")))
        self._reload_modules()
        self.statusBar().showMessage(f"已删除模块 {mod.get('name')}", 5000)

    def _package_module(self) -> None:
        from app.modules import package, save_module
        dlg = PackageDialog(self.ws, self)
        if dlg.exec() != QDialog.Accepted:
            return
        name, ports = dlg.payload()
        try:
            from app.modules import list_modules
            from app.repackage import preview as _preview, apply_to_projects
            old = next((m for m in list_modules()
                        if m.get("name") == name or m.get("id") == name), None)
            mod = package(self.ws.doc, name, dlg.inner, ports)
            mod["source_project_id"] = self.ws.project.id
            mod["source_worktree_id"] = self.ws.project.active_worktree_id
            mod["source_version"] = self.ws.project.version
            mod["source_hash"] = self.ws.doc.electrical_hash()
            mod["checked_version"] = self.ws.project.checked_version
            mode = "auto"
            if old:
                diff = _preview(old, mod)
                if not diff["same"]:
                    ans = QMessageBox.question(
                        self, "封装引脚发生变化",
                        f"新增 {diff['added']}，删除 {diff['removed']}，移动 {diff['moved']}。\n"
                        "是：保留现有器件外形；否：使用自动生成外形。\n"
                        "父工程同名引脚会继承，缺失引脚悬空并标为未 check。",
                        QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                        QMessageBox.Yes)
                    if ans == QMessageBox.Cancel:
                        return
                    mode = "preserve" if ans == QMessageBox.Yes else "auto"
            save_module(mod)
            if old:
                from app.main import store
                apply_to_projects(store, str(old.get("id")), str(old.get("name")), mod, mode)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "封装失败", str(e))
            return
        self._reload_modules()
        QMessageBox.information(
            self, "封装完成",
            f"模块 {mod['name']} 已保存（{len(mod['pins'])} 个引脚）。\n"
            "在左侧「模块」里双击即可放置到当前画布。")

    def _pick_module(self, item) -> None:
        mod = item.data(Qt.UserRole)
        if not mod:
            return
        for b in self.palette_btns:
            b.setChecked(False)
        self.btn_select.setChecked(False)
        self.btn_wire.setChecked(False)
        self.btn_label.setChecked(False)
        self.btn_bundle.setChecked(False)
        self.btn_probe.setChecked(False)
        self.canvas.set_tool({"kind": "place_module", "module": mod})
        self.statusBar().showMessage(
            f"单击画布放置模块 {mod.get('name')}；双击模块列表可自动放到中央", 8000)

    def _place_module(self, item) -> None:
        mod = item.data(Qt.UserRole)
        if not mod:
            return
        c = self.canvas
        cx, cy = c.to_world(QPointF(c.width() / 2, c.height() / 2))
        self.apply_ops([{"op": "add_block", "module": mod,
                         "layout": {"x": round(cx / 10) * 10, "y": round(cy / 10) * 10}}],
                       f"放置模块 {mod['name']}")

    def _relink_block(self, dev_id: str) -> None:
        from PySide6.QtWidgets import QFileDialog
        from app.modules import MODULE_DIR
        path, _ = QFileDialog.getOpenFileName(
            self, "重新链接模块", str(MODULE_DIR), "模块 JSON (*.json)")
        if not path:
            return
        try:
            mod = json.loads(Path(path).read_text(encoding="utf-8"))
            if not mod.get("pins") or not mod.get("subckt"):
                raise ValueError("文件不是有效的模块定义（缺 pins/subckt）")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "模块文件无效", str(e))
            return
        self.apply_ops([{"op": "relink_block", "device_id": dev_id, "module": mod}],
                       f"重新链接模块 {mod.get('name')}")

    def _edit_block(self, dev_id: str) -> None:
        """双击 BLOCK：优先进入封装源工程；没有源信息才退回符号编辑。"""
        dev = next((d for d in self.ws.doc.devices if d.id == dev_id), None)
        if not dev or dev.type != "BLOCK":
            return
        from app.modules import load_module
        mod = load_module(dev.block_module or "") if dev.block_module else None
        source = dev.block_source_project_id or (mod or {}).get("source_project_id")
        if not source:
            # 旧模块迁移：按模块名/工程名匹配一次，不修改历史电路。
            want = str((mod or {}).get("name") or dev.block_name or "").strip().lower()
            if want:
                for p in self.ws.projects():
                    if str(p.get("name", "")).strip().lower() == want:
                        source = str(p.get("id"))
                        break
        if source:
            try:
                self.ws.open_project(str(source))
                self._show_current_project()
                self.statusBar().showMessage(f"已进入封装工程 {source}", 5000)
                return
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "进入封装工程失败", str(e))
        self._edit_symbol(dev)

    def _edit_symbol_current(self) -> None:
        dev = next((d for d in self.ws.doc.devices
                    if self.canvas.selection and d.id == self.canvas.selection.get("id")
                    and d.type == "BLOCK"), None)
        if not dev:
            ids = self.canvas.selected_by_kind("device")
            dev = next((self.ws.doc.device(x) for x in ids
                        if self.ws.doc.device(x) and self.ws.doc.device(x).type == "BLOCK"), None)
        if dev:
            self._edit_symbol(dev)
        else:
            QMessageBox.information(self, "修改器件符号", "先选中一个封装器件（BLOCK）。")

    def _edit_symbol(self, dev) -> None:
        dlg = SymbolEditor(dev.block_name or dev.name, dev.block_shapes, dev.block_pins, self)
        tip = QLabel("提示：移动引脚后导线会自动跟随；按「引脚」按钮可新增引脚。")
        tip.setStyleSheet("color:#6b7280;font-size:11px;")
        if dlg.exec() != QDialog.Accepted:
            return
        shapes, pins = dlg.result_data()
        ops = [{"op": "update_block", "device_id": d.id, "shapes": shapes, "pins": pins}
               for d in self.ws.doc.devices
               if d.type == "BLOCK" and d.block_module == dev.block_module]
        self.apply_ops(ops, "修改模块符号")
        from app.modules import load_module, save_module
        mid = dev.block_module
        mod = load_module(mid) if mid else None
        if mod:
            mod["shapes"] = shapes
            mod["pins"] = pins
            save_module(mod)
        self._reload_modules()

    def _toggle_http(self) -> dict:
        if self.ai_server.state in ("on", "starting"):
            self._auto_http = False        # 手动关掉就别再自动拉起
        else:
            self._auto_http = True
            self._http_retries = 0
        st = self.ai_server.toggle()
        self.ai_global.set_http_status(st)
        if st["state"] == "on":
            self.statusBar().showMessage(f"AI 接口已开启 → {st['url']}", 6000)
        elif st["state"] == "off":
            self.statusBar().showMessage("AI 接口已关闭", 5000)
        else:
            self.statusBar().showMessage(
                f"AI 接口：{st['state']} {st.get('error', '')}", 8000)
        return st

    def _refresh_http_status(self) -> None:
        st = self.ai_server.status()
        # 启动失败自动重试（最多 3 次，间隔递增）；用户手动关闭后不再自动拉起
        if (st["state"] == "error" and getattr(self, "_auto_http", True)
                and getattr(self, "_http_retries", 0) < 3
                and "ICPLATO_NO_HTTP" not in st.get("error", "")):
            now = time.time()
            if now >= getattr(self, "_http_retry_at", 0.0):
                self._http_retries = getattr(self, "_http_retries", 0) + 1
                self._http_retry_at = now + 4 * self._http_retries
                self.ai_server.start()
                st = self.ai_server.status()
        if st["state"] == "on":
            self._http_retries = 0
        self.ai_global.set_http_status(st)

    def _selfcheck_http(self) -> None:
        """在后台做真实往返检测，结果用弹窗展示（连不上时不会卡住界面）。"""
        from PySide6.QtWidgets import QApplication

        if getattr(self, "_check_thread", None) and self._check_thread.is_alive():
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self._check_rows = None

        def work() -> None:
            self._check_rows = self.ai_server.selfcheck()

        self._check_thread = threading.Thread(target=work, name="ai-selfcheck", daemon=True)
        self._check_thread.start()

        def poll() -> None:
            if self._check_rows is None:
                QTimer.singleShot(150, poll)
                return
            QApplication.restoreOverrideCursor()
            rows = self._check_rows
            ok = sum(1 for r in rows if 200 <= r["code"] < 300)
            lines = [f"{r['name']:<6} {r['method']:<4} {r['path']:<22} "
                     f"{(r['code'] or '—'):>4}  {r['ms']:.0f} ms"
                     + (f"  {r['detail']}" if r["detail"] else "")
                     for r in rows]
            head = (f"成功 {ok}/{len(rows)} 项 — {self.ai_server.url}"
                    if ok == len(rows) else
                    f"只有 {ok}/{len(rows)} 项成功，接口地址 {self.ai_server.url}")
            QMessageBox.information(
                self, "接口自检",
                head + "\n\n" + "\n".join(lines)
                + "\n\n如果这里都不通，别的 AI 更连不上；先确认按钮显示「关闭 AI 接口」"
                  "（即接口正在运行）。"
                + "\n如果那个 AI 不在同一台电脑（云端/另一台机器），127.0.0.1 是它自己的"
                  "本机地址；需要设 ICPLATO_HOST=0.0.0.0 并用局域网 IP。")

        QTimer.singleShot(150, poll)

    def _ai_log_tail(self, n: int = 6) -> str:
        from app.main import AI_LOG

        try:
            if not AI_LOG.exists():
                return "（还没有 AI 访问记录）"
            lines = AI_LOG.read_text(encoding="utf-8", errors="ignore").splitlines()
            return "\n".join(lines[-n:]) or "（还没有 AI 访问记录）"
        except OSError:
            return "（日志读取失败）"

    def _policy(self, key: str, value: str) -> None:
        self.ws.set_policy({key: value})

    def _review(self, rid: str, ok: bool) -> None:
        msg = self.ws.approve(rid, ok)
        self.statusBar().showMessage(msg, 5000)
        self.reload_all()

    def _switch_project(self, idx: int) -> None:
        pid = self.proj_combo.itemData(idx)
        if not pid or pid == self.ws.project.id:
            return
        self.ws.open_project(pid)
        self._remember_recent(pid)
        self._show_current_project()

    def _show_current_project(self) -> None:
        self.result = None
        self.run_id = None
        self.job = None          # 旧工程的仿真留在后台，结果仍在 runs/ 里
        self.wave_sel = set()
        self._pending_script = None
        self.canvas.set_op(None, False)
        self.act_op.setEnabled(False)
        self.wave_dock.hide()
        self.canvas.set_selection(None)
        self.reload_all(initial=True)
        QTimer.singleShot(120, self.canvas.auto_fit)

    def _open_project_tree(self) -> None:
        dlg = ProjectMindMap(self.ws, self._open_project_from_manager,
                             self._copy_block_node, self)
        dlg.exec()

    def _copy_block_node(self, pid: str) -> None:
        from app.modules import list_modules
        mod = next((m for m in list_modules()
                    if str(m.get("source_project_id")) == str(pid)), None)
        if mod:
            self.canvas.set_block_clipboard(mod)
            self.statusBar().showMessage(f"已复制封装节点 {mod.get('name')}", 4000)
        else:
            self.statusBar().showMessage("该节点没有可放置的封装模块", 4000)

    def _open_worktree_manager(self) -> None:
        dlg = WorktreeDialog(self.ws, self)
        if dlg.exec() and dlg.changed:
            self.result = None
            self.wave_sel = set()
            self.reload_all(initial=True)

    def _open_project_manager(self) -> None:
        dlg = ProjectManagerDialog(
            self.ws, self._open_project_from_manager,
            self._new_project, self._delete_project_id, self)
        dlg.exec()

    def _fill_recent_menu(self) -> None:
        menu = self.btn_recent.menu()
        menu.clear()
        projects = {str(p.get("id")): p for p in self.ws.projects()}
        shown = 0
        for pid in self._recent_ids:
            p = projects.get(str(pid))
            if not p:
                continue
            act = menu.addAction(str(p.get("name") or pid))
            act.triggered.connect(lambda _=False, x=str(pid): self._open_project_from_manager(x))
            shown += 1
            if shown >= 8:
                break
        if not shown:
            a = menu.addAction("（暂无最近工程）")
            a.setEnabled(False)

    def _remember_recent(self, pid: str) -> None:
        self._recent_ids = [str(pid)] + [x for x in self._recent_ids if str(x) != str(pid)]
        self._recent_ids = self._recent_ids[:8]
        self.settings.setValue("recent_projects", json.dumps(self._recent_ids))

    def _open_project_from_manager(self, pid: str) -> None:
        try:
            self.ws.open_project(pid)
            self._remember_recent(pid)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开工程失败", str(e))
            return
        self._show_current_project()

    def _delete_project_id(self, pid: str) -> None:
        proj = next((p for p in self.ws.projects() if p.get("id") == pid), None)
        if not proj:
            return
        if QMessageBox.question(
                self, "删除工程",
                f"删除工程「{proj.get('name')}」及其 runs/revisions/history？\n此操作不可撤销。") != QMessageBox.Yes:
            return
        try:
            self.ws.delete_project(pid)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "删除失败", str(e))
            return
        self.result = None
        self.wave_sel = set()
        self.reload_all(initial=True)

    def _delete_project(self) -> None:
        proj = self.ws.project
        if not proj:
            return
        if QMessageBox.question(
                self, "删除工程",
                f"删除工程「{proj.name}」及其 runs/revisions/history？\n此操作不可撤销。") != QMessageBox.Yes:
            return
        try:
            self.ws.delete_project(proj.id)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "删除失败", str(e))
            return
        self.result = None
        self.wave_sel = set()
        self.reload_all(initial=True)

    def _new_project(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "新建工程", "工程名称：", text="new_circuit")
        if not ok or not name.strip():
            return
        try:
            self.ws.new_project(name.strip())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "无法新建工程", str(e))
            return
        self.result = None
        self.wave_sel = set()
        self.canvas.set_op(None, False)
        self.act_op.setEnabled(False)
        self.wave_dock.hide()
        self.reload_all(initial=True)

    # ---------------- 工具 ----------------
    def _set_tool_kind(self, kind: str) -> None:
        for b in self.palette_btns:
            b.setChecked(False)
        self.btn_select.setChecked(kind == "select")
        self.btn_wire.setChecked(kind == "wire")
        self.btn_label.setChecked(kind == "label")
        self.btn_bundle.setChecked(kind == "bundle")
        self.btn_probe.setChecked(kind == "probe")
        self.canvas.set_tool({"kind": kind})
        self.statusBar().showMessage({
            "select": "选择：拖动空白框选（完全框住才选中），Ctrl 加选，Ctrl+R 旋转",
            "wire": "走线：单击起点，移动鼠标，单击转向；点引脚/导线或 Enter 结束",
            "label": "网名：点引脚或导线，输入名称；点引脚会钉住",
            "bundle": "线束：单击起点、终点；成员仍是彼此独立的线",
            "probe": "探针：点导线测电压，点器件引脚测电流",
        }.get(kind, kind), 8000)

    def _pick_tool(self, dtype: str) -> None:
        self.btn_select.setChecked(False)
        self.btn_wire.setChecked(False)
        self.btn_label.setChecked(False)
        self.btn_bundle.setChecked(False)
        self.btn_probe.setChecked(False)
        for b, t in zip(self.palette_btns,
                        ["R", "C", "L", "V", "I", "NMOS", "PMOS", "GND", "BUSTAP"]):
            b.setChecked(t == dtype)
        self.canvas.set_tool({"kind": "place", "type": dtype})

    def _pick_library_entry(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.UserRole)
        if not data:
            return
        dtype = "NMOS" if data["kind"] == "nmos" else "PMOS"
        self._pick_tool(dtype)
        self.canvas.set_tool({"kind": "place", "type": dtype,
                              "model": {"library_id": data["lib"], "model": data["model"],
                                        "entry_id": data["entry"]}})

    # ---------------- 仿真 ----------------
    def _netlist(self) -> dict:
        return self.ws.netlist(self.sim.corner.currentData(), self.sim.analysis.currentData())

    def _run_current(self) -> None:
        self._run(self.sim.analysis.currentData(), {})

    def _open_script_dialog(self) -> None:
        from .script_ui import ScriptDialog

        ScriptDialog(self.ws, self._run_script, self).exec()

    def _run_script(self, script: dict) -> None:
        analysis = str(script.get("analysis") or "tran")
        settings = dict(script.get("settings") or {})
        vectors = script.get("vectors") or []
        settings["extra_vectors"] = [dict(v) for v in vectors if isinstance(v, dict)]
        if script.get("measures") is not None:
            settings["measures"] = [str(x) for x in script.get("measures") or []]
        if script.get("control") is not None:
            settings["extra_control"] = [str(x) for x in script.get("control") or []]
        self._pending_script = dict(script)
        self._run(analysis, settings)

    def _run(self, analysis: str, settings: dict) -> None:
        # 允许"边跑边改"：旧的仿真留在后台继续（可随时切回看结果），
        # 新任务只接管面板；所有准备/执行/解析都在工作线程，UI 不阻塞。
        if getattr(self, "job", None) and self.job.active:
            self.jobs.append(self.job)
        try:
            self.job = self.ws.start_sim_async(analysis, settings)
        except ValueError as e:
            QMessageBox.warning(self, "无法仿真", str(e))
            return
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "仿真启动失败", f"{type(e).__name__}: {e}")
            return
        self.run_id = self.job.run_id
        self.sim.set_running(True)
        self.sim.show_status({"status": "preparing", "snapshot": {}}, None)
        # 不强行切走右侧页签：用户可能正在属性页改参数
        self.statusBar().showMessage("仿真在后台运行，可以继续编辑电路", 8000)
        self.timer.start()

    def _cancel(self) -> None:
        if getattr(self, "job", None):
            self.job.cancel()
        elif self.run_id:
            self.ws.cancel_sim(self.run_id)

    def _poll(self) -> None:
        job = getattr(self, "job", None)
        if not job:
            self.timer.stop()
            return
        self.run_id = job.run_id
        st = job.state
        if st in ("preparing", "running"):
            snap = job.snapshot or {}
            self.sim.show_status({"status": st, "snapshot": snap}, None)
            if st == "running":
                self.statusBar().showMessage(
                    f"仿真运行中（v{snap.get('doc_version', '?')}）· 可继续编辑电路", 4000)
            return

        self.timer.stop()
        self.sim.set_running(False)
        info = job.info or {"status": st, "snapshot": job.snapshot,
                            "error": job.error}
        self.sim.show_status(info, None)
        if job.run_id:
            self.sim.set_log(self.ws.sim_log(job.run_id))
        if st != "done":
            self.statusBar().showMessage(
                f"仿真 {st}：{job.error or info.get('error', '')}", 12000)
            if st == "failed":
                self.tabs.setCurrentWidget(self.sim)
                self.sim.tabs.setCurrentIndex(1)
            return
        result = job.result
        if not result:
            self.statusBar().showMessage("结果读取失败（已被清理？）", 8000)
            return
        self._on_results(result)

    def _on_results(self, result: dict) -> None:
        self.result = result
        if result["analysis"] == "op":
            self.canvas.set_op(result.get("op"), True)
            self.act_op.setEnabled(True)
            self.act_op.setChecked(True)
            self.wave_dock.hide()
        else:
            self.canvas.set_op(None, False)
            self.act_op.setEnabled(False)
            init = {s["expr"] for s in result["series"] if s["kind"] == "voltage"}
            series = [s["expr"] for s in result["series"] if s["kind"] == "voltage"][:4]
            if not series:
                series = [s["expr"] for s in result["series"][:3]]
            script = getattr(self, "_pending_script", None)
            if script:
                wanted = set()
                for item in script.get("plots") or []:
                    wanted.update(str(x) for x in (item.get("y") or []))
                if not wanted:
                    for item in script.get("vectors") or []:
                        wanted.add(str(item.get("label") or item.get("expr") or ""))
                picked = {s["expr"] for s in result["series"]
                          if s.get("label") in wanted or s["expr"] in wanted}
                if picked:
                    series = sorted(picked)
            self.wave_sel = set(series) or init
            self.wave.set_chosen(self.wave_sel)
            self.wave.set_result(result)
            self.wave_dock.show()
            self.wave_dock.raise_()
            self.act_ana.setEnabled(True)
            if script:
                self.statusBar().showMessage(
                    f"自定义仿真完成：{script.get('title') or script.get('name') or ''}", 8000)
                if any(str(p.get("kind")) == "eye" for p in script.get("plots") or []):
                    QTimer.singleShot(0, lambda r=result: AnalysisDialog(r, self).exec())
                self._pending_script = None
            self.statusBar().showMessage(
                "瞬态完成 · 点工具栏「分析 / 眼图」看眼图、频谱和边沿统计", 12000)
        cur_job = self.job
        self.sim.show_status(
            (cur_job.info if cur_job else None) or {"status": "done", "snapshot": {}}, result)
        if result.get("is_current") is False:
            self.statusBar().showMessage(
                f"{result['analysis'].upper()} 完成，但结果对应修改前的电路"
                f"（v{result['doc_version']}）", 12000)
        else:
            self.statusBar().showMessage(
                f"{result['analysis'].upper()} 完成：{len(result['scale'])} 点 "
                f"(v{result['doc_version']})", 6000)
        self.props.rebuild(self.canvas.selection, result, self.wave_sel)

    def _open_batch(self, parallel: int = 4) -> None:
        from .batch_ui import BatchDialog

        settings = {
            "tran_step": self.sim.tran_step.text().strip() or "10p",
            "tran_stop": self.sim.tran_stop.text().strip() or "2n",
            "ac_start": self.sim.ac_start.text().strip() or "1k",
            "ac_stop": self.sim.ac_stop.text().strip() or "100Meg",
            "temperature": self.sim.temp.value(),
            "corner": self.sim.corner.currentData() or None,
        }
        dlg = BatchDialog(self.ws, settings, self.sim.analysis.currentData(),
                          parallel=parallel, open_cb=self._open_run, parent=self)
        dlg.exec()

    def _choose_run(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        runs = sorted(self.ws.runs(), key=lambda r: r.get("created") or "", reverse=True)
        if not runs:
            QMessageBox.information(self, "打开仿真结果", "当前工程还没有仿真运行记录。")
            return
        labels = [
            f"{r.get('created', '')} · {str(r.get('analysis', '')).upper()} · "
            f"{'完成' if r['status'] == 'done' else '失败'} · v{r.get('doc_version', '?')} · "
            f"{'当前电路' if r.get('is_current') else '旧电路'} · {r['run_id']}"
            for r in runs
        ]
        selected, ok = QInputDialog.getItem(
            self, "打开仿真结果", "选择当前工程的运行：", labels, 0, False,
        )
        if ok:
            self._open_run(runs[labels.index(selected)]["run_id"])

    def _load_csv_result(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        start = str(self.ws.project.results_dir)
        path, _ = QFileDialog.getOpenFileName(
            self, "从 CSV 加载仿真结果", start, "CSV 数据 (*.csv);;所有文件 (*)")
        if not path:
            return
        try:
            result = self.ws.load_csv_result(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "加载失败", f"{type(e).__name__}: {e}")
            return
        self._on_results(result)
        self.statusBar().showMessage(f"已加载 {path}", 6000)

    def _open_run(self, run_id: str) -> None:
        """把某次历史/批量运行的结果载入波形面板。"""
        result = self.ws.sim_result(run_id)
        if not result:
            self.statusBar().showMessage(f"结果 {run_id} 读不到（可能已清理）", 8000)
            return
        self.run_id = run_id
        self._on_results(result)

    def _toggle_op(self, on: bool) -> None:
        self.canvas.set_op(self.canvas.op, on)

    def _api_ui_request(self, payload: dict) -> dict:
        """HTTP 线程调用：投递到 Qt 主线程并等待实际显示回执。"""
        fut: Future = Future()
        self._ui_queue.put((fut, payload))
        try:
            return fut.result(timeout=30)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"桌面显示超时或失败: {e}") from e

    def _poll_api_ui(self) -> None:
        while True:
            try:
                fut, payload = self._ui_queue.get_nowait()
            except queue.Empty:
                return
            try:
                fut.set_result(self._perform_api_ui(payload))
            except Exception as e:  # noqa: BLE001
                fut.set_exception(e)

    def _perform_api_command(self, payload: dict) -> dict:
        """Qt 主线程执行 AI 的 UI 命令；所有参数都来自 JSON，不拼 eval。"""
        pid = str(payload.get("project_id") or "")
        if pid and (not self.ws.project or self.ws.project.id != pid):
            self.ws.open_project(pid)
            self.reload_all()
        cmd = str(payload.get("command") or "state")
        args = dict(payload.get("args") or {})
        c = self.canvas
        if cmd == "state":
            pass
        elif cmd == "fit":
            c.fit(); c.update()
        elif cmd == "zoom":
            factor = float(args.get("factor") or 1.2)
            c.zoom_at(factor, QPointF(c.width() / 2, c.height() / 2))
            c.update()
        elif cmd == "pan":
            c.ox += float(args.get("dx") or 0) * c.k
            c.oy += float(args.get("dy") or 0) * c.k
            c.update()
        elif cmd == "tool":
            kind = str(args.get("kind") or "select")
            if kind not in ("select", "wire", "label", "bundle", "probe"):
                raise ValueError(f"未知工具 {kind}")
            self._set_tool_kind(kind)
        elif cmd == "select":
            ids = {str(x) for x in (args.get("ids") or [])}
            c.select_many(ids)
        elif cmd == "select_all":
            ids = {d.id for d in self.ws.doc.devices}
            ids |= {w.id for w in self.ws.doc.wires}
            ids |= {b.id for b in self.ws.doc.bundles}
            ids |= {l.id for l in self.ws.doc.labels}
            c.select_many(ids)
        elif cmd == "clear_selection":
            c.set_selection(None)
        elif cmd == "show_pin_nets":
            c.show_pin_nets = bool(args.get("show", True)); c.update()
        elif cmd == "highlight_net":
            c.set_highlight_net(args.get("net_id") or None)
        elif cmd == "label_threshold":
            c.label_threshold = float(args.get("value") or 0.62); c.update()
        elif cmd == "save":
            self._save()
        elif cmd == "undo":
            self._undo()
        elif cmd == "redo":
            self._redo()
        elif cmd == "delete_selection":
            self._delete_selection()
        elif cmd == "rotate_selection":
            self._rotate_selection()
        elif cmd in ("ai_console", "show_ai_console"):
            self.ai_global_dock.show()
            self.ai_global_dock.raise_()
            self.ai_global.refresh_trust()
        elif cmd == "open_analysis":
            if not self.result:
                raise ValueError("当前没有结果，先打开/运行一个结果")
            dlg = AnalysisDialog(self.result, self)
            dlg.show(); dlg.raise_()
        else:
            raise ValueError(f"未知 UI 命令 {cmd}")
        return {"ok": True, "command": cmd, "project_id": self.ws.project.id,
                "zoom": c.k, "tool": c.tool.get("kind"),
                "selection": sorted(c.multi_selection),
                "highlight_net": c.highlight_net_id,
                "show_pin_nets": c.show_pin_nets}

    def _perform_api_ui(self, payload: dict) -> dict:
        if payload.get("command"):
            return self._perform_api_command(payload)
        pid = str(payload.get("project_id") or "")
        if pid and (not self.ws.project or self.ws.project.id != pid):
            self.ws.open_project(pid)
            self.reload_all()
        from app import results as results_mod
        from app.main import sim as api_sim
        res = results_mod.get_result(self.ws.project, api_sim, str(payload["result_id"]))
        if not res:
            raise ValueError(f"结果 {payload.get('result_id')} 不存在")
        view = str(payload.get("view") or "eye")
        params = dict(payload.get("params") or {})
        if payload.get("signal"):
            params.setdefault("signal", payload.get("signal"))
        self.run_id = str(payload["result_id"])
        self._on_results(res)
        if view == "waveform":
            self.wave_dock.show()
            self.wave_dock.raise_()
            return {"shown": True, "result_id": self.run_id, "view": "waveform",
                    "signal": payload.get("signal"), "params": params,
                    "visible": self.wave_dock.isVisible()}
        # 眼图：复用同一个 AnalysisDialog，而不是另写一套测量。
        dlg = AnalysisDialog(res, self, request=params)
        dlg.show()
        dlg.raise_()
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        return {"shown": True, "result_id": self.run_id, "view": "eye",
                "signal": dlg.sig.currentData(), "params": params,
                "visible": dlg.isVisible(), "period": dlg.period.text(),
                "offset": dlg.offset.text(), "tab": dlg.tabs.currentIndex()}

    def _cleanup_bundles(self) -> None:
        from app.main import _orphan_bundles
        cands = _orphan_bundles(self.ws.project)
        if not cands:
            QMessageBox.information(self, "清理线束", "没有发现未连接/自动线束。")
            return
        names = "\n".join(f"• {x['name']}（{x['reason']}）" for x in cands[:20])
        if QMessageBox.question(
                self, "清理未连接线束",
                f"发现 {len(cands)} 条候选：\n{names}\n\n只删除这些候选，操作可撤销。继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.apply_ops([{"op": "delete_bundle", "bundle_id": x["bundle_id"]}
                        for x in cands], "清理未连接线束")

    def _show_ai_console(self) -> None:
        """菜单/快捷键恢复被关闭的全局 AI 控制台。"""
        self.ai_global_dock.show()
        self.ai_global_dock.raise_()
        self.ai_global_dock.activateWindow()

    def _open_analysis(self) -> None:
        if not self.result:
            QMessageBox.information(self, "还没有结果", "先跑一次瞬态或 AC，再做眼图/频谱分析。")
            return
        AnalysisDialog(self.result, self).exec()

    def _show_help(self) -> None:
        from app import help as help_mod
        from app.main import app as fastapi_app
        from .core import registry as reg
        dlg = QDialog(self)
        dlg.setWindowTitle("AI 接口帮助（/api/ai/help）")
        dlg.resize(880, 640)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("AI 接入时先取目录，再按 topic 取细节；同一份内容也可以直接问接口。"))
        lst = QListWidget()
        lst.setMaximumHeight(120)
        for t in help_mod.index(reg, fastapi_app)["topics"]:
            it = QListWidgetItem(f"{t['name']} — {t['summary']}")
            it.setData(Qt.UserRole, t["name"])
            lst.addItem(it)
        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setFont(QFont("Consolas", 9))

        def load(item) -> None:
            d = help_mod.topic(item.data(Qt.UserRole), reg, fastapi_app)
            txt.setPlainText(d.get("text") or "\n".join(
                f"{r['method']:9s} {r['path']}" for r in d.get("items", [])))

        lst.itemClicked.connect(load)
        lst.setCurrentRow(0)
        load(lst.item(0))
        v.addWidget(lst)
        v.addWidget(txt, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        bb.clicked.connect(dlg.accept)
        v.addWidget(bb)
        dlg.exec()

    def _add_wave(self, expr: str) -> None:
        self.wave_sel = set(self.wave_sel) | {expr}
        self.wave.set_chosen(self.wave_sel)
        self.wave_dock.show()
        self.props.rebuild(self.canvas.selection, self.result, self.wave_sel)

    # ---------------- HTTP ----------------
    def start_http(self) -> dict:
        st = self.ai_server.start()
        if getattr(self, "ai", None):
            self.ai_global.set_http_status(st)
        if getattr(self, "http_timer", None):
            self.http_timer.start()
        return st

    def stop_http(self) -> dict:
        st = self.ai_server.stop()
        if getattr(self, "ai", None):
            self.ai_global.set_http_status(st)
        return st

    def showEvent(self, ev) -> None:  # noqa: N802
        super().showEvent(ev)
        if not getattr(self, "_first_show", False):
            self._first_show = True
            QTimer.singleShot(350, self.canvas.auto_fit)

    def closeEvent(self, ev) -> None:  # noqa: N802
        try:
            self.ai_server.stop()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(ev)


def apply_theme(app) -> None:
    """统一配色与样式（主程序和自动化脚本共用，避免截图/测试跑在系统默认风格下）。"""
    app.setStyle("Fusion")
    pal = QPalette()
    for role, col in (
        (QPalette.Window, "#f5f6fa"),
        (QPalette.WindowText, "#1f2937"),
        (QPalette.Base, "#ffffff"),
        (QPalette.AlternateBase, "#f7f8fc"),
        (QPalette.Text, "#1f2937"),
        (QPalette.Button, "#ffffff"),
        (QPalette.ButtonText, "#1f2937"),
        (QPalette.Highlight, "#2563eb"),
        (QPalette.HighlightedText, "#ffffff"),
        (QPalette.ToolTipBase, "#ffffff"),
        (QPalette.ToolTipText, "#1f2937"),
        (QPalette.PlaceholderText, "#9ca3af"),
    ):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(QSS)


def main() -> None:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("ic_plato")
    apply_theme(app)
    icon_file = asset_path("ic_plato.ico")
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))
    w = MainWindow()
    if icon_file.exists():
        w.setWindowIcon(QIcon(str(icon_file)))
    w.show()

    import os
    autorun = os.environ.get("ICPLATO_AUTORUN")
    if autorun:
        def _auto() -> None:
            try:
                w._run(autorun, {})
            except Exception:  # noqa: BLE001
                pass
        QTimer.singleShot(700, _auto)

    shot = os.environ.get("ICPLATO_SHOT")
    if shot:
        def grab() -> None:
            w.grab().save(shot)
            w.stop_http()          # 先停掉 AI 接口，避免退出时仍占着端口/线程
            app.quit()
        QTimer.singleShot(int(os.environ.get("ICPLATO_SHOT_DELAY", "2500")), grab)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
