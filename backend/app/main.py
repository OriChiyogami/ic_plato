"""FastAPI 服务：人类界面与 AI 接口共用同一套数据层与操作层。

启动：uvicorn app.main:app --port 8017（见 README）。

重构导航（当前仍是单文件，建议按段落拆 routers）：
  1. 基础/项目        health, projects, project, worktrees, check
  2. 电路             circuit/apply, bundles, history, reviews
  3. 仿真             sim/run, sim/list, sim/{id}, batch
  4. 结果              results, eye/window/png, channel/sdd21
  5. UI 桥             ui/show, ui/views, ui/command, ui/state
  6. 封装/模块         modules/package, modules/repackage, project tree
  7. AI              ai/circuit, ai/apply, ai/help, actions, trust
  8. 论文测量         measure/pam|dac|pll|pnoise, recipes, capabilities
约定：所有写操作显式 project_id + base_version；桌面和 API 必须共用 ops/store。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .connectivity import build_view
from .library import NATURE_LABEL, LibraryRegistry
from .model import CircuitDoc, SimSettings
from .modules import (
    delete_module,
    list_modules,
    load_module,
    package as package_module,
    save_module,
)
from .netlist import build_deck
from .ops import OpError, apply_ops
from . import actions, capabilities, channel, dac, pam, pll, pnoise, postproc, project_tree, recipes, repackage, results
from .editor_move import MoveScene
from .sim import SimManager
from .store import Store, VersionConflict, diff_docs
from .symbols import symbols_payload

# 允许被桌面版/打包后的 exe 指定数据目录（默认是仓库根目录）
ROOT = Path(os.environ.get("ICPLATO_HOME") or Path(__file__).resolve().parents[2])
PROJECTS_DIR = ROOT / "projects"
LIB_DIR = ROOT / "libraries"
FRONTEND_DIST = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "frontend" / "dist"

app = FastAPI(title="ic_plato — schematic + ngspice platform", version="0.1.0")

# AI 客户端可能来自浏览器页面（不同源），给 /api/* 放开 CORS；不带 Cookie。
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=False,
    allow_methods=["*"], allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# AI 访问日志：出问题（403/409/连接不通）时能直接看到请求和状态码
# ---------------------------------------------------------------------------
LOG_DIR = ROOT / "logs"
AI_LOG = LOG_DIR / "ai_requests.log"


# ---------------------------------------------------------------------------
# AI 在线名单与人类语言进展（界面只显示这些，不显示命令行/状态码）
# ---------------------------------------------------------------------------
AI_PRESENCE: dict[str, dict[str, Any]] = {}
AI_FEED: list[dict[str, Any]] = []

# 桌面版在启动时注册 Qt 主线程显示回调；独立 uvicorn 没有桌面时返回明确错误。
UI_HANDLER: Any = None
UI_VIEWS: dict[str, dict[str, Any]] = {}

# 全局 AI 信任开关：保存到数据根目录，不属于任何工程。
AI_TRUST_FILE = ROOT / "ai_global.json"
AI_TRUST_ALL = False
try:
    if AI_TRUST_FILE.exists():
        AI_TRUST_ALL = bool(json.loads(AI_TRUST_FILE.read_text(encoding="utf-8")).get("trust_all"))
except Exception:  # noqa: BLE001
    AI_TRUST_ALL = False


def get_ai_trust() -> bool:
    return bool(AI_TRUST_ALL)


def set_ai_trust(on: bool) -> bool:
    global AI_TRUST_ALL
    AI_TRUST_ALL = bool(on)
    try:
        AI_TRUST_FILE.write_text(json.dumps({"trust_all": AI_TRUST_ALL,
                                             "updated": time.time()}, ensure_ascii=False),
                                 encoding="utf-8")
    except OSError:
        pass
    return AI_TRUST_ALL


def set_ui_handler(handler: Any) -> None:
    global UI_HANDLER
    UI_HANDLER = handler


def _project_scoped(project_id: str | None):
    """显式 project_id；不依赖 store.active，也不切换活动工程。"""
    if project_id:
        try:
            return store.project_for(str(project_id))
        except FileNotFoundError:
            raise _bad(f"工程 {project_id} 不存在", 404) from None
    return store.require()


def _result_or_404(proj, result_id: str) -> dict[str, Any]:
    res = results.get_result(proj, sim, result_id)
    if not res:
        raise _bad(f"结果 {result_id} 不存在", 404)
    return res


def _num_param(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    from .units import parse_value
    try:
        return float(parse_value(str(v)))
    except Exception:  # noqa: BLE001
        raise ValueError(f"无法解析数值 {v!r}") from None


def _ai_name(name: str) -> str:
    text = str(name or "").strip()
    return text[:40] or "未命名 AI"


def _ai_touch(name: str, note: str = "") -> dict[str, Any]:
    key = _ai_name(name)
    item = AI_PRESENCE.setdefault(key, {"name": key, "first_seen": time.time()})
    item["last_seen"] = time.time()
    if note:
        item["note"] = note[:200]
    return item


def _ai_say(name: str, text: str, kind: str = "info") -> dict[str, Any]:
    item = _ai_touch(name)
    entry = {
        "name": item["name"],
        "text": str(text or "").strip()[:500],
        "kind": kind,
        "ts": time.strftime("%H:%M:%S"),
        "epoch": time.time(),
    }
    if entry["text"]:
        AI_FEED.append(entry)
        del AI_FEED[:-200]
    return entry


def _log_line(line: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if AI_LOG.exists() and AI_LOG.stat().st_size > 512 * 1024:
            AI_LOG.write_text("", encoding="utf-8")
        with AI_LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


@app.middleware("http")
async def _log_ai(request, call_next):
    import time as _t

    path = request.url.path
    if not path.startswith("/api/ai"):
        return await call_next(request)
    t0 = _t.perf_counter()
    try:
        resp = await call_next(request)
    except Exception as e:  # noqa: BLE001
        _log_line(f"{_t.strftime('%H:%M:%S')} {request.client.host if request.client else '-'} "
                  f"{request.method} {path} -> EXC {type(e).__name__}: {e}")
        raise
    ms = (_t.perf_counter() - t0) * 1000
    q = ("?" + request.url.query) if request.url.query else ""
    _log_line(f"{_t.strftime('%H:%M:%S')} {request.client.host if request.client else '-'} "
              f"{request.method} {path}{q} -> {resp.status_code} {ms:.0f}ms")
    return resp
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)

store = Store(PROJECTS_DIR)
registry = LibraryRegistry(LIB_DIR)
sim = SimManager(store, registry)


def _open_latest() -> None:
    """服务启动时自动打开最近的工程，避免空白/报错。"""
    if store.active is not None:
        return
    store.open_latest()


_open_latest()


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _project_payload(proj=None) -> dict[str, Any]:
    proj = proj or store.require()
    view = build_view(proj.doc)
    return {
        "project": {
            "id": proj.id, "name": proj.name, "version": proj.version,
            "path": str(proj.path), "created": proj.created, "modified": proj.modified,
            "policy": proj.policy,
        },
        "doc": json.loads(proj.doc.model_dump_json()),
        "view": json.loads(view.model_dump_json()),
        "electrical_hash": proj.doc.electrical_hash(),
        "runs": sim.list_runs(proj),
        "pending_reviews": [
            {"id": k, "summary": v["summary"], "ops": v["ops"],
             "created": v["created"], "author": v["author"]}
            for k, v in proj.pending_reviews.items()
        ],
    }


def _bad(msg: str, code: int = 400, extra: dict[str, Any] | None = None) -> HTTPException:
    detail = {"message": msg}
    if extra:
        detail.update(extra)
    return HTTPException(status_code=code, detail=detail)


# ---------------------------------------------------------------------------
# 环境 / 符号 / 库
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    st = sim.status()
    return {
        "ok": True,
        "python": sys.version.split()[0],
        "ngspice": st,
        "projects_dir": str(PROJECTS_DIR),
        "libraries": [
            {"id": l.id, "name": l.name, "kind": l.kind, "nature": l.nature,
             "nature_label": NATURE_LABEL.get(l.nature, l.nature),
             "models": [m["name"] for m in l.models],
             "subckts": [s["name"] for s in l.subckts]}
            for l in registry.libs.values()
        ],
    }


@app.get("/api/symbols")
def symbols() -> dict[str, Any]:
    return symbols_payload()


@app.get("/api/libraries")
def libraries() -> dict[str, Any]:
    out = []
    for lib in registry.libs.values():
        desc = registry.read_descriptor(lib.id)
        out.append({
            **lib.to_dict(),
            "nature_label": NATURE_LABEL.get(lib.nature, lib.nature),
            "descriptor": desc,
            "corners": [c.get("name") for c in desc.get("corners", [])],
        })
    return {"libraries": out}


class RegisterLib(BaseModel):
    path: str
    nature: Literal["predictive_model", "equivalent_model", "foundry_pdk",
                    "user_model", "unknown"] = "unknown"
    name: str | None = None
    nature_note: str = ""
    source_note: str = ""


@app.post("/api/libraries")
def register_library(body: RegisterLib) -> dict[str, Any]:
    try:
        lib = registry.register(body.path, nature=body.nature, name=body.name,
                                nature_note=body.nature_note, source_note=body.source_note)
    except Exception as e:  # noqa: BLE001
        raise _bad(str(e)) from None
    return {"library": lib.to_dict(), "descriptor": registry.read_descriptor(lib.id)}


@app.put("/api/libraries/{lib_id}/descriptor")
def put_descriptor(lib_id: str, desc: dict[str, Any]) -> dict[str, Any]:
    if lib_id not in registry.libs:
        raise _bad(f"库 {lib_id} 未注册", 404)
    registry.write_descriptor(lib_id, desc)
    return {"descriptor": registry.read_descriptor(lib_id)}


# ---------------------------------------------------------------------------
# 工程
# ---------------------------------------------------------------------------

@app.get("/api/projects")
def list_projects() -> dict[str, Any]:
    return {"projects": store.list()}


class NewProject(BaseModel):
    name: str = "untitled"
    group_id: str | None = None


@app.post("/api/projects")
def create_project(body: NewProject) -> dict[str, Any]:
    try:
        proj = store.create(body.name or "untitled", group_id=body.group_id)
    except FileNotFoundError:
        raise _bad("项目不存在", 404) from None
    except ValueError as e:
        raise _bad(str(e), 409, {"code": "project_exists"}) from None
    return _project_payload(proj)


@app.delete("/api/projects/{pid}")
def delete_project(pid: str) -> dict[str, Any]:
    try:
        store.delete(pid)
    except FileNotFoundError:
        raise _bad("工程不存在", 404) from None
    return {"deleted": pid, "active": store.active.id if store.active else None}


class WorkspaceProjectBody(BaseModel):
    name: str


class WorkspaceProjectUpdateBody(BaseModel):
    name: str | None = None
    archived: bool | None = None


class WorkspaceCircuitUpdateBody(BaseModel):
    group_id: str | None = None
    archived: bool | None = None


@app.get("/api/workspace/tree")
def workspace_tree(include_archived: bool = False) -> dict[str, Any]:
    return {"projects": store.catalog.tree(include_archived=include_archived)}


@app.post("/api/workspace/projects")
def workspace_project_create(body: WorkspaceProjectBody) -> dict[str, Any]:
    try:
        return {"project": store.catalog.create_project(body.name)}
    except ValueError as e:
        raise _bad(str(e), 409) from None


@app.patch("/api/workspace/projects/{group_id}")
def workspace_project_update(group_id: str, body: WorkspaceProjectUpdateBody) -> dict[str, Any]:
    try:
        return {"project": store.catalog.update_project(
            group_id, name=body.name, archived=body.archived)}
    except FileNotFoundError:
        raise _bad("项目不存在", 404) from None
    except ValueError as e:
        raise _bad(str(e), 409) from None


@app.delete("/api/workspace/projects/{group_id}")
def workspace_project_delete(group_id: str) -> dict[str, Any]:
    try:
        store.catalog.delete_project(group_id)
    except FileNotFoundError:
        raise _bad("项目不存在", 404) from None
    except ValueError as e:
        raise _bad(str(e), 409) from None
    return {"deleted": group_id}


@app.patch("/api/workspace/circuits/{pid}")
def workspace_circuit_update(pid: str, body: WorkspaceCircuitUpdateBody) -> dict[str, Any]:
    try:
        store.catalog.update_circuit(pid, group_id=body.group_id, archived=body.archived)
    except FileNotFoundError:
        raise _bad("项目或电路图不存在", 404) from None
    except ValueError as e:
        raise _bad(str(e), 409) from None
    return {"circuit_id": pid, "updated": True}


@app.post("/api/projects/{pid}/open")
def open_project(pid: str) -> dict[str, Any]:
    try:
        proj = store.open(pid)
    except FileNotFoundError:
        raise _bad(f"工程 {pid} 不存在", 404) from None
    return _project_payload(proj)


@app.get("/api/projects/{pid}/worktrees")
def worktrees_list(pid: str) -> dict[str, Any]:
    try:
        return {"project_id": pid, "worktrees": store.list_worktrees(pid)}
    except FileNotFoundError:
        raise _bad("工程不存在", 404) from None


class WorktreeBody(BaseModel):
    name: str


@app.post("/api/projects/{pid}/worktrees")
def worktree_create(pid: str, body: WorktreeBody) -> dict[str, Any]:
    try:
        wt = store.create_worktree(pid, body.name)
    except (ValueError, FileNotFoundError) as e:
        raise _bad(str(e), 422) from None
    return {"project_id": pid, "worktree": wt}


@app.post("/api/projects/{pid}/worktrees/{wid}/switch")
def worktree_switch(pid: str, wid: str, force: bool = False) -> dict[str, Any]:
    try:
        proj = store.switch_worktree(pid, wid, force=force)
    except (ValueError, FileNotFoundError) as e:
        raise _bad(str(e), 422) from None
    return {"project_id": pid, "active_worktree_id": proj.active_worktree_id,
            "version": proj.version, "dirty": proj.checked_version != proj.version}


@app.get("/api/project")
def get_project(project_id: str | None = None) -> dict[str, Any]:
    return _project_payload(_project_scoped(project_id))


class EditScope(BaseModel):
    project_id: str | None = None
    base_version: int | None = None


class SaveProject(EditScope):
    name: str | None = None


class CheckSaveBody(BaseModel):
    project_id: str | None = None
    save: bool = False


def _run_check(proj, save: bool) -> dict[str, Any]:
    errors = _deck_errors(proj.doc)
    view = build_view(proj.doc)
    errors += [d.message for d in view.diagnostics if d.level == "error"]
    errors = list(dict.fromkeys(errors))
    ok = not errors
    if save and ok:
        proj.checked_version = proj.version
        proj.checked_hash = proj.doc.electrical_hash()
        proj.checked_at = __import__("datetime").datetime.now().astimezone().isoformat(
            timespec="seconds")
        proj.check_errors = []
        proj.save_doc()
    elif save and errors:
        proj.check_errors = errors
        proj.save_doc()
    return {"project_id": proj.id, "ok": ok, "save": bool(save),
            "version": proj.version, "checked_version": proj.checked_version,
            "checked_hash": proj.checked_hash, "checked_at": proj.checked_at,
            "dirty": proj.checked_version != proj.version,
            "errors": errors, "warnings": [d.message for d in view.diagnostics
                                            if d.level == "warning"]}


@app.post("/api/project/check")
def project_check(body: CheckSaveBody | None = None) -> dict[str, Any]:
    body = body or CheckSaveBody()
    proj = _project_scoped(body.project_id)
    return _run_check(proj, body.save)


@app.post("/api/project/check-and-save")
def project_check_save(body: CheckSaveBody | None = None) -> dict[str, Any]:
    body = body or CheckSaveBody()
    body.save = True
    proj = _project_scoped(body.project_id)
    return _run_check(proj, True)


@app.get("/api/project/status")
def project_status(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"project_id": proj.id, "version": proj.version,
            "checked_version": proj.checked_version,
            "checked_hash": proj.checked_hash, "checked_at": proj.checked_at,
            "dirty": proj.checked_version != proj.version,
            "check_errors": proj.check_errors}


@app.post("/api/project/save")
def save_project(body: SaveProject) -> dict[str, Any]:
    proj = _edit_project(body)
    if body.name:
        proj.name = body.name
        proj.doc.name = body.name
    proj.save_doc()
    return {"saved": True, "version": proj.version, "path": str(proj.circuit_file)}


# ---------------------------------------------------------------------------
# 电路修改（人类界面与 AI 共用）
# ---------------------------------------------------------------------------

class ApplyBody(BaseModel):
    project_id: str | None = None
    base_version: int
    ops: list[dict[str, Any]]
    author: Literal["human", "ai"] = "human"
    dry_run: bool = False
    strict: bool = False
    note: str = ""
    ai_name: str = ""


def _check_edit_version(proj, base_version: int) -> None:
    if base_version != proj.version:
        view = build_view(proj.doc)
        raise _bad(
            f"版本冲突：请求基于版本 {base_version}，当前已是 {proj.version}"
            "（可能有人/另一个 AI 刚改过）。请重新读取电路后再提交。",
            409,
            {"code": "version_conflict", "current_version": proj.version,
             "current_hash": proj.doc.electrical_hash(),
             "diagnostics": [d.model_dump() for d in view.diagnostics if d.level == "error"]},
        )

def _edit_project(scope: EditScope | None):
    proj = _project_scoped(scope.project_id if scope else None)
    if scope and scope.base_version is not None:
        _check_edit_version(proj, scope.base_version)
    return proj


class PreviewMoveBody(BaseModel):
    project_id: str
    base_version: int
    device_id: str
    x: float
    y: float


@app.post("/api/circuit/preview-move")
def preview_move(body: PreviewMoveBody):
    proj = _project_scoped(body.project_id)
    _check_edit_version(proj, body.base_version)
    try:
        return MoveScene(proj.doc).plan({"op": "move_device", "device_id": body.device_id,
                                         "x": body.x, "y": body.y})
    except ValueError as exc:
        raise _bad(str(exc), 422) from None


@app.post("/api/circuit/apply")
def circuit_apply(body: ApplyBody) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    _check_edit_version(proj, body.base_version)
    try:
        applied = apply_ops(proj.doc, body.ops, registry, strict=body.strict)
    except OpError as e:
        raise _bad(str(e), 422, {"code": "op_failed", "index": e.index,
                                 "op": e.op}) from None

    view = build_view(applied.doc)
    diff = diff_docs(proj.doc, applied.doc)

    if body.dry_run:
        return {"status": "dry_run", "version": proj.version,
                "diff": diff, "created": applied.created, "summary": applied.summary,
                "diagnostics": [d.model_dump() for d in view.diagnostics],
                "netlist_errors": _deck_errors(applied.doc)}

    need_review = (body.author == "ai" and not get_ai_trust() and any(
        proj.policy.get(c) == "review" for c in applied.classes
    ))
    if need_review:
        rid = "rev_" + uuid4().hex
        proj.pending_reviews[rid] = {
            "id": rid, "author": body.author, "ops": body.ops,
            "summary": diff["summary"], "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "base_version": body.base_version,
            "worktree_id": proj.active_worktree_id,
            "classes": sorted(applied.classes),
        }
        if body.author == "ai":
            _ai_say(body.ai_name or "AI", f"提交了待审阅修改：{diff['summary']}", "review")
        return {"status": "pending_review", "review_id": rid,
                "diff": diff, "classes": sorted(applied.classes),
                "message": "该修改包含需要人工审阅的操作，等待确认后才会生效"}

    summary = body.note or diff["summary"] or "修改电路"
    try:
        store.commit(applied.doc, author=body.author, summary=summary,
                     ops=body.ops, project=proj, expected_version=body.base_version)
    except VersionConflict as e:
        raise _bad(str(e), 409, {"code": "version_conflict", "current_version": proj.version}) from None
    try:
        deck = build_deck(applied.doc, registry)
        if deck.text and not deck.errors:
            proj.write_netlist(deck.text)
    except Exception:  # noqa: BLE001
        pass
    if body.author == "ai":
        _ai_say(body.ai_name or "AI", f"已修改：{summary}", "done")
    return {"status": "applied", "version": proj.version,
            "diff": diff, "created": applied.created,
            "payload": _project_payload(proj)}


def _module_summary(mod: dict[str, Any]) -> dict[str, Any]:
    pins = mod.get("pins") or []
    return {
        "id": mod.get("id"),
        "name": mod.get("name"),
        "pins": [p.get("name") for p in pins],
        "pin_count": len(pins),
        "source": mod.get("source"),
        "has_subckt": bool(mod.get("subckt")),
    }


def _hierarchy_payload(doc: CircuitDoc, view) -> dict[str, Any]:
    """给 AI 的层次视图：先看模块实例/端口，再看扁平器件。

    这是只读视图，不改变网表；目的是防止 AI 把 2775 个晶体管当成一张平铺网表阅读。
    """
    dev_by_id = {d.id: d for d in doc.devices}
    net_by_id = {n.id: n for n in view.nets}
    instances = []
    for dev in doc.devices:
        if dev.type != "BLOCK":
            continue
        pins = []
        for pin in dev.block_pins:
            name = pin.get("name")
            nid = view.pin_net.get(f"{dev.id}:{name}")
            net = net_by_id.get(nid)
            pins.append({
                "name": name,
                "net_id": nid,
                "net": net.name if net else None,
                "dir": pin.get("side", "left"),
                "bundle": pin.get("bundle"),
            })
        xy = list(dev.pin_positions().values())
        instances.append({
            "device_id": dev.id,
            "name": dev.name,
            "module_id": dev.block_module,
            "module": dev.block_name,
            "pins": pins,
            "position": dev.layout.model_dump(),
            "bbox": ([min(p[0] for p in xy), min(p[1] for p in xy),
                      max(p[0] for p in xy), max(p[1] for p in xy)] if xy else None),
        })

    arrays = [{
        "id": a.id, "name": a.name, "base_device_id": a.base_device_id,
        "count": len(a.device_ids), "collapsed": a.collapsed,
        "pitch_x": a.rule.pitch_x, "pitch_y": a.rule.pitch_y,
        "param_exprs": a.rule.param_exprs,
    } for a in doc.arrays]

    bundles = [{
        "id": b.id, "name": b.name, "count": len(b.members),
        "members": b.members[:64],
        "note": "线束成员仍是独立网络，不是总线",
    } for b in doc.bundles]

    flat = [d for d in doc.devices if d.type not in ("BLOCK", "BUSTAP")]
    by_type = Counter(d.type for d in flat)
    block_names = [i["module"] for i in instances if i.get("module")]
    interface_net_ids = {
        nid for inst in instances for p in inst["pins"] if (nid := p.get("net_id"))
    }
    interface_nets = []
    for net in view.nets:
        if net.id not in interface_net_ids:
            continue
        interface_nets.append({
            "id": net.id, "name": net.name, "spice": net.spice_name,
            "pins": len(net.pins),
            "blocks": sorted({p.device_name for p in net.pins
                              if dev_by_id.get(p.device_id)
                              and dev_by_id[p.device_id].type == "BLOCK"}),
        })

    return {
        "counts": {
            "devices": len(doc.devices),
            "block_instances": len(instances),
            "flat_devices": len(flat),
            "arrays": len(arrays),
            "bundles": len(bundles),
            "probes": len(doc.probes),
            "nets": len(view.nets),
        },
        "flat_by_type": dict(sorted(by_type.items())),
        "instances": instances,
        "interface_nets": interface_nets,
        "arrays": arrays,
        "bundles": bundles,
        "module_library": [_module_summary(m) for m in list_modules()],
        "hint": (
            "先读 instances/interface_nets/module_library，理解顶层功能与端口；"
            "只有需要核对外观或内部实现时才读平铺器件。"
            "封装用 POST /api/modules/package，实例化用 op=add_block。"
        ),
    }


def _deck_errors(doc: CircuitDoc) -> list[str]:
    try:
        return build_deck(doc, registry).errors
    except Exception as e:  # noqa: BLE001
        return [str(e)]


def _orphan_bundles(proj) -> list[dict[str, Any]]:
    from math import hypot
    pins = [xy for d in proj.doc.devices for xy in d.pin_positions().values()]
    wires = [w.points for w in proj.doc.wires]
    labels = [(l.x, l.y) for l in proj.doc.labels]
    out = []
    for b in proj.doc.bundles:
        near = False
        for x, y in b.points:
            if any(hypot(x - px, y - py) <= 8 for px, py in pins):
                near = True; break
            if any(hypot(x - lx, y - ly) <= 8 for lx, ly in labels):
                near = True; break
            for pts in wires:
                for a, c in zip(pts, pts[1:]):
                    # 点到线段距离，正交线可直接用包围盒近似
                    if min(a[0], c[0]) - 8 <= x <= max(a[0], c[0]) + 8 and \
                       min(a[1], c[1]) - 8 <= y <= max(a[1], c[1]) + 8:
                        near = True; break
                if near: break
            if near: break
        if b.origin == "auto" or not near:
            out.append({"bundle_id": b.id, "name": b.name,
                        "points": b.points, "origin": b.origin,
                        "reason": "auto" if b.origin == "auto" else "no endpoint contact"})
    return out


@app.get("/api/circuit/bundles/orphans")
def bundle_orphans(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"project_id": proj.id, "bundles": _orphan_bundles(proj)}


class BundleCleanupBody(BaseModel):
    project_id: str | None = None
    bundle_ids: list[str] = Field(default_factory=list)
    base_version: int | None = None


@app.post("/api/circuit/bundles/cleanup")
def bundle_cleanup(body: BundleCleanupBody) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("版本冲突", 409, {"code": "version_conflict",
                                    "current_version": proj.version})
    ids = list(dict.fromkeys(body.bundle_ids))
    if not ids:
        raise _bad("bundle_ids 不能为空；先调用 orphans 查看候选", 422)
    missing = [x for x in ids if not proj.doc.bundle(x)]
    if missing:
        raise _bad("bundle 不存在", 404, {"missing": missing})
    ops = [{"op": "delete_bundle", "bundle_id": x} for x in ids]
    try:
        applied = apply_ops(proj.doc, ops, registry)
    except OpError as e:
        raise _bad(str(e), 422, {"code": "bundle_cleanup_failed"}) from None
    store.commit(applied.doc, author="human", summary="清理未连接线束",
                 ops=ops, project=proj)
    return {"status": "applied", "project_id": proj.id, "removed": ids,
            "version": proj.version}


@app.get("/api/reviews")
def list_reviews(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"reviews": [{"id": k, **v} for k, v in proj.pending_reviews.items()]}


class ReviewAction(BaseModel):
    approve: bool = True
    project_id: str | None = None


@app.post("/api/reviews/{rid}")
def review(rid: str, body: ReviewAction) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    r = proj.pending_reviews.get(rid)
    if not r:
        raise _bad("审阅请求不存在或已处理", 404)
    if not body.approve:
        proj.pending_reviews.pop(rid, None)
        return {"status": "rejected"}
    if r["base_version"] != proj.version or r["worktree_id"] != proj.active_worktree_id:
        proj.pending_reviews.pop(rid, None)
        raise _bad("电路已被改动，该待审修改已过期，请让 AI 重新提交", 409,
                   {"code": "version_conflict", "current_version": proj.version})
    try:
        applied = apply_ops(proj.doc, r["ops"], registry)
    except OpError as e:
        proj.pending_reviews.pop(rid, None)
        raise _bad(str(e), 422) from None
    diff = diff_docs(proj.doc, applied.doc)
    try:
        store.commit(applied.doc, author="human", summary=f"审阅通过：{diff['summary']}",
                     ops=r["ops"], project=proj, expected_version=r["base_version"])
    except VersionConflict as exc:
        raise _bad(str(exc), 409, {"code": "version_conflict"}) from None
    proj.pending_reviews.pop(rid, None)
    return {"status": "applied", "version": proj.version, "payload": _project_payload(proj)}


@app.post("/api/circuit/undo")
def undo(body: EditScope | None = None) -> dict[str, Any]:
    proj = _edit_project(body)
    try:
        store.undo(project=proj, expected_version=body.base_version if body else None)
    except VersionConflict as e:
        raise _bad(str(e), 409, {"code": "version_conflict"}) from None
    except ValueError as e:
        raise _bad(str(e)) from None
    return _project_payload(proj)


@app.post("/api/circuit/redo")
def redo(body: EditScope | None = None) -> dict[str, Any]:
    proj = _edit_project(body)
    try:
        store.redo(project=proj, expected_version=body.base_version if body else None)
    except VersionConflict as e:
        raise _bad(str(e), 409, {"code": "version_conflict"}) from None
    except ValueError as e:
        raise _bad(str(e)) from None
    return _project_payload(proj)


@app.post("/api/circuit/restore/{version}")
def restore(version: int, body: EditScope | None = None) -> dict[str, Any]:
    proj = _edit_project(body)
    try:
        store.restore(version, project=proj, expected_version=body.base_version if body else None)
    except VersionConflict as e:
        raise _bad(str(e), 409, {"code": "version_conflict"}) from None
    except FileNotFoundError as e:
        raise _bad(str(e), 404) from None
    return _project_payload(proj)


@app.get("/api/circuit/history")
def history(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"history": [
        {"version": r.version, "ts": r.ts, "author": r.author,
         "summary": r.summary, "ops": r.ops, "hash": r.hash}
        for r in reversed(proj.history)
    ]}


def _doc_at(proj, version: int) -> CircuitDoc:
    f = proj.path / "revisions" / f"{version:06d}.json"
    if not f.exists():
        raise _bad(f"版本 {version} 的快照不存在", 404)
    return CircuitDoc.model_validate_json(f.read_text(encoding="utf-8"))


@app.get("/api/circuit/diff")
def circuit_diff(from_version: int = Query(...), to_version: int | None = None,
                 project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    a = _doc_at(proj, from_version)
    b = proj.doc if to_version is None else _doc_at(proj, to_version)
    d = diff_docs(a, b)
    d["from_version"] = from_version
    d["to_version"] = proj.version if to_version is None else to_version
    return d


# ---------------------------------------------------------------------------
# 网表 / 仿真
# ---------------------------------------------------------------------------

@app.get("/api/netlist")
def netlist(corner: str | None = None, analysis: str | None = None,
            project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    st = proj.doc.sim.model_copy(deep=True)
    if corner:
        st.corner = corner
    if analysis in ("op", "tran", "ac", "dc", "noise", "xf"):
        st.analysis = analysis  # type: ignore[assignment]
    deck = build_deck(proj.doc, registry, st)
    if deck.valid:
        proj.write_netlist(deck.text)
    return {"text": deck.text, "body": deck.body, "errors": deck.errors,
            "warnings": deck.warnings, "vectors": deck.vectors,
            "valid": deck.valid, "corner": st.corner,
            "files": {"netlist": str(proj.netlist_file), "sim": str(proj.sim_file)}}


# ---------------------------------------------------------------------------
# 工程文件 / 仿真操作文件 / CSV 结果
# ---------------------------------------------------------------------------

class SimSetupBody(BaseModel):
    settings: dict[str, Any]
    author: Literal["human", "ai"] = "human"
    ai_name: str = ""
    note: str = "保存仿真设置"


@app.get("/api/sim/setup")
def get_sim_setup() -> dict[str, Any]:
    proj = store.require()
    return {"format": "ic_plato.sim/1", "path": str(proj.sim_file),
            "settings": proj.doc.sim.model_dump(mode="json"),
            "probes": [p.model_dump(mode="json") for p in proj.doc.probes],
            "exists": proj.sim_file.exists()}


@app.put("/api/sim/setup")
def put_sim_setup(body: SimSetupBody) -> dict[str, Any]:
    proj = store.require()
    try:
        applied = apply_ops(proj.doc, [{"op": "set_sim", "sim": body.settings}], registry)
    except OpError as e:
        raise _bad(str(e), 422, {"code": "invalid_sim_settings"}) from None
    store.commit(applied.doc, author=body.author, summary=body.note,
                 ops=[{"op": "set_sim", "sim": body.settings}])
    try:
        deck = build_deck(applied.doc, registry)
        if deck.valid:
            proj.write_netlist(deck.text)
    except Exception:  # noqa: BLE001
        pass
    if body.author == "ai":
        _ai_say(body.ai_name or "AI", "已修改仿真设置", "done")
    return {"ok": True, "version": proj.version,
            "settings": proj.doc.sim.model_dump(mode="json"),
            "path": str(proj.sim_file)}


@app.get("/api/project/files")
def project_files() -> dict[str, Any]:
    proj = store.require()
    items = []
    for f in sorted(proj.path.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(proj.path).as_posix()
        if rel.startswith("revisions/") or rel.startswith("runs/"):
            continue
        items.append({"path": rel, "size": f.stat().st_size,
                      "modified": f.stat().st_mtime})
    return {"project": proj.id, "root": str(proj.path), "files": items}


@app.get("/api/results")
def list_results(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"project_id": proj.id, "results": results.list_results(proj, sim),
            "runs": sim.list_runs(proj)}


@app.get("/api/results/{run_id}/csv")
def result_csv(run_id: str):
    proj = store.require()
    f = proj.results_dir / f"{run_id}.csv"
    if not f.exists():
        raise _bad("CSV 结果不存在", 404)
    return FileResponse(str(f), media_type="text/csv", filename=f"{run_id}.csv")


class ImportResultBody(BaseModel):
    path: str


@app.post("/api/results/import")
def import_result(body: ImportResultBody) -> dict[str, Any]:
    path = Path(body.path)
    if not path.exists():
        raise _bad("结果文件不存在", 404)
    return {"result": sim.load_csv(path)}


@app.get("/api/results/{result_id}")
def get_result(result_id: str, project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    res = _result_or_404(proj, result_id)
    return {"project_id": proj.id, "result_id": result_id, "result": res}


class RegisterResultBody(BaseModel):
    project_id: str | None = None
    result_id: str | None = None
    source_run_id: str | None = None
    csv_path: str | None = None
    expr: str | None = None
    signal: str | None = None
    label: str | None = None
    values: list[float] | None = None
    scale: list[float] | None = None
    source_expr: str | None = None
    kind: str = "voltage"
    unit: str = "V"
    params: dict[str, Any] = Field(default_factory=dict)
    process: dict[str, Any] = Field(default_factory=dict)
    plots: list[dict[str, Any]] = Field(default_factory=list)
    electrical_hash: str | None = None
    base_version: int | None = None


@app.post("/api/results/register")
def register_result(body: RegisterResultBody) -> dict[str, Any]:
    """注册原生派生波形/外部 CSV；返回稳定 result_id，重启后仍存在。"""
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("工程版本不一致", 409, {"code": "version_conflict",
                                          "current_version": proj.version})
    try:
        res = results.register_derived(proj, sim, body.model_dump())
    except ValueError as e:
        raise _bad(str(e), 422) from None
    return {"project_id": proj.id, "result_id": res["result_id"],
            "result": {k: res.get(k) for k in (
                "result_id", "kind", "analysis", "source_run_id",
                "electrical_hash", "params", "process", "plots", "unit", "csv")}}


@app.get("/api/results/{result_id}/eye")
def result_eye(result_id: str, project_id: str | None = None,
               signal: str | None = None, ui: str | None = None,
               bit_rate: float | None = None, fixed_phase_ui: float = 0.0,
               offset: str | None = None, start: str | None = None,
               stop: str | None = None, exclude_start: str | None = None,
               reference_pattern: str | None = "PRBS7",
               reference: bool = False, reference_index: int = 0,
               valid_bits: int = 127, sample_phase_ui: float = 0.0,
               polarity: int = 1, reference_align: bool = False,
               threshold: float | None = None,
               phases: int = 64, include_traces: bool = False,
               trace_count: int = 40) -> dict[str, Any]:
    """眼图指标：eye_height / swing / matched_bits / best phase。"""
    proj = _project_scoped(project_id)
    res = _result_or_404(proj, result_id)
    res, series = results.prepare_for_show(proj, sim, result_id, signal)
    try:
        rp = res.get("params") or {}
        u = _num_param(ui, None)
        if u is None and bit_rate:
            u = 1.0 / float(bit_rate)
        if u is None:
            u = _num_param(rp.get("ui"), None)
        if start is None:
            start = rp.get("start")
        if stop is None:
            stop = rp.get("stop")
        if reference:
            m = postproc.reference_eye_metrics(
                res.get("scale") or [], series.get("values") or [], ui=u,
                bit_rate=bit_rate, reference_index=reference_index,
                valid_bits=valid_bits, sample_phase_ui=sample_phase_ui,
                polarity=polarity, threshold=threshold,
                start=_num_param(start, None), stop=_num_param(stop, None),
                reference_pattern=reference_pattern,
                reference_align=reference_align, phases=phases)
        else:
            m = postproc.eye_metrics(
                res.get("scale") or [], series.get("values") or [], ui=u,
                bit_rate=bit_rate, fixed_phase_ui=fixed_phase_ui,
                offset=_num_param(offset, 0.0) or 0.0,
                start=_num_param(start, None), stop=_num_param(stop, None),
                exclude_start=_num_param(exclude_start, None),
                reference_pattern=reference_pattern, phases=phases)
    except ValueError as e:
        raise _bad(str(e), 422) from None
    out: dict[str, Any] = {"project_id": proj.id, "result_id": result_id,
                           "signal": series.get("expr"),
                           "label": series.get("label"), "metrics": m}
    if include_traces:
        # 只回传折叠后的短轨迹，绝不默认把整条 12 ns 波形塞给调用方。
        traces = postproc.eye(res.get("scale") or [], series.get("values") or [],
                              m["ui"], m["fixed"]["phase_ui"] * m["ui"],
                              max(1, min(200, trace_count)),
                              start=m.get("start"), stop=m.get("stop"))
        out["eye"] = {"flags": {"period": m["ui"], "offset": 0.0},
                      "traces": traces["traces"][:trace_count],
                      "levels": traces["levels"]}
    return out


@app.get("/api/results/{result_id}/window")
def result_window(result_id: str, project_id: str | None = None,
                  signal: str | None = None, start: str | None = None,
                  stop: str | None = None, max_points: int = 4000) -> dict[str, Any]:
    """只取指定时间窗口的降采样波形，避免常规检查搬回整条 12 ns JSON。"""
    proj = _project_scoped(project_id)
    res, ser = results.prepare_for_show(proj, sim, result_id, signal)
    t = res.get("scale") or []
    v = ser.get("values") or []
    lo = _num_param(start, t[0] if t else 0.0) or 0.0
    hi = _num_param(stop, t[-1] if t else 0.0) or 0.0
    pts = [(x, y) for x, y in zip(t, v) if lo <= x <= hi]
    step = max(1, len(pts) // max(10, min(20000, max_points)))
    pts = pts[::step]
    return {"project_id": proj.id, "result_id": result_id,
            "signal": ser.get("expr"), "start": lo, "stop": hi,
            "n": len(pts), "downsample": step,
            "t": [p[0] for p in pts], "v": [p[1] for p in pts],
            "unit": ser.get("unit") or "V"}


@app.get("/api/results/{result_id}/eye.png")
def result_eye_png(result_id: str, project_id: str | None = None,
                   signal: str | None = None, ui: str | None = None,
                   bit_rate: float | None = None,
                   fixed_phase_ui: float = 0.0,
                   start: str | None = None, stop: str | None = None,
                   include_axes: bool = True):
    proj = _project_scoped(project_id)
    res, series = results.prepare_for_show(proj, sim, result_id, signal)
    u = _num_param(ui, None) or (1.0 / float(bit_rate) if bit_rate else 1e-9)
    eye = postproc.eye(res.get("scale") or [], series.get("values") or [],
                       u, fixed_phase_ui * u, 120,
                       start=_num_param(start, None), stop=_num_param(stop, None))
    from .plotpng import eye_png
    target = proj.results_dir / f"{result_id}_eye.png"
    eye_png(eye["traces"], eye["levels"], target,
            title=f"{result_id} / {series.get('label') or series.get('expr')}")
    return FileResponse(str(target), media_type="image/png",
                        filename=f"{result_id}_eye.png")


class ChannelBody(BaseModel):
    project_id: str | None = None
    source_run_id: str
    csv_path: str | None = None
    touchstone_path: str | None = None
    result_id: str | None = None
    expr: str = "pad_diff"
    input_ports: list[int] = Field(default_factory=lambda: [1, 3])
    output_ports: list[int] = Field(default_factory=lambda: [2, 4])
    remove_delay: bool = False
    bit_rate: float = 28e9
    start_bits: int = 120
    bits: int = 127
    label: str | None = None
    plots: list[dict[str, Any]] = Field(default_factory=list)


@app.post("/api/channel/sdd21")
def channel_sdd21(body: ChannelBody) -> dict[str, Any]:
    """Touchstone 匹配 Sdd21 单向后处理，生成可注册的派生波形。"""
    proj = _project_scoped(body.project_id)
    if len(body.input_ports) != 2 or len(body.output_ports) != 2:
        raise _bad("input_ports/output_ports 必须各给两个端口号", 422)
    if any(not (1 <= int(p) <= 4) for p in body.input_ports + body.output_ports):
        raise _bad("4 端口 Touchstone 的端口号必须在 1..4", 422)
    source = sim.result_for(proj, body.source_run_id)
    if not source:
        raise _bad("source_run_id 不存在", 404)
    sdd_file = body.csv_path or body.touchstone_path
    if not sdd_file:
        raise _bad("需要 csv_path 指向 .s4p/.s2p Touchstone 文件", 422)
    try:
        s4 = channel.parse_touchstone(sdd_file)
        ser = next((s for s in source.get("series") or []
                    if s.get("expr") == body.expr or s.get("label") == body.expr), None)
        if not ser:
            raise ValueError(f"源结果里没有 {body.expr}")
        out = channel.apply_channel(source.get("scale") or [], ser.get("values") or [],
                                    s4, in_pair=tuple(body.input_ports[:2]),
                                    out_pair=tuple(body.output_ports[:2]),
                                    remove_delay=body.remove_delay)
        # 数字链路有启动/建立段；默认取稳定后的 127 个 UI 做眼图，
        # 而不是把前 100 bit 的建立过程混进眼高。
        ui = 1.0 / float(body.bit_rate) if body.bit_rate else 1e-9
        lo = max(0, int(body.start_bits)) * ui
        hi = lo + max(8, int(body.bits)) * ui
        pairs = [(t, v) for t, v in zip(out["scale"], out["values"]) if lo <= t <= hi]
        scale = [p[0] for p in pairs]
        values = [p[1] for p in pairs]
        if not scale:
            raise ValueError("start_bits/bits 超出信道输出时间范围")
        res = results.register_derived(proj, sim, {
            "source_run_id": body.source_run_id,
            "values": values, "scale": scale, "expr": "rx_diff",
            "label": body.label or f"{body.expr} → Sdd21 ({Path(sdd_file).name})",
            "kind": "voltage", "unit": "V",
            "params": {"input_ports": body.input_ports,
                       "output_ports": body.output_ports,
                       "remove_delay": body.remove_delay,
                       "touchstone": str(sdd_file),
                       "touchstone_hash": s4["hash"],
                       "delay_s": out["delay"],
                       "ui": ui, "start": lo, "stop": hi,
                       "start_bits": body.start_bits, "bits": body.bits,
                       "method": out["method"],
                       "note": out["note"]},
            "process": {"kind": "sdd21", "delay_s": out["delay"],
                        "file_hash": s4["hash"]},
            "plots": body.plots or [{"kind": "eye", "y": ["rx_diff"]}],
            "result_id": body.result_id,
        })
    except ValueError as e:
        raise _bad(str(e), 422) from None
    return {"project_id": proj.id, "result_id": res["result_id"],
            "result": {k: res.get(k) for k in ("result_id", "kind", "analysis",
                                               "source_run_id", "params", "process", "csv")},
            "channel": {"file_hash": s4["hash"], "delay_s": out["delay"],
                        "method": out["method"], "note": out["note"],
                        "input_ports": body.input_ports, "output_ports": body.output_ports}}


class ShowBody(BaseModel):
    project_id: str | None = None
    result_id: str
    signal: str | None = None
    base_version: int | None = None
    electrical_hash: str | None = None
    view: Literal["eye", "waveform", "analysis"] = "eye"
    params: dict[str, Any] = Field(default_factory=dict)
    wait: bool = False
    timeout_s: float = 30.0


@app.post("/api/ui/show")
def ui_show(body: ShowBody) -> dict[str, Any]:
    """请求桌面 Qt 主线程打开结果视图；异步返回 view_id，可查询 shown/failed。"""
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("工程版本不一致", 409, {"code": "version_conflict",
                                          "current_version": proj.version})
    # custom_sim.plots 接入：未显式给 signal 时，优先取脚本里第一个 eye 图指定的 y。
    probe_res = results.get_result(proj, sim, body.result_id)
    if not body.signal and probe_res:
        for pl in probe_res.get("plots") or []:
            if str(pl.get("kind")) == "eye" and (pl.get("y") or []):
                body.signal = str(pl["y"][0])
                break
    res, series = results.prepare_for_show(proj, sim, body.result_id, body.signal)
    if body.electrical_hash and res.get("electrical_hash") and body.electrical_hash != res.get("electrical_hash"):
        raise _bad("结果电气哈希与请求不一致", 409, {"code": "stale_result"})
    if UI_HANDLER is None:
        raise _bad("桌面 UI 未连接：请从桌面版启动，或只用 /api/results/{id}/eye 取数据",
                   409, {"code": "desktop_not_attached"})
    vid = "view_" + os.urandom(6).hex()
    payload = {"view_id": vid, "project_id": proj.id, "result_id": body.result_id,
               "signal": series.get("expr"), "view": body.view,
               "params": body.params, "result_meta": {
                   "analysis": res.get("analysis"),
                   "electrical_hash": res.get("electrical_hash")}}
    UI_VIEWS[vid] = {"view_id": vid, "status": "queued", "request": {
        "project_id": proj.id, "result_id": body.result_id,
        "signal": series.get("expr"), "view": body.view, "params": body.params},
        "created": time.time()}

    def worker():
        try:
            out = UI_HANDLER(payload)
            UI_VIEWS[vid].update({"status": "shown", "shown": out,
                                  "finished": time.time()})
        except Exception as e:  # noqa: BLE001
            UI_VIEWS[vid].update({"status": "failed", "error": f"{type(e).__name__}: {e}",
                                  "finished": time.time()})

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    if body.wait:
        th.join(timeout=max(1.0, min(120.0, body.timeout_s)))
    out = {"view_id": vid, "status": UI_VIEWS[vid]["status"], "request": payload,
           "poll": f"/api/ui/views/{vid}"}
    if UI_VIEWS[vid].get("shown"):
        out["shown"] = UI_VIEWS[vid]["shown"]
    return out


@app.get("/api/ui/views/{view_id}")
def ui_view(view_id: str) -> dict[str, Any]:
    if view_id not in UI_VIEWS:
        raise _bad("view_id 不存在", 404)
    return dict(UI_VIEWS[view_id])


class UICommandBody(BaseModel):
    project_id: str | None = None
    command: str
    args: dict[str, Any] = Field(default_factory=dict)
    wait: bool = True


@app.post("/api/ui/command")
def ui_command(body: UICommandBody) -> dict[str, Any]:
    """在桌面 Qt 主线程执行选择/视图/工具/撤销等 UI 命令。"""
    proj = _project_scoped(body.project_id)
    if UI_HANDLER is None:
        raise _bad("桌面 UI 未连接", 409, {"code": "desktop_not_attached"})
    vid = "cmd_" + os.urandom(6).hex()
    payload = {"command": body.command, "args": body.args,
               "project_id": proj.id, "view_id": vid}
    UI_VIEWS[vid] = {"view_id": vid, "status": "queued", "command": body.command,
                     "args": body.args, "created": time.time()}

    def worker():
        try:
            out = UI_HANDLER(payload)
            UI_VIEWS[vid].update({"status": "shown", "result": out,
                                  "finished": time.time()})
        except Exception as e:  # noqa: BLE001
            UI_VIEWS[vid].update({"status": "failed", "error": f"{type(e).__name__}: {e}",
                                  "finished": time.time()})

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    if body.wait:
        th.join(timeout=30)
    out = {"view_id": vid, "status": UI_VIEWS[vid]["status"],
           "project_id": proj.id, "poll": f"/api/ui/views/{vid}"}
    if UI_VIEWS[vid].get("result"):
        out["result"] = UI_VIEWS[vid]["result"]
    if UI_VIEWS[vid].get("error"):
        out["error"] = UI_VIEWS[vid]["error"]
    return out


@app.get("/api/ui/state")
def ui_state(project_id: str | None = None) -> dict[str, Any]:
    """查询桌面当前选择、工具、缩放；没有桌面时返回 409。"""
    return ui_command(UICommandBody(project_id=project_id, command="state", wait=True))



# ---------------------------------------------------------------------------
# 自定义仿真脚本：AI 写“分析 + 采集向量 + .meas + 绘图指令”，保存后可重复运行
# ---------------------------------------------------------------------------

class CustomSimBody(BaseModel):
    project_id: str | None = None
    script: dict[str, Any]
    base_version: int | None = None
    timeout_s: float = Field(default=300.0, gt=0, le=3600, allow_inf_nan=False)
    save: bool = True
    ai_name: str = ""


@app.get("/api/sim/scripts")
def sim_scripts() -> dict[str, Any]:
    return {"scripts": store.require().list_sim_scripts()}


@app.get("/api/sim/scripts/{name}")
def sim_script_get(name: str) -> dict[str, Any]:
    data = store.require().load_sim_script(name)
    if not data:
        raise _bad("仿真脚本不存在", 404)
    return {"script": data}


@app.put("/api/sim/scripts/{name}")
def sim_script_put(name: str, body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _bad("脚本必须是 JSON 对象", 422)
    path = store.require().save_sim_script(name, body)
    return {"ok": True, "name": path.stem, "path": str(path)}


@app.delete("/api/sim/scripts/{name}")
def sim_script_delete(name: str) -> dict[str, Any]:
    if not store.require().delete_sim_script(name):
        raise _bad("仿真脚本不存在", 404)
    return {"deleted": name}


def _custom_settings(proj, script: dict[str, Any]):
    st = proj.doc.sim.model_copy(deep=True)
    analysis = str(script.get("analysis") or st.analysis)
    if analysis in ("op", "tran", "ac", "dc", "noise", "xf"):
        st.analysis = analysis  # type: ignore[assignment]
    for key, value in (script.get("settings") or {}).items():
        if hasattr(st, key):
            setattr(st, key, value)
    vectors = script.get("vectors") or script.get("extra_vectors") or []
    st.extra_vectors = [dict(v) for v in vectors if isinstance(v, dict) and v.get("expr")]
    if script.get("measures") is not None:
        st.measures = [str(x) for x in script.get("measures") or []]
    if script.get("control") is not None:
        st.extra_control = [str(x) for x in script.get("control") or []]
    return st


@app.post("/api/ai/simulate/custom")
async def ai_simulate_custom(body: CustomSimBody) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("电路在请求期间被修改，请重新读取后再运行", 409,
                   {"code": "version_conflict", "current_version": proj.version})
    script = dict(body.script)
    name = str(script.get("name") or "custom")
    if body.save:
        proj.save_sim_script(name, script)
    st = _custom_settings(proj, script)
    try:
        run_id, run_dir, snapshot = sim.prepare(
            proj, st, author=("ai" if body.ai_name else "human"),
            timeout_s=body.timeout_s)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "netlist_invalid"}) from None
    asyncio.create_task(sim.execute(run_id, timeout=body.timeout_s))
    try:
        results.record_native_meta(proj, run_id, plots=script.get("plots") or [],
                                   script=name, analysis=st.analysis)
    except Exception:  # noqa: BLE001
        pass
    if body.ai_name:
        _ai_say(body.ai_name, f"已启动自定义仿真：{script.get('title') or name}", "running")
    return {"project_id": proj.id, "run_id": run_id, "result_id": run_id,
            "status": "queued", "snapshot": snapshot,
            "script": name, "plots": script.get("plots") or [],
            "dir": str(run_dir),
            "result": f"/api/sim/{run_id}/result?project_id={proj.id}"}


@app.post("/api/sim/scripts/{name}/run")
async def sim_script_run(name: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    proj = store.require()
    script = proj.load_sim_script(name)
    if not script:
        raise _bad("仿真脚本不存在", 404)
    body = body or {}
    if body.get("project_id"):
        proj = _project_scoped(str(body["project_id"]))
    if body.get("base_version") is not None and body["base_version"] != proj.version:
        raise _bad("电路在请求期间被修改", 409, {"code": "version_conflict"})
    st = _custom_settings(proj, script)
    run_id, run_dir, snapshot = sim.prepare(proj, st, author="ai",
                                            timeout_s=float(body.get("timeout_s", 300)))
    asyncio.create_task(sim.execute(run_id, timeout=float(body.get("timeout_s", 300))))
    try:
        results.record_native_meta(proj, run_id, plots=script.get("plots") or [],
                                   script=name, analysis=st.analysis)
    except Exception:  # noqa: BLE001
        pass
    return {"project_id": proj.id, "run_id": run_id, "result_id": run_id,
            "status": "queued", "script": name,
            "plots": script.get("plots") or [], "snapshot": snapshot,
            "dir": str(run_dir)}


class BatchBody(BaseModel):
    project_id: str | None = None
    analyses: list[str] = Field(default_factory=lambda: ["tran"])
    corners: list[str] = Field(default_factory=lambda: [""])
    settings: dict[str, Any] = Field(default_factory=dict)
    parallel: int = 4
    base_version: int | None = None
    timeout_s: float = Field(default=300.0, gt=0, le=3600, allow_inf_nan=False)


BATCHES: dict[str, dict[str, Any]] = {}


@app.post("/api/sim/batch")
async def sim_batch(body: BatchBody) -> dict[str, Any]:
    """批量分析×工艺角；复用 sim.prepare/execute，返回可查询的 batch_id。"""
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("工程版本不一致", 409, {"code": "version_conflict"})
    bid = "batch_" + os.urandom(5).hex()
    items: list[dict[str, Any]] = []
    for ana in body.analyses:
        for corner in body.corners:
            st = proj.doc.sim.model_copy(deep=True)
            st.analysis = ana  # type: ignore[assignment]
            st.corner = corner or None
            for k, v in (body.settings or {}).items():
                if hasattr(st, k):
                    setattr(st, k, v)
            try:
                rid, _d, _s = sim.prepare(proj, st, author="ai", timeout_s=body.timeout_s)
            except ValueError as e:
                items.append({"analysis": ana, "corner": corner, "status": "failed",
                              "error": str(e)})
                continue
            items.append({"analysis": ana, "corner": corner, "run_id": rid,
                          "status": "queued"})
    BATCHES[bid] = {"batch_id": bid, "project_id": proj.id, "items": items,
                    "status": "running", "created": time.time()}

    async def run_all():
        sem = asyncio.Semaphore(max(1, min(16, int(body.parallel))))
        async def one(it):
            if not it.get("run_id"):
                return
            async with sem:
                it["status"] = "running"
                await sim.execute(it["run_id"], timeout=body.timeout_s)
                info = sim.info_for(proj, it["run_id"]) or {}
                it["status"] = info.get("status", "failed")
                it["error"] = info.get("error", "")
        await asyncio.gather(*(one(it) for it in items))
        BATCHES[bid]["status"] = "done"

    asyncio.create_task(run_all())
    return {"batch_id": bid, "project_id": proj.id, "status": "running", "items": items,
            "poll": f"/api/sim/batch/{bid}"}


@app.get("/api/sim/batch/{batch_id}")
def sim_batch_status(batch_id: str) -> dict[str, Any]:
    b = BATCHES.get(batch_id)
    if not b:
        raise _bad("batch_id 不存在", 404)
    return dict(b)


class RunBody(BaseModel):
    project_id: str | None = None
    analysis: Literal["op", "tran", "ac", "dc", "noise", "xf"] | None = None
    settings: dict[str, Any] | None = None
    base_version: int | None = None
    timeout_s: float = Field(default=300.0, gt=0, le=3600, allow_inf_nan=False)
    ai_name: str = ""


@app.post("/api/sim/run")
async def sim_run(body: RunBody) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("电路在请求期间被修改，请刷新后再运行", 409,
                   {"code": "version_conflict", "current_version": proj.version})
    st = proj.doc.sim.model_copy(deep=True)
    if body.analysis:
        st.analysis = body.analysis  # type: ignore[assignment]
    for k, v in (body.settings or {}).items():
        if hasattr(st, k):
            setattr(st, k, v)
    try:
        run_id, run_dir, snapshot = sim.prepare(
            proj, st, author=("ai" if body.ai_name else "human"),
            timeout_s=body.timeout_s)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "netlist_invalid"}) from None
    if body.ai_name:
        _ai_say(body.ai_name, f"已启动仿真：{st.analysis}", "running")

    asyncio.create_task(sim.execute(run_id, timeout=body.timeout_s))
    return {"run_id": run_id, "status": "queued", "snapshot": snapshot,
            "dir": str(run_dir), "project_id": proj.id,
            "result_id": run_id}


@app.get("/api/sim/list")
def sim_list(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"project_id": proj.id, "runs": sim.list_runs(proj)}


@app.get("/api/sim/{run_id}")
def sim_status(run_id: str, project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    info = sim.info_for(proj, run_id)
    if not info:
        raise _bad("运行不存在", 404)
    return info


@app.post("/api/sim/{run_id}/cancel")
def sim_cancel(run_id: str) -> dict[str, Any]:
    ok = sim.cancel(run_id)
    return {"cancelled": ok, "info": sim.info(run_id)}


@app.get("/api/sim/{run_id}/result")
def sim_result(run_id: str, project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    r = sim.result_for(proj, run_id)
    if not r:
        raise _bad("结果不存在（仿真可能失败或尚未完成）", 404)
    return r


@app.get("/api/sim/{run_id}/log")
def sim_log(run_id: str, project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"log": sim.log_for(proj, run_id) if hasattr(sim, "log_for") else sim.log(run_id)}


@app.get("/api/sim/{run_id}/netlist")
def sim_netlist(run_id: str, project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    f = proj.runs_dir / run_id / "input.cir"
    if not f.exists():
        raise _bad("网表不存在", 404)
    return {"text": f.read_text(encoding="utf-8")}


# ---------------------------------------------------------------------------
# 权限策略
# ---------------------------------------------------------------------------

class PolicyBody(BaseModel):
    project_id: str | None = None
    param: Literal["auto", "review"] | None = None
    topology: Literal["auto", "review"] | None = None
    meta: Literal["auto", "review"] | None = None


@app.get("/api/ai/trust")
def ai_trust_get() -> dict[str, Any]:
    return {"trust_all": get_ai_trust(), "global": True}


class AiTrustBody(BaseModel):
    trust_all: bool


@app.put("/api/ai/trust")
def ai_trust_put(body: AiTrustBody) -> dict[str, Any]:
    return {"trust_all": set_ai_trust(body.trust_all), "global": True}


@app.get("/api/policy")
def get_policy(project_id: str | None = None) -> dict[str, Any]:
    return {"policy": _project_scoped(project_id).policy}


@app.put("/api/policy")
def put_policy(body: PolicyBody) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    for k in ("param", "topology", "meta"):
        v = getattr(body, k)
        if v:
            proj.policy[k] = v
    proj.save_doc()
    return {"policy": proj.policy}


# ---------------------------------------------------------------------------
# AI 接口（与界面同一套操作层，额外提供查询便捷入口）
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 模块封装：与界面「封装为模块」一一对应
# ---------------------------------------------------------------------------

class PackageModuleBody(BaseModel):
    project_id: str | None = None
    name: str
    device_ids: list[str]
    port_net_ids: list[str] = Field(default_factory=list)
    port_names: list[str] = Field(default_factory=list)
    note: str = ""
    author: Literal["human", "ai"] = "ai"
    ai_name: str = ""
    base_version: int | None = None
    overwrite: bool = False


@app.get("/api/modules")
def modules_list(include_subckt: bool = False) -> dict[str, Any]:
    mods = list_modules()
    if include_subckt:
        return {"modules": mods}
    return {"modules": [_module_summary(m) for m in mods]}


@app.post("/api/modules/package")
def modules_package(body: PackageModuleBody) -> dict[str, Any]:
    """把选中的器件封装成可复用 .subckt 模块（不删除原器件）。"""
    proj = _project_scoped(body.project_id)
    if body.base_version is not None and body.base_version != proj.version:
        raise _bad("电路在请求期间被修改，请重新读取后再封装", 409,
                   {"code": "version_conflict", "current_version": proj.version})
    view = build_view(proj.doc)
    device_ids = [d for d in body.device_ids if proj.doc.device(d)]
    if not device_ids:
        raise _bad("device_ids 为空或器件不存在", 422)
    port_ids = list(dict.fromkeys(body.port_net_ids))
    for name in body.port_names:
        net = next((n for n in view.nets
                    if n.name == name or n.spice_name == name), None)
        if net is None:
            raise _bad(f"找不到端口网络 {name}", 422)
        if net.id not in port_ids:
            port_ids.append(net.id)
    try:
        mod = package_module(proj.doc, body.name, device_ids, port_ids)
        mod["source_project_id"] = proj.id
        mod["source_worktree_id"] = proj.active_worktree_id
        mod["source_version"] = proj.version
        mod["source_hash"] = proj.doc.electrical_hash()
        mod["checked_version"] = proj.checked_version
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "package_failed"}) from None
    existing = load_module(mod["id"])
    if existing and not body.overwrite:
        raise _bad(
            f"模块 {mod['name']} 已存在。换一个版本名（如 {mod['name']}_v2），"
            "或确认覆盖传 overwrite=true。",
            409, {"code": "module_exists", "module_id": mod["id"]})
    path = save_module(mod)
    proj.log(body.author, f"封装模块 {mod['name']}（{len(mod['pins'])} 引脚）")
    if body.author == "ai":
        _ai_say(body.ai_name or "AI",
                f"已封装模块 {mod['name']}（{len(mod['pins'])} 个端口）", "done")
    return {
        "module": mod,
        "summary": _module_summary(mod),
        "path": str(path),
        "ports": [{"name": p["name"], "net_id": nid, "net": next(
            (n.name for n in view.nets if n.id == nid), None)}
            for p, nid in zip(mod["pins"], mod.get("port_net_ids", []))],
        "hint": "用 POST /api/ai/apply 的 op=add_block 放置该 module；block_module 填 module.id。",
    }


class RepackageBody(BaseModel):
    project_id: str | None = None
    module_id: str | None = None
    name: str
    device_ids: list[str]
    port_net_ids: list[str] = Field(default_factory=list)
    symbol_mode: str = "auto"          # auto | preserve
    confirm_pin_change: bool = False
    overwrite: bool = True


@app.post("/api/modules/repackage")
def modules_repackage(body: RepackageBody) -> dict[str, Any]:
    proj = _project_scoped(body.project_id)
    old = load_module(body.module_id) if body.module_id else None
    if old is None:
        old = next((m for m in list_modules() if m.get("name") == body.name), None)
    if old is None:
        raise _bad("旧模块不存在", 404)
    try:
        new = package_module(proj.doc, body.name, body.device_ids, body.port_net_ids)
        new["source_project_id"] = proj.id
        new["source_worktree_id"] = proj.active_worktree_id
        new["source_version"] = proj.version
        new["source_hash"] = proj.doc.electrical_hash()
        new["checked_version"] = proj.checked_version
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "repackage_failed"}) from None
    diff = repackage.preview(old, new)
    if not diff["same"] and not body.confirm_pin_change:
        raise _bad("封装引脚发生变化，需要确认", 409,
                   {"code": "pin_change_confirmation", "before": old.get("pins"),
                    "after": new.get("pins"), "diff": diff})
    path = save_module(new)
    result = repackage.apply_to_projects(store, str(old.get("id")), str(old.get("name")),
                                         new, body.symbol_mode)
    return {"module": _module_summary(new), "path": str(path), "diff": diff,
            "sync": result,
            "hint": "父工程引脚悬空会保留；请检查红色 net 后重新 check and save"}


@app.get("/api/modules/{mid}")
def modules_get(mid: str) -> dict[str, Any]:
    mod = load_module(mid)
    if not mod:
        raise _bad("模块不存在", 404)
    return {"module": mod}


@app.delete("/api/modules/{mid}")
def modules_delete(mid: str) -> dict[str, Any]:
    if not load_module(mid):
        raise _bad("模块不存在", 404)
    delete_module(mid)
    return {"deleted": mid,
            "warning": "已放置的模块实例仍保留其 block_subckt，不受影响；只是不能再新建实例。"}


@app.get("/api/ai/hierarchy")
def ai_hierarchy(project_id: str | None = None) -> dict[str, Any]:
    """先读层次，再读器件：顶层模块实例、端口网络、阵列、线束与扁平器件统计。"""
    proj = _project_scoped(project_id)
    view = build_view(proj.doc)
    return {
        "project": {"id": proj.id, "name": proj.name, "version": proj.version},
        "hierarchy": _hierarchy_payload(proj.doc, view),
        "diagnostics": [d.model_dump() for d in view.diagnostics if d.level == "error"],
    }


@app.get("/api/ai/circuit")
def ai_circuit(include_view: bool = True, include_hierarchy: bool = True,
               project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    payload: dict[str, Any] = {
        "project": {"id": proj.id, "name": proj.name, "version": proj.version},
        "doc": json.loads(proj.doc.model_dump_json()),
        "electrical_hash": proj.doc.electrical_hash(),
        "policy": proj.policy,
    }
    view = build_view(proj.doc)
    if include_view:
        payload["view"] = json.loads(view.model_dump_json())
    if include_hierarchy:
        payload["hierarchy"] = _hierarchy_payload(proj.doc, view)
    return payload


@app.get("/api/ai/query")
def ai_query(kind: Literal["device", "net", "devices", "nets", "diagnostics",
                          "pins", "hierarchy"],
             id: str | None = None, name: str | None = None,
             project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    view = build_view(proj.doc)
    if kind == "hierarchy":
        return {"hierarchy": _hierarchy_payload(proj.doc, view)}
    if kind == "devices":
        return {"devices": [
            {"id": d.id, "name": d.name, "type": d.type, "params": d.params,
             "model": d.model.model_dump() if d.model else None,
             "layout": d.layout.model_dump(),
             "pins": {p: view.pin_net.get(f"{d.id}:{p}") for p in d.pin_positions()}}
            for d in proj.doc.devices
        ]}
    if kind == "nets":
        return {"nets": [n.model_dump() for n in view.nets]}
    if kind == "diagnostics":
        return {"diagnostics": [d.model_dump() for d in view.diagnostics]}
    if kind == "pins":
        return {"pins": [
            {"device": d.name, "device_id": d.id, "pin": p, "x": xy[0], "y": xy[1],
             "net_id": view.pin_net.get(f"{d.id}:{p}")}
            for d in proj.doc.devices for p, xy in d.pin_positions().items()
        ]}
    if kind == "device":
        d = proj.doc.device(id) if id else proj.doc.device_by_name(name or "")
        if not d:
            raise _bad("器件不存在", 404)
        return {"device": json.loads(d.model_dump_json()),
                "pins": {p: view.pin_net.get(f"{d.id}:{p}") for p in d.pin_positions()}}
    if kind == "net":
        n = next((x for x in view.nets if x.id == id or x.name == name), None)
        if not n:
            raise _bad("网络不存在", 404)
        return {"net": n.model_dump()}
    raise _bad("未知查询类型")


@app.post("/api/ai/apply")
def ai_apply(body: ApplyBody) -> dict[str, Any]:
    body.author = "ai"
    return circuit_apply(body)


class AiHelloBody(BaseModel):
    name: str
    note: str = ""


class AiProgressBody(BaseModel):
    name: str = "AI"
    text: str
    kind: str = "info"


@app.post("/api/ai/hello")
def ai_hello(body: AiHelloBody) -> dict[str, Any]:
    """AI 进入接口时给自己起个名字，界面会显示在线名单。"""
    item = _ai_touch(body.name, body.note)
    _ai_say(body.name, f"已上线{('：' + body.note) if body.note else ''}", "hello")
    return {"ok": True, "name": item["name"], "online": _presence_payload()}


@app.post("/api/ai/progress")
def ai_progress(body: AiProgressBody) -> dict[str, Any]:
    """AI 用人类语言汇报当前步骤；界面只显示这句话，不显示原始命令。"""
    entry = _ai_say(body.name, body.text, body.kind)
    return {"ok": True, "entry": entry}


@app.get("/api/ai/presence")
def ai_presence() -> dict[str, Any]:
    return {"online": _presence_payload(), "feed": AI_FEED[-60:]}


def _presence_payload() -> list[dict[str, Any]]:
    now = time.time()
    out = []
    for item in AI_PRESENCE.values():
        age = now - float(item.get("last_seen", 0))
        out.append({**item, "age_s": round(age, 1), "online": age < 300})
    return sorted(out, key=lambda x: x["last_seen"], reverse=True)


@app.post("/api/ai/simulate")
async def ai_simulate(body: RunBody) -> dict[str, Any]:
    return await sim_run(body)


@app.get("/api/ai/results/{run_id}")
def ai_results(run_id: str, project_id: str | None = None) -> dict[str, Any]:
    return sim_result(run_id, project_id)


@app.get("/api/ai/diff")
def ai_diff(from_version: int = Query(...), to_version: int | None = None) -> dict[str, Any]:
    return circuit_diff(from_version, to_version)


@app.get("/api/ai/examples")
def ai_examples() -> dict[str, Any]:
    f = ROOT / "docs" / "ai_api_examples.md"
    return {"markdown": f.read_text(encoding="utf-8") if f.exists() else "",
            "endpoints": [
                "GET  /api/ai/circuit?include_hierarchy=true",
                "GET  /api/ai/hierarchy",
                "GET  /api/ai/query?kind=devices|nets|device|net|pins|diagnostics|hierarchy",
                "GET  /api/modules",
                "GET  /api/sim/scripts  | PUT/DELETE /api/sim/scripts/{name}",
                "POST /api/ai/simulate/custom  {script, base_version, save}",
                "POST /api/modules/package {name, device_ids, port_net_ids|port_names}",
                "POST /api/ai/apply  {base_version, ops, dry_run}",
                "POST /api/ai/simulate {analysis, settings, base_version}",
                "GET  /api/ai/results/{run_id}",
                "GET  /api/ai/diff?from_version=&to_version=",
            ]}


# ---------------------------------------------------------------------------
# AI 自服务帮助 + 结果后处理
# ---------------------------------------------------------------------------

@app.get("/api/ai/entry")
def ai_entry() -> dict[str, Any]:
    """给别的 AI 的接入说明（可直接复制）。"""
    from . import help as help_mod

    return help_mod.entry("http://127.0.0.1:8017")


@app.get("/api/actions")
def action_catalog() -> dict[str, Any]:
    """AI 的鼠标/键盘动作目录：ops、HTTP、桌面 UI 命令统一可发现。"""
    return actions.catalog()


class PamMeasureBody(BaseModel):
    project_id: str | None = None
    result_id: str | None = None
    signal: str | None = None
    mode: str = "PAM4"
    baud: float = 56e9
    levels: list[float] | None = None
    thresholds: list[float] | None = None
    reference_symbols: list[int] | None = None
    sample_phase_ui: float = 0.5
    start: float | None = None
    stop: float | None = None
    valid_symbols: int | None = None
    t: list[float] | None = None
    values: list[float] | None = None


@app.post("/api/measure/pam")
def measure_pam(body: PamMeasureBody) -> dict[str, Any]:
    """PAM3/PAM4 眼高/眼宽/RLM；不依赖具体 PAM 拓扑。"""
    t, v = body.t, body.values
    if body.result_id:
        proj = _project_scoped(body.project_id)
        res, ser = results.prepare_for_show(proj, sim, body.result_id, body.signal)
        t, v = res.get("scale") or [], ser.get("values") or []
    if not t or not v:
        raise _bad("需要 t/values，或 result_id+signal", 422)
    try:
        return pam.pam_metrics(t, v, mode=body.mode, baud=body.baud,
                               levels=body.levels, thresholds=body.thresholds,
                               reference_symbols=body.reference_symbols,
                               sample_phase_ui=body.sample_phase_ui,
                               start=body.start, stop=body.stop,
                               valid_symbols=body.valid_symbols)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "pam_measure_invalid"}) from None


class DacMeasureBody(BaseModel):
    codes: list[int]
    values: list[float]
    bits: int | None = None
    ideal_step: float | None = None
    method: str = "endpoint"


@app.post("/api/measure/dac")
def measure_dac(body: DacMeasureBody) -> dict[str, Any]:
    try:
        return dac.dac_static_metrics(body.codes, body.values, bits=body.bits,
                                      ideal_step=body.ideal_step, method=body.method)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "dac_measure_invalid"}) from None


class ClosedLoopBody(BaseModel):
    records: list[dict[str, Any]]


@app.post("/api/measure/dac/closed_loop")
def measure_dac_closed_loop(body: ClosedLoopBody) -> dict[str, Any]:
    try:
        return dac.closed_loop_metrics(body.records)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "dac_closed_loop_invalid"}) from None


class ImpedanceBody(BaseModel):
    voltages: list[float]
    currents: list[float]
    label: str = ""


@app.post("/api/measure/impedance")
def measure_impedance(body: ImpedanceBody) -> dict[str, Any]:
    try:
        return dac.impedance_metrics(body.voltages, body.currents, label=body.label)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "impedance_invalid"}) from None


class PlMeasureBody(BaseModel):
    project_id: str | None = None
    result_id: str | None = None
    t: list[float]
    freq: list[float]
    reference_freq: float
    lock_ppm: float = 100.0
    hold_s: float = 1e-6
    vctrl: list[float] | None = None
    vco: list[float] | None = None
    phase_error: list[float] | None = None
    vdd: list[float] | None = None
    idd: list[float] | None = None
    spur_span_hz: float = 100e6


@app.post("/api/measure/pll")
def measure_pll(body: PlMeasureBody) -> dict[str, Any]:
    """PLL 锁定/调谐/杂散/谐波；未锁定不返回锁定后指标。"""
    try:
        out = pll.transient_metrics(
            body.t, body.freq, reference_freq=body.reference_freq,
            lock_ppm=body.lock_ppm, hold_s=body.hold_s, vctrl=body.vctrl,
            vco=body.vco, phase_error=body.phase_error,
            vdd=body.vdd, idd=body.idd, spur_span_hz=body.spur_span_hz)
        return out
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "pll_measure_invalid"}) from None


class TuningBody(BaseModel):
    vctrl: list[float]
    freq: list[float]


@app.post("/api/measure/pll/tuning")
def measure_pll_tuning(body: TuningBody) -> dict[str, Any]:
    try:
        return pll.tuning_metrics(body.vctrl, body.freq)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "pll_tuning_invalid"}) from None


class PnoiseBody(BaseModel):
    offset_hz: list[float]
    dbc_hz: list[float]
    carrier_hz: float
    fmin: float
    fmax: float
    single_sideband: bool = True
    power_mw: float | None = None


@app.post("/api/measure/pnoise")
def measure_pnoise(body: PnoiseBody) -> dict[str, Any]:
    """外部 PSS/Pnoise 曲线积分；不是相噪求解器。"""
    try:
        return pnoise.pnoise_metrics(
            body.offset_hz, body.dbc_hz, carrier_hz=body.carrier_hz,
            fmin=body.fmin, fmax=body.fmax,
            single_sideband=body.single_sideband, power_mw=body.power_mw)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "pnoise_invalid"}) from None


@app.get("/api/capabilities")
def capability_matrix() -> dict[str, Any]:
    return capabilities.matrix()


@app.get("/api/recipes")
def recipe_list(project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    return {"project_id": proj.id, "recipes": recipes.list_recipes(proj)}


@app.get("/api/recipes/{name}")
def recipe_get(name: str, project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    r = recipes.load_recipe(proj, name)
    if not r:
        raise _bad("配方不存在", 404)
    return {"project_id": proj.id, "recipe": r}


@app.put("/api/recipes/{name}")
def recipe_put(name: str, body: dict[str, Any],
               project_id: str | None = None) -> dict[str, Any]:
    proj = _project_scoped(project_id)
    try:
        r = recipes.save_recipe(proj, name, body)
    except ValueError as e:
        raise _bad(str(e), 422) from None
    return {"project_id": proj.id, "recipe": r}


class RecipeRunBody(BaseModel):
    project_id: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)


@app.post("/api/recipes/{name}/run")
def recipe_run(name: str, body: RecipeRunBody | None = None) -> dict[str, Any]:
    body = body or RecipeRunBody()
    proj = _project_scoped(body.project_id)
    r = recipes.load_recipe(proj, name)
    if not r:
        raise _bad("配方不存在", 404)
    try:
        return recipes.run_recipe(proj, sim, r, body.overrides)
    except ValueError as e:
        raise _bad(str(e), 422, {"code": "recipe_invalid"}) from None


@app.get("/api/ai/projects/tree")
def ai_projects_tree(project_id: str | None = None) -> dict[str, Any]:
    try:
        return project_tree.build_tree(store, project_id, check=_deck_errors if project_id else None)
    except Exception as e:  # noqa: BLE001
        raise _bad(f"构建封装树失败：{e}", 422) from None


@app.get("/api/ai/help")
def ai_help(topic: str | None = None, q: str | None = None) -> dict[str, Any]:
    """分级接口说明：不带参数返回目录，topic 取细节，q 做关键词搜索。"""
    from . import help as help_mod

    if q:
        return help_mod.search(q, registry, app)
    if topic:
        return help_mod.topic(topic, registry, app)
    return help_mod.index(registry, app)


class ProcessBody(BaseModel):
    run_id: str
    expr: str
    kind: str
    params: dict[str, Any] = {}


@app.post("/api/ai/process")
def ai_process(body: ProcessBody) -> dict[str, Any]:
    """对某次仿真结果做后处理：眼图 / FFT / 统计 / 直方图。"""
    from . import postproc

    res = sim.result(body.run_id)
    if not res:
        raise _bad("结果不存在（可能仍在运行或已失败）", 404)
    series = next((s for s in res["series"] if s["expr"].lower() == body.expr.lower()), None)
    if series is None:
        raise _bad(f"结果里没有 {body.expr}", 404,
                   {"available": [s["expr"] for s in res["series"][:20]]})
    scale, vals = res["scale"], series["values"]
    from .units import parse_value

    def num(key: str, default: float) -> float:
        v = p.get(key, default)
        if isinstance(v, (int, float)):
            return float(v)
        try:
            return float(parse_value(str(v)))
        except Exception:  # noqa: BLE001
            return float(default)

    p = body.params or {}
    try:
        if body.kind == "eye":
            data = postproc.eye(scale, vals, num("period", 1e-9),
                                num("offset", 0.0), int(num("count", 120)))
        elif body.kind == "fft":
            data = postproc.fft(scale, vals, str(p.get("window", "hann")))
        elif body.kind == "stats":
            data = postproc.stats(scale, vals)
        elif body.kind == "hist":
            data = postproc.histogram(vals, int(p.get("bins", 40)))
        else:
            raise _bad(f"未知处理类型 {body.kind}（eye/fft/stats/hist）", 422)
    except ValueError as e:
        raise _bad(str(e), 422) from None
    return {"kind": body.kind, "expr": body.expr, "label": series["label"], "data": data}


# ---------------------------------------------------------------------------
# 受限 SPICE .subckt 导入（只在明确支持的语法上工作，不支持就报错）
# ---------------------------------------------------------------------------

class ImportBody(BaseModel):
    library_id: str
    subckt: str
    base_version: int
    port_labels: dict[str, str] | None = None
    dry_run: bool = False
    flatten_subckts: bool = True
    merge_parallel: bool = True
    hide_bulk_wires: bool = True
    label_global_nets: bool = True


class ImportNetlistBody(BaseModel):
    path: str
    base_version: int
    dry_run: bool = False
    project_name: str | None = None
    include_dirs: list[str] = []


@app.post("/api/import/netlist")
def import_netlist(body: ImportNetlistBody) -> dict[str, Any]:
    from .spice_deck import DeckImportError, parse_deck

    if body.base_version != 0:
        raise _bad("全新原始网表工程的 base_version 必须为 0", 409,
                   {"code": "version_conflict", "current_version": 0})
    project_name = body.project_name or f"TX_{Path(body.path).resolve().parent.name}_raw_import"
    existing = next((p for p in store.list() if p["name"].casefold() == project_name.casefold()), None)
    if existing:
        raise _bad(f"工程 {project_name} 已存在；为避免覆盖，请选择新工程名", 409,
                   {"code": "project_exists", "project_id": existing["id"],
                    "current_version": existing["version"]})

    try:
        parsed = parse_deck(body.path, project_name, registry, body.include_dirs)
    except DeckImportError as e:
        raise _bad(str(e), 422, {"code": "import_unsupported", "diagnostics": e.diagnostics}) from None
    except Exception as e:  # noqa: BLE001
        raise _bad(f"读取原始网表失败：{type(e).__name__}: {e}", 422,
                   {"code": "import_failed"}) from None

    if body.dry_run:
        return {"status": "dry_run", "project_name": project_name,
                "base_version": body.base_version, "active_project_unchanged": True,
                "source_path": parsed.source_path,
                "source_sha256": parsed.source_sha256, "source_lines": parsed.source_lines,
                "top_level_elements": parsed.top_level_elements,
                "expanded_elements": parsed.expanded_elements, "subckts": parsed.subckts,
                "x_instances": parsed.x_instances, "mutual_couplings": parsed.mutual_couplings,
                "includes": parsed.includes, "devices": len(parsed.doc.devices),
                "diagnostics": []}

    op = {"op": "import_raw_spice", "doc": parsed.doc.model_dump(mode="json", exclude_none=True)}
    try:
        applied = apply_ops(CircuitDoc(name=project_name), [op], registry)
    except (OpError, ValueError) as e:
        raise _bad(f"导入操作未能应用：{e}", 422, {"code": "import_apply_failed"}) from None

    target = store.create(project_name)
    if target.version != body.base_version:
        raise _bad(f"目标工程当前 v{target.version}，请求基于 v{body.base_version}", 409,
                   {"code": "version_conflict", "current_version": target.version})
    diff = diff_docs(target.doc, applied.doc)
    store.commit(applied.doc, author="human",
                 summary=f"原样导入 SPICE: {Path(parsed.source_path).name} ({parsed.expanded_elements} 对象)",
                 ops=[op])
    view = build_view(target.doc)
    return {"status": "applied", "version": target.version, "project": {
                "id": target.id, "name": target.name, "path": str(target.path)},
            "source_path": parsed.source_path, "source_sha256": parsed.source_sha256,
            "source_lines": parsed.source_lines, "top_level_elements": parsed.top_level_elements,
            "expanded_elements": parsed.expanded_elements, "subckts": parsed.subckts,
            "x_instances": parsed.x_instances, "mutual_couplings": parsed.mutual_couplings,
            "includes": parsed.includes, "devices": len(target.doc.devices),
            "diff": diff, "diagnostics": [d.model_dump() for d in view.diagnostics],
            "payload": _project_payload()}


@app.post("/api/import/subckt")
def import_subckt(body: ImportBody) -> dict[str, Any]:
    from .spice_import import ImportError_, build_ops, flatten

    proj = store.require()
    if body.base_version != proj.version:
        raise _bad(f"版本冲突：请求基于 v{body.base_version}，当前 v{proj.version}", 409,
                   {"code": "version_conflict", "current_version": proj.version})
    lib = registry.libs.get(body.library_id)
    if lib is None:
        raise _bad(f"库 {body.library_id} 未注册", 404)
    if lib.kind != "subckt":
        raise _bad(f"{lib.name} 里没有 .subckt 单元，不能作为导入源", 422)

    try:
        flat = flatten(
            registry, lib, body.subckt,
            port_map=dict(body.port_labels or {}),
            flatten_subckts=body.flatten_subckts,
            merge_parallel=body.merge_parallel,
        )
        ops, warns = build_ops(
            flat, registry, lib, body.port_labels,
            hide_bulk_wires=body.hide_bulk_wires,
            label_global_nets=body.label_global_nets,
        )
    except ImportError_ as e:
        raise _bad(str(e), 422, {"code": "import_unsupported"}) from None

    if body.dry_run:
        return {"status": "dry_run", "devices": len(flat.devices),
                "nets": len(flat.nets), "ops": len(ops), "warnings": warns,
                "notes": flat.notes, "ports": flat.ports}

    try:
        applied = apply_ops(proj.doc, ops, registry)
    except OpError as e:
        raise _bad(f"导入失败：{e}", 422) from None

    view = build_view(applied.doc)
    diff = diff_docs(proj.doc, applied.doc)
    store.commit(applied.doc, author="human",
                 summary=f"导入 {lib.name}/{body.subckt}（{len(flat.devices)} 器件）", ops=ops)
    return {
        "status": "applied", "version": proj.version,
        "devices": len(flat.devices), "nets": len(flat.nets),
        "warnings": warns, "notes": flat.notes, "ports": flat.ports,
        "diff": diff, "diagnostics": [d.model_dump() for d in view.diagnostics],
        "payload": _project_payload(),
    }


# ---------------------------------------------------------------------------
# 前端静态文件
# ---------------------------------------------------------------------------
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(FRONTEND_DIST.parents[1] / "assets" / "ic_plato.ico")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")
else:
    @app.get("/")
    def index_dev() -> JSONResponse:
        return JSONResponse({
            "message": "前端尚未构建。开发模式：cd frontend && npm run dev（代理到 8017）",
            "docs": "/docs",
        })
