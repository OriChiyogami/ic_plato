"""AI 可调用的桌面动作目录。

这里不是另一套业务实现，而是把现有 UI/ops 入口登记成稳定 action id，
让 AI 可以先 GET /api/actions，再选择 ops / HTTP / Qt 主线程命令。
"""
from __future__ import annotations

from typing import Any

ACTIONS: list[dict[str, Any]] = [
    # project
    {"id": "project.list", "category": "project", "method": "GET", "path": "/api/projects",
     "desc": "列出工程"},
    {"id": "project.create", "category": "project", "method": "POST", "path": "/api/projects",
     "desc": "新建工程", "body": {"name": "工程名"}},
    {"id": "project.open", "category": "project", "method": "POST",
     "path": "/api/projects/{pid}/open", "desc": "打开工程（会切换桌面活动工程）"},
    {"id": "project.delete", "category": "project", "method": "DELETE",
     "path": "/api/projects/{pid}", "desc": "删除工程（无 AI 专用保护，调用前确认）"},
    {"id": "project.save", "category": "project", "method": "POST", "path": "/api/project/save",
     "desc": "保存当前工程"},
    # ops
    {"id": "circuit.apply", "category": "circuit", "method": "POST", "path": "/api/circuit/apply",
     "desc": "原子提交电路操作（增删/移动/连线/标签/线束/阵列/模块）",
     "body": {"project_id": "可选", "base_version": 0, "ops": [], "author": "ai"}},
    {"id": "circuit.undo", "category": "circuit", "method": "POST", "path": "/api/circuit/undo"},
    {"id": "circuit.redo", "category": "circuit", "method": "POST", "path": "/api/circuit/redo"},
    {"id": "circuit.history", "category": "circuit", "method": "GET", "path": "/api/circuit/history"},
    {"id": "circuit.netlist", "category": "circuit", "method": "GET", "path": "/api/netlist"},
    {"id": "circuit.diagnostics", "category": "circuit", "method": "GET",
     "path": "/api/ai/query?kind=diagnostics"},
    # selection / view: 由桌面 Qt 主线程执行
    {"id": "selection.select", "category": "selection", "transport": "ui",
     "command": "select", "desc": "按 id 选择器件/导线/标签"},
    {"id": "selection.clear", "category": "selection", "transport": "ui",
     "command": "clear_selection"},
    {"id": "selection.all", "category": "selection", "transport": "ui", "command": "select_all"},
    {"id": "view.fit", "category": "view", "transport": "ui", "command": "fit"},
    {"id": "view.zoom", "category": "view", "transport": "ui", "command": "zoom",
     "body": {"factor": 1.2}},
    {"id": "view.pan", "category": "view", "transport": "ui", "command": "pan",
     "body": {"dx": 0, "dy": 0}},
    {"id": "view.pin_nets", "category": "view", "transport": "ui",
     "command": "show_pin_nets", "body": {"show": True}},
    {"id": "view.highlight_net", "category": "view", "transport": "ui",
     "command": "highlight_net", "body": {"net_id": "net:..."}},
    {"id": "view.label_threshold", "category": "view", "transport": "ui",
     "command": "label_threshold", "body": {"value": 0.62}},
    {"id": "tool.mode", "category": "tool", "transport": "ui", "command": "tool",
     "body": {"kind": "select|wire|label|bundle|probe"}},
    # result / analysis
    {"id": "result.list", "category": "result", "method": "GET",
     "path": "/api/results?project_id={project_id}"},
    {"id": "result.get", "category": "result", "method": "GET",
     "path": "/api/results/{result_id}?project_id={project_id}"},
    {"id": "result.eye", "category": "result", "method": "GET",
     "path": "/api/results/{result_id}/eye?project_id={project_id}&signal=..."},
    {"id": "result.window", "category": "result", "method": "GET",
     "path": "/api/results/{result_id}/window?project_id={project_id}&signal=..."},
    {"id": "result.eye_png", "category": "result", "method": "GET",
     "path": "/api/results/{result_id}/eye.png?project_id={project_id}"},
    {"id": "result.register", "category": "result", "method": "POST", "path": "/api/results/register"},
    {"id": "result.channel", "category": "result", "method": "POST", "path": "/api/channel/sdd21"},
    {"id": "result.analysis", "category": "result", "transport": "ui",
     "command": "open_analysis", "desc": "打开当前结果的桌面分析/眼图窗口"},
    {"id": "result.show", "category": "result", "method": "POST", "path": "/api/ui/show"},
    {"id": "result.show_status", "category": "result", "method": "GET",
     "path": "/api/ui/views/{view_id}"},
    # simulation
    {"id": "sim.run", "category": "sim", "method": "POST", "path": "/api/sim/run"},
    {"id": "sim.list", "category": "sim", "method": "GET",
     "path": "/api/sim/list?project_id={project_id}"},
    {"id": "sim.status", "category": "sim", "method": "GET",
     "path": "/api/sim/{run_id}?project_id={project_id}"},
    {"id": "sim.cancel", "category": "sim", "method": "POST",
     "path": "/api/sim/{run_id}/cancel"},
    {"id": "sim.result", "category": "sim", "method": "GET",
     "path": "/api/sim/{run_id}/result?project_id={project_id}"},
    {"id": "sim.custom", "category": "sim", "method": "POST", "path": "/api/ai/simulate/custom"},
    {"id": "sim.script.list", "category": "sim", "method": "GET", "path": "/api/sim/scripts"},
    {"id": "sim.script.run", "category": "sim", "method": "POST",
     "path": "/api/sim/scripts/{name}/run"},
    {"id": "sim.batch", "category": "sim", "method": "POST", "path": "/api/sim/batch"},
    {"id": "sim.batch.status", "category": "sim", "method": "GET",
     "path": "/api/sim/batch/{batch_id}"},
    # modules / libraries
    {"id": "module.list", "category": "module", "method": "GET", "path": "/api/modules"},
    {"id": "module.get", "category": "module", "method": "GET", "path": "/api/modules/{mid}"},
    {"id": "module.package", "category": "module", "method": "POST", "path": "/api/modules/package"},
    {"id": "module.delete", "category": "module", "method": "DELETE", "path": "/api/modules/{mid}"},
    {"id": "library.list", "category": "library", "method": "GET", "path": "/api/libraries"},
    {"id": "library.add", "category": "library", "method": "POST", "path": "/api/libraries"},
    # ui command bus
    {"id": "ui.command", "category": "ui", "method": "POST", "path": "/api/ui/command",
     "desc": "在桌面 Qt 主线程执行选择/视图/工具/保存等命令"},
    {"id": "ui.state", "category": "ui", "method": "GET", "path": "/api/ui/state"},
    {"id": "help", "category": "meta", "method": "GET", "path": "/api/ai/help"},
]


def catalog() -> dict[str, Any]:
    cats: dict[str, int] = {}
    for a in ACTIONS:
        cats[a.get("category", "other")] = cats.get(a.get("category", "other"), 0) + 1
    return {
        "format": "ic_plato.actions/1",
        "count": len(ACTIONS),
        "categories": cats,
        "hint": "ops 类动作统一走 POST /api/circuit/apply；ui 类动作先启动桌面版，再 POST /api/ui/command。",
        "actions": ACTIONS,
    }
