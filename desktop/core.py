"""桌面版核心适配层：直接复用后端同一套数据/操作/仿真模块。

关键点：桌面 UI 与 HTTP API 用的是**同一个 Store 实例**（从 app.main 导入），
所以不存在"两份电路"。桌面窗口只是另一种视图。
"""
from __future__ import annotations

import asyncio
import math
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .data_paths import resolve_data_root

if getattr(sys, "frozen", False):
    # Keep the desktop build on the same project store as the source/API install.
    ROOT = resolve_data_root(Path(sys.executable).resolve().parent)
    os.environ["ICPLATO_HOME"] = str(ROOT)
else:
    ROOT = resolve_data_root()
    BACKEND = Path(__file__).resolve().parents[1] / "backend"
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))

from app.connectivity import build_view  # noqa: E402
from app.library import NATURE_LABEL  # noqa: E402
from app.main import registry, sim, store  # noqa: E402  与 HTTP 服务共用同一实例
from app.model import CircuitDoc, SimSettings  # noqa: E402
from app.netlist import build_deck  # noqa: E402
from app.ops import OpError, apply_ops  # noqa: E402
from app.store import diff_docs  # noqa: E402
from app.symbols import SYMBOLS, pin_dirs, pin_positions  # noqa: E402


def _fmt_freq(v: float) -> str:
    for unit, k in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3)):
        if abs(v) >= k:
            return f"{v / k:.3g} {unit}"
    return f"{v:.3g} Hz"


def _fmt_t(v: float | None) -> str:
    if v is None:
        return "—"
    for unit, k in (("ns", 1e-9), ("ps", 1e-12), ("fs", 1e-15)):
        if abs(v) >= k * 0.999:
            return f"{v / k:.3g} {unit}"
    return f"{v:.3g} s"


def summarize(result: dict[str, Any] | None) -> str:
    """把一次结果压成一行指标，用于批量/工艺角对比表。"""
    if not result:
        return "—"
    series = [s for s in result.get("series", []) if s.get("values")]
    volts = [s for s in series if s.get("kind") == "voltage"] or series
    if not volts:
        return "—"
    pick = next((s for s in volts if "OUT" in s.get("label", "")), volts[0])
    vals = pick["values"]
    ana = result.get("analysis")

    if ana == "op":
        return f"{pick['label']} = {vals[0]:.4f} V"
    if ana == "tran":
        try:
            from app import postproc

            st = postproc.stats(result.get("scale", []), vals)
        except Exception:  # noqa: BLE001
            st = {}
        edge = st.get("rise")
        return (f"{pick['label']} {min(vals):.3f}→{max(vals):.3f} V"
                + (f" · 上升 {_fmt_t(edge)}" if edge else ""))
    if ana == "ac":
        freqs, mags = result.get("scale", []), vals
        if not freqs or not mags:
            return "—"
        peak = max(mags)
        if peak <= 0:
            return "无 AC 激励（源未设 AC 幅度）"
        target = peak / math.sqrt(2)
        for i in range(1, len(mags)):
            if mags[i] <= target <= mags[i - 1]:
                a, b = mags[i - 1], mags[i]
                f = freqs[i - 1] + ((a - target) / (a - b) if a != b else 0) * (
                    freqs[i] - freqs[i - 1])
                return f"-3dB {_fmt_freq(f)}"
        return f"峰值 {peak:.3g}"
    return f"{len(vals)} 点"


class SimJob:
    """一次后台仿真任务的状态（只在内存里，UI 轮询它，不碰磁盘）。"""

    def __init__(self, analysis: str = "", corner: str | None = None, label: str = "") -> None:
        self.analysis = analysis
        self.corner = corner
        self.label = label or analysis
        self.state = "preparing"       # preparing / running / done / failed / cancelled
        self.run_id: str | None = None
        self.info: dict[str, Any] | None = None
        self.snapshot: dict[str, Any] = {}
        self.result: dict[str, Any] | None = None
        self.error = ""
        self.started = time.time()
        self.elapsed = 0.0
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def active(self) -> bool:
        return self.state in ("preparing", "running")

    def cancel(self) -> None:
        self._cancelled = True
        if self.run_id:
            sim.cancel(self.run_id)


class BatchRun:
    def __init__(self, analysis: str, corner: str) -> None:
        self.analysis = analysis
        self.corner = corner
        self.state = "queued"
        self.run_id: str | None = None
        self.metric = ""
        self.error = ""


class BatchJob:
    """多组仿真并发执行（分析 × 工艺角）。"""

    def __init__(self, analyses: list[str], corners: list[str]) -> None:
        self.runs = [BatchRun(a, c) for a in analyses for c in corners]
        self.total = len(self.runs)
        self.done = 0
        self.cancelled = False
        self._pool = None

    def run_for(self, analysis: str, corner: str) -> BatchRun:
        return next(r for r in self.runs if r.analysis == analysis and r.corner == corner)

    @property
    def finished(self) -> bool:
        return all(r.state in ("done", "failed", "cancelled") for r in self.runs)

    @property
    def done_count(self) -> int:
        return sum(1 for r in self.runs if r.state in ("done", "failed", "cancelled"))

    def cancel(self) -> None:
        self.cancelled = True
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
        for r in self.runs:
            if r.state in ("queued", "preparing", "running"):
                if r.run_id:
                    sim.cancel(r.run_id)
                r.state = "cancelled"


class Workspace:
    def __init__(self) -> None:
        self.data_root = ROOT
        self._view_cache: tuple[tuple[str, str, int], Any] | None = None

    # ---------------- 工程 ----------------
    @property
    def project(self):
        return store.active

    @property
    def doc(self) -> CircuitDoc:
        return store.require().doc

    @property
    def version(self) -> int:
        return store.require().version

    def view(self):
        proj = store.require()
        key = (proj.id, proj.active_worktree_id, proj.version)
        if self._view_cache and self._view_cache[0] == key:
            return self._view_cache[1]
        v = build_view(proj.doc)
        self._view_cache = (key, v)
        return v

    def invalidate(self) -> None:
        self._view_cache = None

    def export_artifacts(self) -> None:
        """把当前电路生成的网表落到工程目录 netlist.cir（便于外部工具/AI 查看）。"""
        try:
            proj = store.require()
            deck = build_deck(proj.doc, registry)
            if deck.text and not deck.errors:
                proj.write_netlist(deck.text)
        except Exception:  # noqa: BLE001
            pass

    def open_project(self, pid: str, *, export: bool = True) -> None:
        store.open(pid)
        self.invalidate()
        if export:
            self.export_artifacts()

    @property
    def catalog(self):
        return store.catalog

    def new_project(self, name: str, group_id: str | None = None) -> None:
        store.create(name, group_id=group_id)
        self.invalidate()

    def delete_project(self, pid: str) -> None:
        store.delete(pid)
        self.invalidate()

    def save(self) -> None:
        store.require().save_doc()

    def projects(self) -> list[dict[str, Any]]:
        return store.list()

    def worktrees(self) -> list[dict[str, Any]]:
        return store.list_worktrees(store.require().id)

    def create_worktree(self, name: str) -> dict[str, Any]:
        wt = store.create_worktree(store.require().id, name)
        self.invalidate()
        return wt

    def switch_worktree(self, wid: str, force: bool = False) -> None:
        store.switch_worktree(store.require().id, wid, force=force)
        self.invalidate()

    def history(self) -> list[Any]:
        return list(reversed(store.require().history))

    def diff(self, v_from: int, v_to: int | None = None) -> dict[str, Any]:
        proj = store.require()
        fa = proj.path / "revisions" / f"{v_from:06d}.json"
        if not fa.exists():
            raise ValueError(f"版本 {v_from} 的快照不存在")
        a = CircuitDoc.model_validate_json(fa.read_text(encoding="utf-8"))
        b = proj.doc if v_to is None else CircuitDoc.model_validate_json(
            (proj.path / "revisions" / f"{v_to:06d}.json").read_text(encoding="utf-8"))
        d = diff_docs(a, b)
        d["from_version"] = v_from
        d["to_version"] = proj.version if v_to is None else v_to
        return d

    # ---------------- 修改 ----------------
    def apply(self, ops: list[dict[str, Any]], note: str = "") -> dict[str, Any]:
        proj = store.require()
        base = proj.version
        try:
            applied = apply_ops(proj.doc, ops, registry)
        except OpError as e:
            raise ValueError(str(e)) from None
        return self._commit_applied(proj, base, applied, ops, note)

    def apply_arrangement(self, source, version, planned, operation) -> None:
        proj = store.require()
        if proj.doc is not source or proj.version != version:
            raise ValueError("工程已更新，不能应用旧的重排预览")
        self._commit_applied(proj, version, planned, [operation], planned.summary[0])

    def _commit_applied(self, proj, base, applied, ops, note):
        diff = diff_docs(proj.doc, applied.doc)
        store.commit(applied.doc, author="human",
                     summary=note or diff["summary"] or "修改电路", ops=ops, project=proj, expected_version=base)
        self.invalidate()
        self.export_artifacts()
        return {"status": "applied", "version": proj.version, "base": base,
                "diff": diff, "created": applied.created,
                "warnings": []}

    def undo(self) -> None:
        store.undo()
        self.invalidate()
        self.export_artifacts()

    def redo(self) -> None:
        store.redo()
        self.invalidate()
        self.export_artifacts()

    def restore(self, version: int) -> None:
        store.restore(version)
        self.invalidate()
        self.export_artifacts()

    # ---------------- 库 / 网表 ----------------
    def libraries(self) -> list[Any]:
        return list(registry.libs.values())

    def descriptor(self, lib_id: str) -> dict[str, Any]:
        return registry.read_descriptor(lib_id)

    def symbols(self) -> dict[str, Any]:
        return SYMBOLS

    def netlist(self, corner: str | None = None, analysis: str | None = None) -> dict[str, Any]:
        st = self.doc.sim.model_copy(deep=True)
        if corner:
            st.corner = corner
        if analysis in ("op", "tran", "ac", "dc", "noise", "xf"):
            st.analysis = analysis  # type: ignore[assignment]
        deck = build_deck(self.doc, registry, st)
        return {"text": deck.text, "errors": deck.errors, "warnings": deck.warnings,
                "valid": deck.valid}

    # ---------------- 仿真 ----------------
    def start_sim(self, analysis: str, settings: dict[str, Any] | None = None) -> str:
        """同步启动（保留给脚本/测试用），返回 run_id。"""
        job = self.start_sim_async(analysis, settings)
        import time as _t
        while job.run_id is None and job.state == "preparing" and _t.time() - job.started < 30:
            _t.sleep(0.02)
        if not job.run_id:
            raise ValueError(job.error or "仿真未能启动")
        return job.run_id

    def _proj_shim(self, doc: CircuitDoc):
        from types import SimpleNamespace

        proj = store.require()
        return SimpleNamespace(
            id=proj.id, name=proj.name, path=proj.path,
            runs_dir=proj.runs_dir, results_dir=proj.results_dir,
            doc=doc, version=proj.version,
            write_netlist=lambda text: proj.write_netlist(text),
            write_result_csv=lambda run_id, result: proj.write_result_csv(run_id, result),
            log=lambda author, summary: proj.log(author, summary),
        )

    def start_sim_async(self, analysis: str, settings: dict[str, Any] | None = None) -> "SimJob":
        """后台跑一次仿真：准备快照 → ngspice → 解析结果，全部在工作线程。

        UI 线程只拿到一个 job 对象轮询状态，绝不碰磁盘/子进程，
        所以仿真期间仍可继续改电路（改动会让结果标记为过期）。
        """
        job = SimJob(analysis, label=analysis.upper())
        shim = self._proj_shim(store.require().doc.model_copy(deep=True))
        st = shim.doc.sim.model_copy(deep=True)
        if analysis in ("op", "tran", "ac", "dc", "noise", "xf"):
            st.analysis = analysis  # type: ignore[assignment]
        for k, v in (settings or {}).items():
            if hasattr(st, k):
                setattr(st, k, v)
        job.corner = st.corner

        def worker() -> None:
            try:
                run_id, _dir, snap = sim.prepare(shim, st, author="human")
                job.run_id = run_id
                job.snapshot = snap
                if job.cancelled:
                    sim.cancel(run_id)
                    job.state = "cancelled"
                    return
                job.state = "running"
                job.started = time.time()
                sim.execute_sync(run_id)
                info = sim.info(run_id) or {}
                job.info = info
                job.error = info.get("error", "")
                status = info.get("status", "failed")
                if status == "done":
                    job.result = sim.result(run_id)      # 大文件解析也不在 UI 线程
                # 状态最后再置位：否则轮询可能看到 done 但 result 还没赋值
                job.state = status
            except ValueError as e:
                job.state = "failed"
                job.error = str(e)
            except Exception as e:  # noqa: BLE001
                job.state = "failed"
                job.error = f"{type(e).__name__}: {e}"
            finally:
                job.elapsed = time.time() - job.started

        threading.Thread(target=worker, daemon=True).start()
        return job

    def start_batch(self, analyses: list[str], corners: list[str],
                    settings: dict[str, Any] | None = None,
                    parallel: int = 4) -> "BatchJob":
        """并发跑多组（分析 × 工艺角）。每个 ngspice 是独立进程，并行直接吃多核。"""
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace

        proj = store.require()
        doc = proj.doc.model_copy(deep=True)
        base = doc.sim.model_copy(deep=True)
        for k, v in (settings or {}).items():
            if hasattr(base, k):
                setattr(base, k, v)

        batch = BatchJob(analyses, corners)
        n = max(1, min(int(parallel or 1), 32))
        tasks = [(a, c) for a in analyses for c in corners]

        def one(task: tuple[str, str]) -> None:
            analysis, corner = task
            run = batch.run_for(analysis, corner)
            st = base.model_copy(deep=True)
            st.analysis = analysis            # type: ignore[assignment]
            st.corner = corner or None
            shim = SimpleNamespace(id=proj.id, name=proj.name, path=proj.path,
                                   runs_dir=proj.runs_dir,
                                   doc=doc.model_copy(deep=True), version=proj.version)
            try:
                run.state = "preparing"
                run_id, _dir, _snap = sim.prepare(shim, st, author="batch")
                run.run_id = run_id
                if batch.cancelled:
                    sim.cancel(run_id)
                    run.state = "cancelled"
                    return
                run.state = "running"
                sim.execute_sync(run_id)
                info = sim.info(run_id) or {}
                run.error = info.get("error", "")
                status = info.get("status", "failed")
                if status == "done":
                    res = sim.result(run_id)
                    run.metric = summarize(res) if res else ""
                run.state = status
            except Exception as e:  # noqa: BLE001
                run.state = "failed"
                run.error = f"{type(e).__name__}: {e}"
            finally:
                batch.done += 1

        pool = ThreadPoolExecutor(max_workers=n, thread_name_prefix="icsim")
        batch._pool = pool
        for t in tasks:
            pool.submit(one, t)
        pool.shutdown(wait=False)
        return batch

    def simulate_doc(self, doc: CircuitDoc, analysis: str,
                     settings: dict[str, Any] | None = None) -> str:
        """对"尚未提交"的电路跑仿真（AI 提案对比测试用）。"""
        from types import SimpleNamespace

        proj = store.require()
        st = doc.sim.model_copy(deep=True)
        if analysis in ("op", "tran", "ac", "dc", "noise", "xf"):
            st.analysis = analysis  # type: ignore[assignment]
        for k, v in (settings or {}).items():
            if hasattr(st, k):
                setattr(st, k, v)
        shim = SimpleNamespace(id=proj.id, name=proj.name, path=proj.path,
                               runs_dir=proj.runs_dir, doc=doc, version=proj.version)
        run_id, _dir, _snap = sim.prepare(shim, st, author="preview")

        def worker() -> None:
            sim.execute_sync(run_id)

        threading.Thread(target=worker, daemon=True).start()
        return run_id

    def proposal(self, ops: list[dict[str, Any]]) -> tuple[CircuitDoc, Any, dict[str, Any]]:
        """按操作列表试算出"提案电路"，不落盘。"""
        proj = store.require()
        applied = apply_ops(proj.doc, ops, registry)
        return applied.doc, applied, diff_docs(proj.doc, applied.doc)

    def sim_info(self, run_id: str) -> dict[str, Any] | None:
        return sim.info(run_id)

    def list_results(self) -> list[dict[str, Any]]:
        return sim.list_results(store.require())

    def load_csv_result(self, path: str) -> dict[str, Any]:
        return sim.load_csv(Path(path))

    def sim_result(self, run_id: str) -> dict[str, Any] | None:
        return sim.result(run_id)

    def sim_log(self, run_id: str) -> str:
        return sim.log(run_id)

    def cancel_sim(self, run_id: str) -> bool:
        return sim.cancel(run_id)

    def runs(self) -> list[dict[str, Any]]:
        return sim.list_runs(store.require())

    def probe_ngspice(self) -> None:
        """后台探测 ngspice 版本，避免第一次仿真时卡界面。"""
        try:
            sim.probe_version_async()
        except Exception:  # noqa: BLE001
            pass

    def ngspice_info(self) -> dict[str, Any]:
        return sim.status()

    # ---------------- AI ----------------
    def policy(self) -> dict[str, str]:
        return dict(store.require().policy)

    def set_policy(self, patch: dict[str, str]) -> None:
        proj = store.require()
        for k, v in patch.items():
            if k in ("param", "topology", "meta") and v in ("auto", "review"):
                proj.policy[k] = v
        proj.save_doc()

    def reviews(self) -> list[dict[str, Any]]:
        proj = store.require()
        return [{"id": k, **v} for k, v in proj.pending_reviews.items()]

    def approve(self, rid: str, ok: bool, project_id: str) -> None:
        from fastapi import HTTPException
        from app.main import ReviewAction, review
        try:
            review(rid, ReviewAction(approve=ok, project_id=project_id))
        except HTTPException as exc:
            raise ValueError(exc.detail["message"]) from None
        self.invalidate()


def nature_label(lib) -> str:
    return NATURE_LABEL.get(lib.nature, lib.nature)


def pin_xy(device, defn) -> dict[str, tuple[float, float]]:
    return pin_positions(device.type, device.layout.model_dump())


__all__ = ["Workspace", "SYMBOLS", "pin_dirs", "pin_positions", "pin_xy",
           "nature_label", "store", "registry", "sim"]
