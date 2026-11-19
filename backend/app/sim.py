"""真实 ngspice 仿真：不可变快照、后台执行、可终止。

每次运行都固化：
  电路文档 JSON + 版本 + 电气哈希、模型文件哈希、工艺角、温度、分析设置、生成网表。
这些文件写一次就不再改动（snapshot.json），因此任何波形都能追溯到当时的电路。
仿真失败时保留 input.cir / run.log / stderr，绝不把失败显示成通过。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .connectivity import build_view
from .library import LibraryRegistry
from .model import CircuitDoc, SimSettings
from .netlist import build_deck, op_annotation_vectors
from .store import Project

NGSPICE_CANDIDATES = [
    os.environ.get("NGSPICE_EXE", ""),
    r"D:/IC_Rebuild/tools/Spice64/bin/ngspice_con.exe",
    r"C:/Program Files/ngspice/bin/ngspice_con.exe",
    r"C:/Spice64/bin/ngspice_con.exe",
]

ERR_PAT = re.compile(
    r"(^Error|^Fatal|fatal error|no such vector|singular matrix|timestep too small|"
    r"doAnalyses|aborted)", re.I | re.M
)


def find_ngspice() -> str | None:
    for c in NGSPICE_CANDIDATES:
        if c and Path(c).exists():
            return str(Path(c))
    return shutil.which("ngspice") or None


def _is_ascii_path(p: Path) -> bool:
    try:
        str(p).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _write_deck(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8"))


@dataclass
class RunInfo:
    run_id: str
    status: str = "queued"       # queued|running|done|failed|cancelled
    created: str = ""
    started: float = 0.0
    elapsed: float = 0.0
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    exit_code: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "status": self.status, "created": self.created,
            "elapsed": round(self.elapsed, 3), "error": self.error,
            "warnings": self.warnings, "exit_code": self.exit_code,
        }


MEAS_PAT = re.compile(r"^\s*([A-Za-z_]\w*)\s*=\s*([-+]?[0-9.]+(?:[eE][-+]?\d+)?)\s*(.*)$")


def parse_measures(log: str) -> dict[str, dict[str, Any]]:
    """从 ngspice 日志里取 .meas 结果（形如 `tdr = 1.2e-10`）。"""
    out: dict[str, dict[str, Any]] = {}
    for line in log.splitlines():
        m = MEAS_PAT.match(line)
        if not m:
            continue
        name, val, rest = m.group(1), m.group(2), m.group(3).strip()
        try:
            item: dict[str, Any] = {"value": float(val)}
        except ValueError:
            item = {"value": None, "raw": val}
        # 形如 `at= 3.2e-12` / `targ= ... trig= ...` 的附加信息
        for k, v in re.findall(r"(\w+)=\s*([-+]?[0-9.]+(?:[eE][-+]?\d+)?)", rest):
            try:
                item[k] = float(v)
            except ValueError:
                pass
        out[name] = item
    # ngspice 失败时会给 "name = failed"
    for line in log.splitlines():
        if "failed" in line and "=" in line:
            name = line.split("=")[0].strip()
            if name and " " not in name:
                out.setdefault(name, {"value": None, "failed": True})
    return out


def parse_wrdata(path: Path, expected: list[str]) -> dict[str, Any]:
    """解析 ngspice wrdata（按表头自适应）。

    不同分析的列布局并不统一：
      OP        : N 列，无 scale
      tran      : 1 + N 列（首列 time）
      AC/复数   : 每个复向量两列（表头重名），实向量一列
    """
    raw = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    rows = [ln.split() for ln in raw if ln.strip()]
    if not rows:
        raise ValueError(f"{path.name} 为空")
    header = rows[0]
    data = rows[1:]
    exprs = [e.lower() for e in expected]

    has_scale = header[0].lower() not in exprs
    out: dict[str, Any] = {"mode": "op", "scale": [], "series": {}}

    if has_scale:
        if not data:
            raise ValueError(f"{path.name} 只有表头，没有数据行")
        out["scale"] = [float(r[0]) for r in data if r]

    i = 1 if has_scale else 0
    complex_seen = False
    while i < len(header):
        name = header[i]
        key = next((e for e in expected if e.lower() == name.lower()), name)
        is_pair = i + 1 < len(header) and header[i + 1] == name
        if is_pair:
            re_v = [float(r[i]) for r in data if len(r) > i + 1]
            im_v = [float(r[i + 1]) for r in data if len(r) > i + 1]
            mag = [(a * a + b * b) ** 0.5 for a, b in zip(re_v, im_v)]
            ph = [math.degrees(math.atan2(b, a)) for a, b in zip(re_v, im_v)]
            out["series"][key] = {"values": mag, "re": re_v, "im": im_v,
                                  "phase": ph, "complex": True}
            complex_seen = True
            i += 2
        else:
            out["series"][key] = {
                "values": [float(r[i]) for r in data if len(r) > i],
                "complex": False,
            }
            i += 1

    if not out["series"]:
        raise ValueError(f"{path.name} 没有任何可识别的数据列（表头: {header[:6]}）")
    if not has_scale:
        out["mode"] = "op"
    else:
        out["mode"] = "complex" if complex_seen else "real"
    return out


class SimManager:
    def __init__(self, store: Any, registry: LibraryRegistry) -> None:
        self.store = store
        self.registry = registry
        self.runs: dict[str, dict[str, Any]] = {}      # run_id -> {info, dir, proc}
        self.ngspice = find_ngspice()

    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        return {
            "ngspice": self.ngspice,
            "available": bool(self.ngspice),
            "version": self._version(),
        }

    def _version(self) -> str:
        """取 ngspice 版本。结果缓存，避免每次仿真都在前台起进程（Windows 上会卡界面）。"""
        if getattr(self, "_ver_cache", None) is not None:
            return self._ver_cache
        if not self.ngspice:
            self._ver_cache = ""
            return ""
        try:
            import subprocess
            p = subprocess.run([self.ngspice, "--version"], capture_output=True,
                               text=True, timeout=15)
            m = re.search(r"ngspice-[\w.\-]+", (p.stdout or "") + (p.stderr or ""))
            self._ver_cache = m.group(0) if m else ""
        except Exception:  # noqa: BLE001
            self._ver_cache = ""
        return self._ver_cache

    def probe_version_async(self) -> None:
        """后台探测版本，避免第一次仿真时在前台起进程。"""
        if getattr(self, "_ver_cache", None) is not None:
            return
        import threading

        threading.Thread(target=self._version, daemon=True).start()

    # ------------------------------------------------------------------
    def prepare(self, proj: Project, settings: SimSettings, author: str,
                timeout_s: float = 300.0) -> tuple[str, Path, dict[str, Any]]:
        """冻结快照并返回 (run_id, run_dir, snapshot)。"""
        doc = proj.doc
        view = build_view(doc)
        deck = build_deck(doc, self.registry, settings, view=view)
        if deck.errors:
            raise ValueError("电路有错误，不能仿真：" + "；".join(deck.errors[:6]))

        run_id = "run_" + uuid.uuid4().hex[:10]
        run_dir = proj.runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        lib_files = []
        for lid in {d.model.library_id for d in doc.devices if d.model}:
            lib = self.registry.libs.get(lid)
            if lib:
                p = lib.resolved_path
                lib_files.append({
                    "library_id": lib.id, "name": lib.name, "path": str(p),
                    "nature": lib.nature, "nature_note": lib.nature_note,
                    "sha256": lib.sha256,
                })

        snapshot = {
            "run_id": run_id,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "author": author,
            "project": {"id": proj.id, "name": proj.name},
            "doc_version": proj.version,
            "doc_hash": doc.content_hash(),
            "electrical_hash": doc.electrical_hash(),
            "analysis": settings.analysis,
            "settings": settings.model_dump(),
            "execution_timeout_s": timeout_s,
            "corner": settings.corner,
            "temperature": settings.temperature,
            "library_files": lib_files,
            "netlist_hash": hashlib.sha256(deck.text.encode("utf-8")).hexdigest(),
            "vectors": deck.vectors,
            "node_map": deck.node_map,
            "net_count": len(view.nets),
            "device_count": len(doc.devices),
            "ngspice": self.ngspice,
            "ngspice_version": getattr(self, "_ver_cache", "") or "",
        }
        (run_dir / "snapshot.json").write_text(json.dumps(snapshot, indent=2, ensure_ascii=False),
                                               encoding="utf-8")
        (run_dir / "circuit.json").write_text(json.dumps(
            json.loads(doc.model_dump_json()), indent=2, ensure_ascii=False), encoding="utf-8")
        _write_deck(run_dir / "input.cir", deck.text)
        (run_dir / "deck.json").write_text(json.dumps(
            {"errors": deck.errors, "warnings": deck.warnings}, indent=2, ensure_ascii=False),
            encoding="utf-8")
        proj.write_netlist(deck.text)

        info = RunInfo(run_id=run_id, created=snapshot["created"],
                       warnings=deck.warnings)
        self.runs[run_id] = {"info": info, "dir": run_dir, "proc": None,
                             "snapshot": snapshot, "project": proj}
        return run_id, run_dir, snapshot

    # ------------------------------------------------------------------
    async def execute(self, run_id: str, timeout: float = 300.0) -> None:
        """异步入口（HTTP 服务用）：内部丢到线程跑，避免阻塞事件循环。"""
        await asyncio.to_thread(self.execute_sync, run_id, timeout)

    def execute_sync(self, run_id: str, timeout: float = 300.0) -> None:
        """同步执行（桌面版用）：纯 subprocess，不依赖事件循环。"""
        entry = self.runs.get(run_id)
        if not entry:
            return
        info: RunInfo = entry["info"]
        run_dir: Path = entry["dir"]
        info.status = "running"
        info.started = time.time()

        workdir = run_dir
        temp_dir: Path | None = None
        if not _is_ascii_path(run_dir):
            temp_dir = Path(tempfile.mkdtemp(prefix="icplato_"))
            for f in ("input.cir",):
                shutil.copyfile(run_dir / f, temp_dir / f)
            workdir = temp_dir

        log_path = run_dir / "run.log"
        try:
            # 独立进程运行；用线程等待，避免依赖 Windows 上不可用的事件循环子进程支持
            proc = subprocess.Popen(
                [self.ngspice, "-b", "input.cir"],
                cwd=str(workdir),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="ignore",
            )
            entry["proc"] = proc
            try:
                stdout, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                info.status = "failed"
                info.error = f"仿真超时（>{timeout:.0f}s）已被终止"
                log_path.write_text(f"[timeout] {info.error}\n", encoding="utf-8")
                return
            log = stdout or ""
            log_path.write_text(log, encoding="utf-8")
            info.exit_code = proc.returncode
            info.elapsed = time.time() - info.started

            if temp_dir:
                for f in workdir.glob("*"):
                    if f.name != "input.cir":
                        shutil.copyfile(f, run_dir / f.name)

            if info.status == "cancelled":
                return

            dat = (temp_dir or run_dir) / "sim.dat"
            errs = [ln.strip() for ln in log.splitlines() if ERR_PAT.search(ln)]
            if proc.returncode != 0 or not dat.exists() or errs:
                info.status = "failed"
                info.error = ("；".join(errs[:4]) or
                              f"ngspice 返回码 {proc.returncode}，未生成数据文件")
                (run_dir / "failure.json").write_text(json.dumps({
                    "exit_code": proc.returncode,
                    "errors": errs[:20],
                    "log_tail": log[-4000:],
                }, indent=2, ensure_ascii=False), encoding="utf-8")
                return

            expected = [v["expr"] for v in entry["snapshot"]["vectors"]]
            parsed = parse_wrdata(dat, expected)
            result = self._build_result(entry["snapshot"], parsed)
            result["measures"] = parse_measures(log)
            (run_dir / "result.json").write_text(
                json.dumps(result, ensure_ascii=False), encoding="utf-8")
            proj = entry.get("project") or self.store.active
            if proj is not None:
                try:
                    result["csv"] = str(proj.write_result_csv(run_id, result))
                    (proj.results_dir / f"{run_id}.json").write_text(
                        json.dumps(result, ensure_ascii=False), encoding="utf-8")
                    proj.log("sim", f"{run_id} 完成（{result.get('analysis')}，"
                                    f"{len(result.get('series') or [])} 条曲线）")
                except OSError:
                    pass
            info.status = "done"
        except FileNotFoundError:
            info.status = "failed"
            info.error = f"找不到 ngspice 可执行文件: {self.ngspice}"
        except Exception as e:  # noqa: BLE001
            import traceback
            info.status = "failed"
            info.error = f"{type(e).__name__}: {e}"
            (run_dir / "failure.json").write_text(json.dumps({
                "exception": f"{type(e).__name__}: {e}",
                "traceback": traceback.format_exc(),
            }, indent=2, ensure_ascii=False), encoding="utf-8")
        finally:
            if temp_dir and temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            entry["proc"] = None

    def _build_result(self, snapshot: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
        vec_meta = {v["expr"]: v for v in snapshot["vectors"]}
        series = []
        for expr, data in parsed["series"].items():
            meta = vec_meta.get(expr, {})
            series.append({
                "expr": expr,
                "label": meta.get("label", expr),
                "kind": meta.get("kind", "voltage"),
                "device_id": meta.get("device_id"),
                "net_id": meta.get("net_id"),
                "complex": data.get("complex", False),
                "values": data["values"],
                "re": data.get("re"),
                "im": data.get("im"),
                "phase": data.get("phase"),
            })
        result = {
            "run_id": snapshot["run_id"],
            "analysis": snapshot["analysis"],
            "mode": parsed["mode"],
            "scale": parsed["scale"],
            "series": series,
            "doc_version": snapshot["doc_version"],
            "doc_hash": snapshot["doc_hash"],
            "electrical_hash": snapshot["electrical_hash"],
            "corner": snapshot.get("corner"),
            "temperature": snapshot.get("temperature"),
            "vectors_expected": len(snapshot["vectors"]),
            "vectors_returned": len(series),
        }
        if snapshot["analysis"] == "op":
            result["op"] = self._extract_op(snapshot, parsed)
        return result

    def _extract_op(self, snapshot: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
        nodes: dict[str, Any] = {}
        devices: dict[str, Any] = {}
        for v in snapshot["vectors"]:
            s = parsed["series"].get(v["expr"])
            if not s or not s["values"]:
                continue
            val = s["values"][0]
            if v["kind"] == "voltage" and v.get("net_id"):
                nodes[v["net_id"]] = {"name": v["label"], "v": val}
            elif v["kind"] == "current" and v.get("device_id"):
                devices[v["device_id"]] = {**devices.get(v["device_id"], {}),
                                           "name": v["label"], "i": val}
            elif v.get("metric") and v.get("device_id"):
                devices[v["device_id"]] = {**devices.get(v["device_id"], {}),
                                           v["metric"]: val}
        return {"nodes": nodes, "devices": devices}

    # ------------------------------------------------------------------
    def cancel(self, run_id: str) -> bool:
        entry = self.runs.get(run_id)
        if not entry:
            return False
        info: RunInfo = entry["info"]
        if info.status in ("done", "failed", "cancelled"):
            return False
        info.status = "cancelled"
        info.error = "用户终止"
        proc = entry.get("proc")
        if proc and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        return True

    def info_for(self, proj: Project, run_id: str) -> dict[str, Any] | None:
        entry = self.runs.get(run_id)
        if entry:
            d = entry["info"].to_dict()
            d["snapshot"] = entry["snapshot"]
            return d
        # 从磁盘恢复（服务重启后）
        run_dir = proj.runs_dir / run_id
        if not (run_dir / "snapshot.json").exists():
            return None
        snap = json.loads((run_dir / "snapshot.json").read_text(encoding="utf-8"))
        status = "done" if (run_dir / "result.json").exists() else "incomplete"
        return {"run_id": run_id, "status": status, "created": snap.get("created", ""),
                "error": "" if status == "done" else "运行记录不完整（结果文件缺失）",
                "warnings": [], "snapshot": snap}

    def info(self, run_id: str) -> dict[str, Any] | None:
        proj = self.store.active
        if not proj:
            return None
        return self.info_for(proj, run_id)

    def result_for(self, proj: Project, run_id: str) -> dict[str, Any] | None:
        """显式工程读取结果；不依赖 store.active。"""
        entry = self.runs.get(run_id)
        run_dir = entry["dir"] if entry else (proj.runs_dir / run_id)
        f = Path(run_dir) / "result.json"
        if not f.exists():
            return None
        data = json.loads(f.read_text(encoding="utf-8"))
        data["is_current"] = (data.get("electrical_hash") == proj.doc.electrical_hash())
        data["current_version"] = proj.version
        return data

    def result(self, run_id: str) -> dict[str, Any] | None:
        proj = self.store.active
        if not proj:
            return None
        return self.result_for(proj, run_id)

    def log_for(self, proj: Project, run_id: str) -> str:
        entry = self.runs.get(run_id)
        run_dir = entry["dir"] if entry else (proj.runs_dir / run_id)
        f = Path(run_dir) / "run.log"
        return f.read_text(encoding="utf-8", errors="ignore") if f.exists() else ""

    def log(self, run_id: str) -> str:
        proj = self.store.active
        if not proj:
            return ""
        return self.log_for(proj, run_id)

    def load_csv(self, path: Path) -> dict[str, Any]:
        """加载一次保存的仿真数据（CSV），用于回看/对比。"""
        import csv

        with Path(path).open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
        if len(rows) < 2:
            raise ValueError("CSV 没有数据行")
        header = rows[0]
        body = rows[1:]
        scale = []
        series: list[dict[str, Any]] = []
        i = 1
        while i < len(header):
            name = header[i]
            values = []
            phase = []
            has_phase = i + 1 < len(header) and header[i + 1].endswith("_phase")
            for row in body:
                try:
                    values.append(float(row[i]))
                except (ValueError, IndexError):
                    values.append(float("nan"))
                if has_phase:
                    try:
                        phase.append(float(row[i + 1]))
                    except (ValueError, IndexError):
                        phase.append(0.0)
            item = {"expr": name, "label": name, "kind": "voltage",
                    "values": values, "complex": has_phase}
            if has_phase:
                item["phase"] = phase
            series.append(item)
            i += 2 if has_phase else 1
        try:
            scale = [float(row[0]) for row in body]
        except (ValueError, IndexError):
            scale = list(range(len(body)))
        return {
            "run_id": Path(path).stem,
            "analysis": "csv",
            "mode": "real",
            "scale": scale,
            "series": series,
            "csv": str(path),
        }

    def list_results(self, proj: Project) -> list[dict[str, Any]]:
        out = []
        d = proj.path / "results"
        if not d.exists():
            return out
        for f in sorted(d.glob("*.csv"), reverse=True):
            out.append({"run_id": f.stem, "csv": str(f),
                        "size": f.stat().st_size,
                        "modified": f.stat().st_mtime})
        return out

    def list_runs(self, proj: Project) -> list[dict[str, Any]]:
        out = []
        for d in sorted(proj.runs_dir.iterdir(), reverse=True) if proj.runs_dir.exists() else []:
            if not d.is_dir():
                continue
            sf = d / "snapshot.json"
            if not sf.exists():
                continue
            snap = json.loads(sf.read_text(encoding="utf-8"))
            rf = d / "result.json"
            active = self.runs.get(d.name)
            status = (active["info"].status if active else
                      ("done" if rf.exists() else "incomplete"))
            out.append({
                "run_id": d.name,
                "created": snap.get("created"),
                "analysis": snap.get("analysis"),
                "corner": snap.get("corner"),
                "doc_version": snap.get("doc_version"),
                "electrical_hash": snap.get("electrical_hash"),
                "status": status,
                "is_current": snap.get("electrical_hash") == proj.doc.electrical_hash(),
                "author": snap.get("author"),
                "elapsed": active["info"].elapsed if active else None,
                "progress_at": active["info"].started if active and status == "running" else None,
            })
        return out
