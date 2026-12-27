"""工程持久化、版本、历史（撤销/重做）、Worktree 与 checked 状态。

重要：
- `circuit.json` 是当前 active Worktree 的镜像；
- 真正的 Worktree 完整副本在 `worktrees/<id>.json`；
- `project.json` 保存 worktrees 元数据和 active_worktree_id；
- `Project` 的 version/checked_* 代表 active Worktree；
- `Store.commit(..., project=...)` 才能做 project 作用域写，不能默认 active。

一个工程 = 一个目录：
  project.json      元信息（名称、创建时间、当前版本）
  circuit.json      权威电路文档
  history.jsonl     每次提交的审计记录（谁、什么时候、做了什么操作、前后哈希）
  revisions/xxxxxx.json  历史快照（支持撤销到任意点）
  runs/<run_id>/    仿真运行（不可变快照 + 网表 + 日志 + 数据）
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .model import CircuitDoc, CircuitView, Device, Label, Wire

MAX_REVISIONS = 200


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _safe_name(name: str) -> str:
    text = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(name or "").strip())
    return text.strip("_")[:64] or "script"


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class VersionConflict(ValueError):
    pass


@dataclass
class Revision:
    version: int
    ts: str
    author: str
    summary: str
    ops: list[dict[str, Any]]
    hash: str


@dataclass
class Project:
    id: str
    name: str
    path: Path
    doc: CircuitDoc
    version: int = 0
    created: str = field(default_factory=_now)
    modified: str = field(default_factory=_now)
    history: list[Revision] = field(default_factory=list)
    undo_stack: list[CircuitDoc] = field(default_factory=list)
    redo_stack: list[CircuitDoc] = field(default_factory=list)
    pending_reviews: dict[str, dict[str, Any]] = field(default_factory=dict)
    checked_version: int | None = None
    checked_hash: str = ""
    checked_at: str = ""
    check_errors: list[str] = field(default_factory=list)
    active_worktree_id: str = "main"
    worktrees: dict[str, dict[str, Any]] = field(default_factory=dict)
    policy: dict[str, str] = field(default_factory=lambda: {
        "param": "auto", "topology": "review", "meta": "auto",
    })

    # ---- 文件 ----
    @property
    def circuit_file(self) -> Path:
        return self.path / "circuit.json"

    @property
    def worktrees_dir(self) -> Path:
        return self.path / "worktrees"

    def worktree_file(self, wid: str) -> Path:
        return self.worktrees_dir / f"{_safe_name(wid)}.json"

    def active_worktree(self) -> dict[str, Any]:
        return self.worktrees.setdefault(self.active_worktree_id, {
            "id": self.active_worktree_id, "name": self.active_worktree_id,
            "version": self.version, "checked_version": self.checked_version,
            "checked_hash": self.checked_hash, "checked_at": self.checked_at,
            "check_errors": list(self.check_errors),
        })

    @property
    def meta_file(self) -> Path:
        return self.path / "project.json"

    @property
    def history_file(self) -> Path:
        return self.path / "history.jsonl"

    @property
    def runs_dir(self) -> Path:
        d = self.path / "runs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def sim_file(self) -> Path:
        return self.path / "sim.json"

    @property
    def netlist_file(self) -> Path:
        return self.path / "netlist.cir"

    @property
    def results_dir(self) -> Path:
        d = self.path / "results"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def scripts_dir(self) -> Path:
        d = self.path / "simulations"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def list_sim_scripts(self) -> list[dict[str, Any]]:
        out = []
        for f in sorted(self.scripts_dir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            out.append({"name": f.stem, "title": data.get("title") or f.stem,
                        "analysis": data.get("analysis"),
                        "vectors": len(data.get("vectors") or []),
                        "modified": f.stat().st_mtime})
        return out

    def save_sim_script(self, name: str, script: dict[str, Any]) -> Path:
        key = _safe_name(name)
        data = dict(script)
        data["format"] = "ic_plato.simscript/1"
        data["name"] = key
        target = self.scripts_dir / f"{key}.json"
        _atomic_write(target, json.dumps(data, indent=2, ensure_ascii=False))
        return target

    def load_sim_script(self, name: str) -> dict[str, Any] | None:
        f = self.scripts_dir / f"{_safe_name(name)}.json"
        if not f.exists():
            return None
        return json.loads(f.read_text(encoding="utf-8"))

    def delete_sim_script(self, name: str) -> bool:
        f = self.scripts_dir / f"{_safe_name(name)}.json"
        if f.exists():
            f.unlink()
            return True
        return False

    def save_doc(self) -> None:
        self.active_worktree()
        wt = self.worktrees[self.active_worktree_id]
        wt.update({"id": self.active_worktree_id,
                   "name": wt.get("name") or self.active_worktree_id,
                   "geometry_version": 1,
                   "version": self.version,
                   "checked_version": self.checked_version,
                   "checked_hash": self.checked_hash,
                   "checked_at": self.checked_at,
                   "check_errors": list(self.check_errors)})
        self.worktrees_dir.mkdir(exist_ok=True)
        _atomic_write(self.worktree_file(self.active_worktree_id),
                      self.doc.model_dump_json(indent=2))
        _atomic_write(self.circuit_file, self.doc.model_dump_json(indent=2))
        _atomic_write(self.meta_file, json.dumps({
            "id": self.id, "name": self.name, "version": self.version,
            "created": self.created, "modified": self.modified,
            "checked_version": self.checked_version,
            "checked_hash": self.checked_hash,
            "checked_at": self.checked_at,
            "check_errors": self.check_errors,
            "active_worktree_id": self.active_worktree_id,
            "worktrees": self.worktrees,
            "policy": self.policy,
        }, indent=2, ensure_ascii=False))
        self.save_sim_setup()

    def save_sim_setup(self) -> None:
        """仿真操作文件：AI 可以直接写这个 JSON，也可以走 API。"""
        _atomic_write(self.sim_file, json.dumps({
            "format": "ic_plato.sim/1",
            "project": self.name,
            "version": self.version,
            "analysis": self.doc.sim.analysis,
            "settings": self.doc.sim.model_dump(mode="json"),
            "probes": [p.model_dump(mode="json") for p in self.doc.probes],
        }, indent=2, ensure_ascii=False))

    def write_netlist(self, text: str) -> None:
        if text:
            _atomic_write(self.netlist_file, text)

    def write_result_csv(self, run_id: str, result: dict[str, Any]) -> Path:
        """把一次仿真保存成可直接放进 Excel / Python 的数据点文件。"""
        import csv

        target = self.results_dir / f"{run_id}.csv"
        rows = max([len(result.get("scale") or [])]
                   + [len(s.get("values") or []) for s in result.get("series") or []])
        if rows == 0:
            rows = 1
        scale = result.get("scale") or list(range(rows))
        header = [("index" if result.get("mode") == "op" else "scale")]
        for series in result.get("series") or []:
            header.append(str(series.get("expr") or series.get("label") or "value"))
            if series.get("complex"):
                header.append(f"{series.get('expr') or 'value'}_phase")
        with target.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            for i in range(rows):
                row = [scale[i] if i < len(scale) else ""]
                for series in result.get("series") or []:
                    values = series.get("values") or []
                    row.append(values[i] if i < len(values) else "")
                    if series.get("complex"):
                        phase = series.get("phase") or []
                        row.append(phase[i] if i < len(phase) else "")
                writer.writerow(row)
        return target

    def log(self, author: str, summary: str) -> None:
        try:
            with (self.path / "project.log").open("a", encoding="utf-8") as f:
                f.write(f"{_now()} [{author}] {summary}\n")
        except OSError:
            pass

    def append_history(self, rev: Revision) -> None:
        self.history.append(rev)
        with self.history_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "version": rev.version, "ts": rev.ts, "author": rev.author,
                "summary": rev.summary, "ops": rev.ops, "hash": rev.hash,
            }, ensure_ascii=False) + "\n")
        revdir = self.path / "revisions"
        revdir.mkdir(exist_ok=True)
        _atomic_write(revdir / f"{rev.version:06d}.json", self.doc.model_dump_json())
        # 清理过老快照
        files = sorted(revdir.glob("*.json"))
        if len(files) > MAX_REVISIONS:
            for f in files[: len(files) - MAX_REVISIONS]:
                f.unlink(missing_ok=True)


class Store:
    def __init__(self, root: Path) -> None:
        self._edit_lock = threading.RLock()
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.projects: dict[str, Project] = {}
        self.active: Project | None = None
        from .project_catalog import ProjectCatalog
        self.catalog = ProjectCatalog(self.root, self.list, self._edit_lock)
        self._bootstrap_examples()

    # ---- 创建/打开 ----
    def create(self, name: str, *, group_id: str | None = None) -> Project:
        with self._edit_lock:
            return self._create(name, group_id)

    def _create(self, name: str, group_id: str | None) -> Project:
        if group_id is not None:
            self.catalog.check_destination(group_id)
        name = str(name or "").strip() or "untitled"
        low = name.lower()
        if any(str(p.get("name", "")).strip().lower() == low for p in self.list()):
            raise ValueError(f"工程名“{name}”已存在，请换一个名字")
        pid = "proj_" + uuid.uuid4().hex[:8]
        p = self.root / pid
        p.mkdir(parents=True, exist_ok=True)
        doc = CircuitDoc(name=name)
        proj = Project(id=pid, name=name, path=p, doc=doc, version=0)
        proj.save_doc()
        proj.append_history(Revision(0, _now(), "system", "创建工程", [], doc.content_hash()))
        if group_id is not None:
            self.catalog.update_circuit(pid, group_id=group_id)
        self.projects[pid] = proj
        self.active = proj
        return proj

    def delete(self, pid: str) -> None:
        with self._edit_lock:
            # Only remove a verified direct child representing this exact circuit.
            if not any(entry["id"] == pid for entry in self.list()) or Path(pid).name != pid:
                raise FileNotFoundError(pid)
            path = self.root / pid
            if path.resolve() != self.root.resolve() / pid or not (path / "project.json").is_file():
                raise FileNotFoundError(pid)
            shutil.rmtree(path)
            self.projects.pop(pid, None)
            self.catalog.remove_circuit(pid)
            if self.active and self.active.id == pid:
                self.active = None
                self.open_latest()

    def open_latest(self) -> Project:
        visible = [c for p in self.catalog.tree() for c in p["circuits"]]
        if visible:
            return self.open(max(visible, key=lambda c: c["modified"])["id"])
        names = {p["name"].strip().lower() for p in self.list()}
        name, suffix = "untitled", 1
        while name in names:
            name = f"untitled_{suffix}"
            suffix += 1
        return self.create(name)

    # ------------------------------------------------------------------
    # Worktree 迁移与切换
    # - 旧工程没有 worktrees 元数据时，自动建 main；
    # - 读 project_for 时只加载 active 的完整副本；
    # - 旧格式兼容只作用于内存；保存时才写工作树并标记当前几何格式。
    # ------------------------------------------------------------------
    @staticmethod
    def _init_worktrees(proj: Project, meta: dict[str, Any], fallback_doc: CircuitDoc) -> None:
        data = meta.get("worktrees") or {}
        if data:
            proj.worktrees = {str(k): dict(v) for k, v in data.items()}
            wid = str(meta.get("active_worktree_id") or next(iter(proj.worktrees)))
            if wid not in proj.worktrees:
                wid = next(iter(proj.worktrees))
            proj.active_worktree_id = wid
            wf = proj.worktree_file(wid)
            if wf.exists():
                try:
                    proj.doc = CircuitDoc.model_validate_json(wf.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    proj.doc = fallback_doc
            wt = proj.worktrees[wid]
            proj.version = int(wt.get("version", meta.get("version", 0)))
            proj.checked_version = wt.get("checked_version")
            proj.checked_hash = wt.get("checked_hash", "")
            proj.checked_at = wt.get("checked_at", "")
            proj.check_errors = list(wt.get("check_errors") or [])
            return
        # 旧工程在内存中获得 main，首次显式保存时再写入工作树。
        proj.active_worktree_id = "main"
        proj.worktrees = {"main": {
            "id": "main", "name": "main", "version": proj.version,
            "checked_version": proj.checked_version,
            "checked_hash": proj.checked_hash,
            "checked_at": proj.checked_at,
            "check_errors": list(proj.check_errors),
            "created": proj.created,
        }}

    def project_for(self, pid: str) -> Project:
        """显式按 id 取工程，不切换 active；供 API 的 project_id 参数使用。"""
        if pid in self.projects:
            return self.projects[pid]
        p = self.root / pid
        if not p.exists():
            raise FileNotFoundError(pid)
        meta = json.loads((p / "project.json").read_text(encoding="utf-8"))
        doc = CircuitDoc.model_validate_json((p / "circuit.json").read_text(encoding="utf-8"))
        proj = Project(
            id=meta["id"], name=meta.get("name", doc.name), path=p, doc=doc,
            version=int(meta.get("version", 0)),
            created=meta.get("created", _now()), modified=meta.get("modified", _now()),
        )
        proj.policy.update(meta.get("policy") or {})
        proj.checked_version = meta.get("checked_version")
        proj.checked_hash = meta.get("checked_hash", "")
        proj.checked_at = meta.get("checked_at", "")
        proj.check_errors = list(meta.get("check_errors") or [])
        self._init_worktrees(proj, meta, doc)
        self._load_legacy_geometry(proj)
        hf = p / "history.jsonl"
        if hf.exists():
            for line in hf.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    proj.history.append(Revision(
                        r["version"], r["ts"], r.get("author", "?"),
                        r.get("summary", ""), r.get("ops", []), r.get("hash", ""),
                    ))
        self.projects[pid] = proj
        return proj

    @staticmethod
    def _load_legacy_geometry(proj: Project) -> None:
        if proj.active_worktree().get("geometry_version", 0) >= 1:
            return
        from .ops import _orthogonalize_wire
        _migrate_mos_pins(proj.doc)
        for w in proj.doc.wires:
            if any(abs(a[0] - b[0]) > 0.5 and abs(a[1] - b[1]) > 0.5
                   for a, b in zip(w.points, w.points[1:])):
                _orthogonalize_wire(w)

    def open(self, pid: str) -> Project:
        proj = self.project_for(pid)
        self.active = proj
        return proj

    # Worktree 对外 API 的数据源；active 只标一个，版本/checked 随 active 改变。
    def list_worktrees(self, pid: str) -> list[dict[str, Any]]:
        proj = self.project_for(pid)
        out = []
        for wid, wt in proj.worktrees.items():
            out.append({**wt, "id": wid, "active": wid == proj.active_worktree_id,
                        "file": str(proj.worktree_file(wid))})
        return sorted(out, key=lambda x: (not x.get("active"), str(x.get("name", ""))))

    def create_worktree(self, pid: str, name: str) -> dict[str, Any]:
        proj = self.project_for(pid)
        wid = _safe_name(name or "worktree")
        if wid in proj.worktrees:
            raise ValueError(f"Worktree {wid} 已存在")
        proj.save_doc()
        wt = {"id": wid, "name": name or wid, "version": proj.version, "geometry_version": 1,
              "checked_version": proj.checked_version,
              "checked_hash": proj.checked_hash, "checked_at": proj.checked_at,
              "check_errors": list(proj.check_errors), "created": _now()}
        proj.worktrees[wid] = wt
        proj.worktree_file(wid).write_text(proj.doc.model_dump_json(indent=2),
                                           encoding="utf-8")
        proj.save_doc()
        return wt

    # 引脚差异是“切换版本就像一次器件更新”的检查点。
    # 注意：当前只能比较已经带 source_worktree_id 的封装模块。
    def worktree_pin_diff(self, pid: str, wid: str) -> dict[str, Any] | None:
        """如果项目已封装成模块，比较 active/target worktree 对应模块的引脚集。"""
        from .modules import list_modules
        proj = self.project_for(pid)
        wid = _safe_name(wid)
        mods = [m for m in list_modules() if str(m.get("source_project_id")) == str(pid)]
        old = next((m for m in mods
                    if m.get("source_worktree_id") == proj.active_worktree_id), None)
        new = next((m for m in mods if m.get("source_worktree_id") == wid), None)
        if not old or not new:
            return None
        a = {str(p.get("name")): p for p in old.get("pins") or []}
        b = {str(p.get("name")): p for p in new.get("pins") or []}
        added, removed = sorted(set(b) - set(a)), sorted(set(a) - set(b))
        moved = sorted(n for n in set(a) & set(b)
                       if (float(a[n].get("x", 0)), float(a[n].get("y", 0)),
                           a[n].get("side", "left")) !=
                          (float(b[n].get("x", 0)), float(b[n].get("y", 0)),
                           b[n].get("side", "left")))
        if not added and not removed and not moved:
            return None
        return {"old_module": old.get("name"), "new_module": new.get("name"),
                "added": added, "removed": removed, "moved": moved,
                "before": old.get("pins"), "after": new.get("pins")}

    def switch_worktree(self, pid: str, wid: str, *, force: bool = False) -> Project:
        with self._edit_lock:
            return self._switch_worktree(pid, wid, force)

    def _switch_worktree(self, pid: str, wid: str, force: bool) -> Project:
        proj = self.project_for(pid)
        wid = _safe_name(wid)
        if wid not in proj.worktrees:
            raise ValueError(f"Worktree {wid} 不存在")
        if wid == proj.active_worktree_id:
            return proj
        diff = self.worktree_pin_diff(pid, wid)
        if diff and not force:
            raise ValueError("引脚发生变化，需要确认后再切换：" + str(diff))
        proj.save_doc()
        target = proj.worktree_file(wid)
        if not target.exists():
            raise ValueError(f"Worktree 文件缺失：{target}")
        proj.doc = CircuitDoc.model_validate_json(target.read_text(encoding="utf-8"))
        proj.active_worktree_id = wid
        self._load_legacy_geometry(proj)
        proj.undo_stack.clear()
        proj.redo_stack.clear()
        wt = proj.worktrees[wid]
        proj.version = self._next_version(proj)
        # A checked copy stays checked; the switch itself gets a new project revision.
        proj.checked_version = proj.version if wt.get("checked_version") == wt.get("version") else wt.get("checked_version")
        proj.checked_hash = wt.get("checked_hash", "")
        proj.checked_at = wt.get("checked_at", "")
        proj.check_errors = list(wt.get("check_errors") or [])
        proj.modified = _now()
        proj.save_doc()
        proj.append_history(Revision(proj.version, proj.modified, "system", f"切换工作树：{wid}",
                                     [], proj.doc.content_hash()))
        return proj

    def list(self) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.root.iterdir()):
            if not p.is_dir():
                continue
            mf = p / "project.json"
            if not mf.exists():
                continue
            try:
                meta = json.loads(mf.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            runs = list((p / "runs").glob("*/result.json")) if (p / "runs").exists() else []
            out.append({
                "id": meta.get("id", p.name),
                "name": meta.get("name", p.name),
                "version": meta.get("version", 0),
                "modified": meta.get("modified", ""),
                "checked_version": meta.get("checked_version"),
                "checked_hash": meta.get("checked_hash", ""),
                "runs": len(runs),
                "active": bool(self.active and self.active.id == meta.get("id", p.name)),
            })
        return sorted(out, key=lambda x: x["modified"], reverse=True)

    # ---- 提交 ----
    def commit(self, new_doc: CircuitDoc, *, author: str, summary: str, ops: list[dict[str, Any]],
               project: Project | None = None, expected_version: int | None = None) -> Project:
        proj = project or self.require()
        with self._edit_lock:
            self._expect_version(proj, expected_version)
            return self._commit(proj, new_doc, author, summary, ops)

    @staticmethod
    def _expect_version(proj: Project, expected: int | None) -> None:
        if expected is not None and expected != proj.version:
            raise VersionConflict(f"版本已从 {expected} 更新到 {proj.version}，请重新读取电路")

    @staticmethod
    def _next_version(proj: Project) -> int:
        # Older projects kept independent counters per worktree, but a shared revisions directory.
        return 1 + max(proj.version, max((r.version for r in proj.history), default=0),
                       max((int(w.get("version", 0)) for w in proj.worktrees.values()), default=0))

    def _commit(self, proj, new_doc, author, summary, ops):
        new_name = str(new_doc.name or "").strip()
        if new_name and new_name.lower() != proj.name.strip().lower():
            if any(str(p.get("id")) != proj.id
                   and str(p.get("name", "")).strip().lower() == new_name.lower()
                   for p in self.list()):
                raise ValueError(f"工程名“{new_name}”已存在，请换一个名字")
            proj.name = new_name
        proj.undo_stack.append(proj.doc)
        proj.undo_stack = proj.undo_stack[-50:]
        proj.redo_stack.clear()
        proj.doc = new_doc
        proj.version = self._next_version(proj)
        proj.modified = _now()
        proj.save_doc()
        proj.append_history(Revision(proj.version, proj.modified, author, summary, ops,
                                     new_doc.content_hash()))
        proj.log(author, f"v{proj.version} {summary}")
        self.projects[proj.id] = proj
        if self.active is None:
            self.active = proj
        return proj

    def undo(self, author="human", *, project=None, expected_version=None) -> Project:
        return self._step_history(project or self.require(), False, author, expected_version)

    def redo(self, author="human", *, project=None, expected_version=None) -> Project:
        return self._step_history(project or self.require(), True, author, expected_version)

    def _step_history(self, proj: Project, redo: bool, author: str, expected: int | None) -> Project:
        with self._edit_lock:
            self._expect_version(proj, expected)
            src, dst = (proj.redo_stack, proj.undo_stack) if redo else (proj.undo_stack, proj.redo_stack)
            action = "重做" if redo else "撤销"
            if not src:
                raise ValueError(f"没有可{action}的操作")
            dst.append(proj.doc)
            proj.doc = src.pop()
            proj.version = self._next_version(proj)
            proj.modified = _now()
            proj.save_doc()
            proj.append_history(Revision(proj.version, proj.modified, author, action, [], proj.doc.content_hash()))
            proj.log(author, f"v{proj.version} {action}")
            return proj

    def restore(self, version: int, author: str = "human", *, project: Project | None = None,
                expected_version: int | None = None) -> Project:
        """恢复到某个历史版本（生成新版本，不删除历史）。"""
        proj = project or self.require()
        f = proj.path / "revisions" / f"{version:06d}.json"
        if not f.exists():
            raise FileNotFoundError(f"版本 {version} 的快照不存在")
        doc = CircuitDoc.model_validate_json(f.read_text(encoding="utf-8"))
        return self.commit(doc, author=author, summary=f"恢复到版本 {version}", ops=[], project=proj,
                           expected_version=expected_version)

    def require(self) -> Project:
        if self.active is None:
            raise RuntimeError("没有打开的工程")
        return self.active

    def _bootstrap_examples(self) -> None:
        """首次启动时给一个空工程，避免界面空白。"""
        if any(self.root.iterdir()):
            return
        self.create("untitled")


def _migrate_mos_pins(doc: CircuitDoc) -> None:
    """MOS 符号改版：旧端点从 (0,±40) 迁到折脚 (20,±40)，避免打开旧工程断线。"""
    from .symbols import transform_point
    for dev in doc.devices:
        if dev.type not in ("NMOS", "PMOS"):
            continue
        old = {
            "D": transform_point(0, -40, dev.layout.x, dev.layout.y,
                                 dev.layout.rot, dev.layout.mirror),
            "S": transform_point(0, 40, dev.layout.x, dev.layout.y,
                                 dev.layout.rot, dev.layout.mirror),
        }
        new = dev.pin_positions()
        for w in doc.wires:
            for i, pt in enumerate(w.points):
                for key, ov in old.items():
                    nv = new.get(key)
                    if not nv:
                        continue
                    if abs(pt[0] - ov[0]) < 0.6 and abs(pt[1] - ov[1]) < 0.6:
                        # 新端点已有导线时不抢
                        if any(abs(x[0] - nv[0]) < 0.6 and abs(x[1] - nv[1]) < 0.6
                               for x in w.points):
                            continue
                        w.points[i] = [round(nv[0], 3), round(nv[1], 3)]
                        # 原来从引脚垂直出去的第一段保持垂直，别变成斜线
                        if i == 0 and len(w.points) > 1:
                            q = w.points[1]
                            if abs(q[0] - ov[0]) < 0.6 and abs(q[1] - pt[1]) > 0.6:
                                q[0] = round(nv[0], 3)
                        elif i == len(w.points) - 1 and len(w.points) > 1:
                            q = w.points[-2]
                            if abs(q[0] - ov[0]) < 0.6 and abs(q[1] - pt[1]) > 0.6:
                                q[0] = round(nv[0], 3)


# ---------------------------------------------------------------------------
# 差异
# ---------------------------------------------------------------------------

def _dev_sig(d: Device) -> dict[str, Any]:
    return {"type": d.type, "name": d.name, "params": d.params,
            "model": d.model.model_dump() if d.model else None}


def diff_docs(a: CircuitDoc, b: CircuitDoc) -> dict[str, Any]:
    A = {d.id: d for d in a.devices}
    B = {d.id: d for d in b.devices}
    Wa = {w.id: w for w in a.wires}
    Wb = {w.id: w for w in b.wires}
    La = {l.id: l for l in a.labels}
    Lb = {l.id: l for l in b.labels}

    added_dev = [{"id": i, "name": B[i].name, "type": B[i].type} for i in B if i not in A]
    removed_dev = [{"id": i, "name": A[i].name, "type": A[i].type} for i in A if i not in B]
    changed_dev = []
    moved_dev = []
    for i in A.keys() & B.keys():
        sa, sb = _dev_sig(A[i]), _dev_sig(B[i])
        if sa != sb:
            changed = {}
            for k in ("name", "params", "model", "type"):
                if sa[k] != sb[k]:
                    if k == "params":
                        keys = set(sa[k]) | set(sb[k])
                        changed["params"] = {
                            kk: {"from": sa[k].get(kk), "to": sb[k].get(kk)}
                            for kk in keys if sa[k].get(kk) != sb[k].get(kk)
                        }
                    else:
                        changed[k] = {"from": sa[k], "to": sb[k]}
            changed_dev.append({"id": i, "name": B[i].name, "changes": changed})
        if A[i].layout.model_dump() != B[i].layout.model_dump():
            moved_dev.append({"id": i, "name": B[i].name,
                              "from": A[i].layout.model_dump(), "to": B[i].layout.model_dump()})

    return {
        "from_version": None,
        "devices": {"added": added_dev, "removed": removed_dev,
                    "changed": changed_dev, "moved": moved_dev},
        "wires": {
            "added": [{"id": i, "points": Wb[i].points} for i in Wb if i not in Wa],
            "removed": [{"id": i, "points": Wa[i].points} for i in Wa if i not in Wb],
            "changed": [
                {"id": i, "from": Wa[i].points, "to": Wb[i].points}
                for i in Wa.keys() & Wb.keys() if Wa[i].points != Wb[i].points
            ],
        },
        "labels": {
            "added": [{"id": i, "text": Lb[i].text} for i in Lb if i not in La],
            "removed": [{"id": i, "text": La[i].text} for i in La if i not in Lb],
            "changed": [
                {"id": i, "from": La[i].text, "to": Lb[i].text}
                for i in La.keys() & Lb.keys() if La[i].text != Lb[i].text
            ],
        },
        "sim": {"from": a.sim.model_dump(), "to": b.sim.model_dump()} if a.sim != b.sim else None,
        "summary": _diff_summary(added_dev, removed_dev, changed_dev, moved_dev,
                                 len(Wb) - len(Wa), len(Lb) - len(La)),
    }


def _diff_summary(added: list, removed: list, changed: list, moved: list,
                  dw: int, dl: int) -> str:
    parts = []
    if added:
        parts.append(f"+{len(added)} 器件")
    if removed:
        parts.append(f"-{len(removed)} 器件")
    if changed:
        parts.append(f"改 {len(changed)} 器件参数")
    if moved:
        parts.append(f"移动 {len(moved)}")
    if dw:
        parts.append(f"{'+' if dw > 0 else ''}{dw} 导线")
    if dl:
        parts.append(f"{'+' if dl > 0 else ''}{dl} 标签")
    return "，".join(parts) or "无变化"
