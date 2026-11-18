"""结果注册表：把原生仿真、CSV、派生波形统一成稳定 result_id。

设计目标（AI 端到端工作流）：
  - run_xxx 原生结果和 res_xxx 派生结果都能用同一个 ID 查询；
  - 派生结果记录 source_run_id / project_id / electrical_hash / 处理参数 / 单位；
  - 元数据落在 <project>/results/registry.json，完整波形落 <project>/results/<id>.json；
  - 重启后仍可打开，不依赖当前活动工程。
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any

from .model import CircuitDoc
from .store import Project

REGISTRY = "registry.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _reg_file(proj: Project) -> Path:
    return proj.results_dir / REGISTRY


def load_registry(proj: Project) -> dict[str, Any]:
    f = _reg_file(proj)
    if not f.exists():
        return {"format": "ic_plato.results/1", "project_id": proj.id, "results": {}}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data.get("results"), dict):
        data["results"] = {}
    data.setdefault("format", "ic_plato.results/1")
    data.setdefault("project_id", proj.id)
    return data


def save_registry(proj: Project, data: dict[str, Any]) -> None:
    f = _reg_file(proj)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)


def _source_hash(result: dict[str, Any]) -> str:
    raw = json.dumps({
        "scale": result.get("scale"),
        "series": [{k: s.get(k) for k in ("expr", "label", "values")}
                   for s in result.get("series") or []],
    }, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def native_record(proj: Project, run_id: str, simman) -> dict[str, Any] | None:
    res = simman.result_for(proj, run_id)
    if not res:
        return None
    return {
        "id": run_id, "kind": "native", "project_id": proj.id,
        "run_id": run_id, "source_run_id": run_id,
        "analysis": res.get("analysis"), "doc_version": res.get("doc_version"),
        "electrical_hash": res.get("electrical_hash"),
        "created": _now(), "signal_count": len(res.get("series") or []),
        "file": None, "unit": "V",
    }


def record_native_meta(proj: Project, run_id: str, **extra: Any) -> dict[str, Any]:
    """给原生 run 附加脚本/绘图元数据；不复制大波形。"""
    data = load_registry(proj)
    rec = data["results"].setdefault(run_id, {
        "id": run_id, "kind": "native", "project_id": proj.id,
        "run_id": run_id, "source_run_id": run_id,
        "created": _now(), "file": None,
    })
    rec.update({k: v for k, v in extra.items() if v is not None})
    save_registry(proj, data)
    return rec


def list_results(proj: Project, simman) -> list[dict[str, Any]]:
    data = load_registry(proj)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rec in data["results"].values():
        if rec.get("id") and rec["id"] not in seen:
            out.append(dict(rec))
            seen.add(rec["id"])
    for r in simman.list_runs(proj):
        rid = r.get("run_id")
        if rid and rid not in seen:
            out.append({
                "id": rid, "kind": "native", "project_id": proj.id,
                "run_id": rid, "source_run_id": rid,
                "analysis": r.get("analysis"), "doc_version": r.get("doc_version"),
                "electrical_hash": r.get("electrical_hash"),
                "created": r.get("created"), "status": r.get("status"),
                "file": None, "unit": "V",
            })
            seen.add(rid)
    # 直接放在 results/ 下、尚未登记的 CSV 也当成稳定结果暴露（如历史 3in 信道 CSV）。
    for f in sorted((proj.path / "results").glob("*.csv")):
        rid = f.stem
        if rid in seen:
            continue
        out.append({"id": rid, "kind": "csv", "project_id": proj.id,
                    "run_id": None, "source_run_id": None, "analysis": "csv",
                    "file": str(f.relative_to(proj.path)),
                    "created": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime)),
                    "unit": "V"})
        seen.add(rid)
    out.sort(key=lambda x: str(x.get("created") or ""), reverse=True)
    return out


def get_result(proj: Project, simman, result_id: str) -> dict[str, Any] | None:
    data = load_registry(proj)
    rec = data["results"].get(result_id)
    if rec:
        f = rec.get("file")
        if f:
            path = Path(f)
            if not path.is_absolute():
                path = proj.path / path
            if path.exists():
                res = json.loads(path.read_text(encoding="utf-8"))
                res.update({"result_id": result_id, "kind": rec.get("kind"),
                            "source_run_id": rec.get("source_run_id"),
                            "project_id": proj.id, "params": rec.get("params") or {},
                            "process": rec.get("process") or {}})
                res["is_current"] = (res.get("electrical_hash") == proj.doc.electrical_hash())
                return res
        # registry 里只有元数据、没有大文件时退回原生 run
        if rec.get("run_id"):
            res = simman.result_for(proj, rec["run_id"])
            if res:
                res["result_id"] = result_id
                res["plots"] = rec.get("plots") or []
                res["script"] = rec.get("script")
                res["params"] = rec.get("params") or {}
                return res
    # 未登记的 run_id 也可直接读取
    res = simman.result_for(proj, result_id)
    if res:
        res["result_id"] = result_id
        res["kind"] = "native"
        return res
    # 未登记的 CSV（历史派生结果）
    f = proj.results_dir / f"{result_id}.csv"
    if f.exists():
        res = simman.load_csv(f)
        res["result_id"] = result_id
        res["kind"] = "csv"
        res["project_id"] = proj.id
        res["doc_version"] = 0
        res["electrical_hash"] = proj.doc.electrical_hash()
        res["is_current"] = False
        for ser in res.get("series") or []:
            ser.setdefault("kind", "voltage")
            ser.setdefault("label", ser.get("expr") or "value")
        return res
    return None


def register_derived(proj: Project, simman, body: dict[str, Any]) -> dict[str, Any]:
    """注册派生结果。

    两种输入：
      1. source_run_id + signal/values：在原生结果的 scale 上派生一条波形；
      2. csv_path：注册已有的外部处理 CSV（会解析成同样结构）。
    可选 params/process/unit/plots 会随结果一起保存。
    """
    source_run_id = str(body.get("source_run_id") or "").strip()
    source = simman.result_for(proj, source_run_id) if source_run_id else None
    scale: list[float] = []
    series: list[dict[str, Any]] = []
    analysis = body.get("analysis") or (source or {}).get("analysis") or "derived"
    if body.get("csv_path"):
        parsed = simman.load_csv(Path(str(body["csv_path"])))
        scale = parsed["scale"]
        series = parsed["series"]
        rename = str(body.get("expr") or body.get("signal") or "").strip()
        if rename and len(series) == 1:
            series[0]["expr"] = rename
            series[0]["label"] = str(body.get("label") or rename)
        analysis = "derived"
    elif source:
        scale = list(body.get("scale") or source.get("scale") or [])
        expr = str(body.get("expr") or body.get("signal") or "derived")
        label = str(body.get("label") or body.get("signal") or expr)
        values = body.get("values")
        if values is None and body.get("source_expr"):
            src = next((s for s in source.get("series") or []
                        if s.get("expr") == body["source_expr"]
                        or s.get("label") == body["source_expr"]), None)
            if not src:
                raise ValueError(f"源结果里没有 {body['source_expr']}")
            values = src.get("values")
        if not isinstance(values, list):
            raise ValueError("派生结果需要 values 数组，或 source_expr")
        if len(scale) != len(values):
            raise ValueError(f"scale({len(scale)}) 与 values({len(values)}) 长度不一致")
        series = [{
            "expr": expr, "label": label,
            "kind": str(body.get("kind") or "voltage"),
            "values": [float(v) for v in values],
            "unit": str(body.get("unit") or "V"),
            "complex": False,
        }]
    else:
        raise ValueError("缺少 source_run_id 或 csv_path")

    rid = str(body.get("result_id") or ("res_" + uuid.uuid4().hex[:12]))
    result = {
        "run_id": rid, "result_id": rid, "kind": "derived",
        "analysis": analysis, "mode": "real",
        "scale": scale, "series": series,
        "source_run_id": source_run_id or None,
        "project_id": proj.id,
        "doc_version": (source or {}).get("doc_version"),
        "electrical_hash": (source or {}).get("electrical_hash")
        or body.get("electrical_hash") or proj.doc.electrical_hash(),
        "params": body.get("params") or {},
        "process": body.get("process") or {},
        "plots": body.get("plots") or [],
        "created": _now(),
        "hash": _source_hash({"scale": scale, "series": series}),
    }
    out_file = proj.results_dir / f"{rid}.json"
    out_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    # 同时写 CSV，便于人工核查/其它工具读取
    try:
        proj.write_result_csv(rid, result)
        result["csv"] = str(proj.results_dir / f"{rid}.csv")
    except OSError:
        pass
    data = load_registry(proj)
    rec = {k: result.get(k) for k in (
        "id", "kind", "project_id", "run_id", "source_run_id", "analysis",
        "doc_version", "electrical_hash", "created", "params", "process",
        "plots", "unit", "hash")}
    rec["id"] = rid
    rec["unit"] = body.get("unit") or "V"
    rec["file"] = str(out_file.relative_to(proj.path))
    rec["csv"] = result.get("csv")
    data["results"][rid] = rec
    save_registry(proj, data)
    return result


def prepare_for_show(proj: Project, simman, result_id: str,
                     signal: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """读取结果并解析要显示的信号（expr 或 label 均可）。"""
    res = get_result(proj, simman, result_id)
    if not res:
        raise ValueError(f"结果 {result_id} 不存在")
    series = res.get("series") or []
    if not series:
        raise ValueError("结果没有可显示的信号")
    pick = None
    if signal:
        pick = next((s for s in series if s.get("expr") == signal), None)
        pick = pick or next((s for s in series if s.get("label") == signal), None)
        if not pick and len(series) == 1:
            pick = series[0]
        if not pick:
            raise ValueError(f"结果里没有信号 {signal}",
                             {"available": [s.get("expr") for s in series[:30]]})
    else:
        # 默认选变化最大的电压/差分信号
        pick = max(series, key=lambda s: (max(s.get("values") or [0]) - min(s.get("values") or [0])))
    return res, pick
