"""AI 可调用的桌面动作目录。

这里不是另一套业务实现，而是把现有 UI/ops 入口登记成稳定 action id，
让 AI 可以先 GET /api/actions，再选择 ops / HTTP / Qt 主线程命令。
"""
from __future__ import annotations

from typing import Any

ACTIONS: list[dict[str, Any]] = [
    # project
    {"id": "project.list", "category": "project", "method": "GET", "path": "/api/projects",
     "desc": "兼容接口：列出电路图"},
    {"id": "project.create", "category": "project", "method": "POST", "path": "/api/projects",
     "desc": "新建电路图，group_id 可选", "body": {"name": "电路图名称", "group_id": "group_x"}},
    {"id": "project.open", "category": "project", "method": "POST",
     "path": "/api/projects/{pid}/open", "desc": "打开工程（会切换桌面活动工程）"},
    {"id": "project.delete", "category": "project", "method": "DELETE",
     "path": "/api/projects/{pid}", "desc": "删除工程（无 AI 专用保护，调用前确认）"},
    {"id": "project.catalog", "category": "project", "method": "GET",
     "path": "/api/workspace/tree?include_archived=false",
     "desc": "读取项目→电路图目录树"},
    {"id": "project.catalog.create", "category": "project", "method": "POST",
     "path": "/api/workspace/projects", "body": {"name": "项目名"}},
    {"id": "project.catalog.update", "category": "project", "method": "PATCH",
     "path": "/api/workspace/projects/{group_id}",
     "body": {"name": "可选", "archived": False}},
    {"id": "project.catalog.delete", "category": "project", "method": "DELETE",
     "path": "/api/workspace/projects/{group_id}",
     "desc": "删除项目容器，所属电路图移到未归类"},
    {"id": "project.catalog.update_circuit", "category": "project", "method": "PATCH",
     "path": "/api/workspace/circuits/{pid}", "body": {"group_id": "group_x", "archived": True},
     "desc": "可独立修改电路图所属项目或归档状态"},
    {"id": "project.tree", "category": "project", "method": "GET",
     "path": "/api/ai/projects/tree?project_id={project_id}"},
    {"id": "project.worktrees", "category": "project", "method": "GET",
     "path": "/api/projects/{pid}/worktrees"},
    {"id": "project.worktree.create", "category": "project", "method": "POST",
     "path": "/api/projects/{pid}/worktrees"},
    {"id": "project.worktree.switch", "category": "project", "method": "POST",
     "path": "/api/projects/{pid}/worktrees/{wid}/switch?force=false"},
    {"id": "project.check", "category": "project", "method": "POST", "path": "/api/project/check"},
    {"id": "project.check_save", "category": "project", "method": "POST",
     "path": "/api/project/check-and-save"},
    {"id": "project.status", "category": "project", "method": "GET", "path": "/api/project/status"},
    {"id": "project.save", "category": "project", "method": "POST", "path": "/api/project/save",
     "desc": "保存当前工程"},
    # ops
    {"id": "circuit.apply", "category": "circuit", "method": "POST", "path": "/api/circuit/apply",
     "desc": "原子提交电路操作（增删/移动/连线/标签/线束/阵列/模块）",
     "body": {"project_id": "可选", "base_version": 0, "ops": [], "author": "ai"}},
    {"id": "circuit.preview_move", "category": "circuit", "method": "POST",
     "path": "/api/circuit/preview-move", "permission": "read", "requires": ["project_id", "base_version"],
     "body": {"project_id": "proj_x", "base_version": 0, "device_id": "dev_x", "x": 100, "y": 100}},
    {"id": "circuit.undo", "category": "circuit", "method": "POST", "path": "/api/circuit/undo"},
    {"id": "circuit.redo", "category": "circuit", "method": "POST", "path": "/api/circuit/redo"},
    {"id": "circuit.history", "category": "circuit", "method": "GET", "path": "/api/circuit/history"},
    {"id": "circuit.netlist", "category": "circuit", "method": "GET", "path": "/api/netlist"},
    {"id": "bundles.orphans", "category": "circuit", "method": "GET",
     "path": "/api/circuit/bundles/orphans?project_id={project_id}"},
    {"id": "bundles.cleanup", "category": "circuit", "method": "POST",
     "path": "/api/circuit/bundles/cleanup"},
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
    {"id": "module.repackage", "category": "module", "method": "POST",
     "path": "/api/modules/repackage"},
    {"id": "module.package", "category": "module", "method": "POST", "path": "/api/modules/package"},
    {"id": "module.delete", "category": "module", "method": "DELETE", "path": "/api/modules/{mid}"},
    {"id": "library.list", "category": "library", "method": "GET", "path": "/api/libraries"},
    {"id": "library.add", "category": "library", "method": "POST", "path": "/api/libraries"},
    # ui command bus
    {"id": "ui.command", "category": "ui", "method": "POST", "path": "/api/ui/command",
     "transport": "ui", "command": "ui_command",
     "desc": "在桌面 Qt 主线程执行选择/视图/工具/保存等命令"},
    {"id": "ui.state", "category": "ui", "method": "GET", "path": "/api/ui/state"},
    {"id": "ui.ai_console", "category": "ui", "transport": "ui", "command": "ai_console",
     "desc": "重新显示被关闭的全局 AI 控制台"},
    {"id": "measure.pam", "category": "measure", "method": "POST", "path": "/api/measure/pam"},
    {"id": "measure.dac", "category": "measure", "method": "POST", "path": "/api/measure/dac"},
    {"id": "measure.impedance", "category": "measure", "method": "POST", "path": "/api/measure/impedance"},
    {"id": "measure.dac_closed_loop", "category": "measure", "method": "POST",
     "path": "/api/measure/dac/closed_loop"},
    {"id": "measure.pll", "category": "measure", "method": "POST", "path": "/api/measure/pll"},
    {"id": "measure.pll.tuning", "category": "measure", "method": "POST", "path": "/api/measure/pll/tuning"},
    {"id": "measure.pnoise", "category": "measure", "method": "POST", "path": "/api/measure/pnoise"},
    {"id": "capabilities", "category": "meta", "method": "GET", "path": "/api/capabilities"},
    {"id": "recipe.list", "category": "recipe", "method": "GET",
     "path": "/api/recipes?project_id={project_id}"},
    {"id": "recipe.get", "category": "recipe", "method": "GET",
     "path": "/api/recipes/{name}?project_id={project_id}"},
    {"id": "recipe.save", "category": "recipe", "method": "PUT",
     "path": "/api/recipes/{name}?project_id={project_id}"},
    {"id": "recipe.run", "category": "recipe", "method": "POST",
     "path": "/api/recipes/{name}/run"},
    {"id": "ai.trust", "category": "meta", "method": "PUT", "path": "/api/ai/trust",
     "desc": "全局完全信任 AI：跳过所有审阅，跨工程/重启保存"},
    {"id": "help", "category": "meta", "method": "GET", "path": "/api/ai/help"},
]


def _enrich(a: dict[str, Any]) -> dict[str, Any]:
    """给每条动作补齐 requires / permission / example，作为稳定契约。"""
    item = dict(a)
    item.setdefault("transport", "ui" if item.get("command") else "http")
    if item["transport"] == "ui":
        item.setdefault("requires", ["desktop"])
        item.setdefault("permission", "ui")
        item.setdefault("example", {"project_id": "proj_x", "command": item.get("command"),
                                     "args": item.get("body") or {}})
    else:
        req = []
        path = str(item.get("path") or "")
        for token, key in (("{project_id}", "project_id"), ("{pid}", "project_id"),
                           ("{result_id}", "result_id"), ("{run_id}", "run_id"),
                           ("{batch_id}", "batch_id"), ("{view_id}", "view_id"),
                           ("{name}", "script_name"), ("{mid}", "module_id")):
            if token in path and key not in req:
                req.append(key)
        item.setdefault("requires", req)
        if item.get("id") == "circuit.apply":
            item.setdefault("permission", "topology")
            item.setdefault("requires", ["project_id", "base_version"])
        elif item.get("id") == "ai.trust":
            item.setdefault("permission", "global-admin")
        elif (item.get("method") or "GET").upper() == "GET":
            item.setdefault("permission", "read")
        else:
            item.setdefault("permission", "write")
        item.setdefault("example", {"method": item.get("method"), "path": item.get("path")})
    return item


def catalog() -> dict[str, Any]:
    cats: dict[str, int] = {}
    items = [_enrich(a) for a in ACTIONS]
    for a in items:
        cats[a.get("category", "other")] = cats.get(a.get("category", "other"), 0) + 1
    return {
        "format": "ic_plato.actions/1",
        "count": len(items),
        "categories": cats,
        "hint": "ops 统一走 POST /api/circuit/apply；批量连线用 connect_bus，先用 dry_run 查看逐位映射。ui 类动作走 POST /api/ui/command。",
        "trust": "PUT /api/ai/trust {trust_all:true} 可全局跳过 AI review；这是高风险总开关。",
        "actions": items,
    }
