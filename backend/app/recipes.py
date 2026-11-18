"""可保存、可重跑的测量配方。

P0 先支持眼图类检查；配方本身是普通 JSON，后续新增 PAM/阻抗/相噪等检查
只需扩展 kind 和 run_recipe 的分派，不把论文数值硬编码进代码。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import dac, pam, pll, pnoise, postproc, results
from .store import Project


def safe_name(name: str) -> str:
    text = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(name or "")).strip("_")
    return text[:80] or "recipe"


def recipe_dir(proj: Project) -> Path:
    d = proj.path / "recipes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_recipes(proj: Project) -> list[dict[str, Any]]:
    out = []
    for f in sorted(recipe_dir(proj).glob("*.json")):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        out.append({"name": f.stem, "title": r.get("title") or f.stem,
                    "kind": r.get("kind"), "checks": len(r.get("checks") or []),
                    "modified": f.stat().st_mtime,
                    "project_id": r.get("project_id"),
                    "run_id": r.get("run_id")})
    return out


def load_recipe(proj: Project, name: str) -> dict[str, Any] | None:
    f = recipe_dir(proj) / f"{safe_name(name)}.json"
    if not f.exists():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def save_recipe(proj: Project, name: str, data: dict[str, Any]) -> dict[str, Any]:
    f = recipe_dir(proj) / f"{safe_name(name)}.json"
    body = dict(data)
    body.setdefault("format", "ic_plato.recipe/1")
    body["name"] = safe_name(name)
    body.setdefault("project_id", proj.id)
    body.setdefault("doc_version", proj.version)
    body.setdefault("electrical_hash", proj.doc.electrical_hash())
    f.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    body["path"] = str(f)
    return body


def _num(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    from .units import parse_value
    try:
        return float(parse_value(str(v)))
    except Exception:  # noqa: BLE001
        raise ValueError(f"无法解析数值 {v!r}") from None


def _run_check(proj: Project, sim, check: dict[str, Any],
               defaults: dict[str, Any]) -> dict[str, Any]:
    params = {**defaults, **(check.get("params") or {})}
    kind = str(check.get("kind") or "reference_eye")
    data = check.get("data") or {}
    if kind in ("dac_static", "dac"):
        source = {**params, **data}
        return {"check": check.get("name") or kind, "kind": kind,
                "metrics": dac.dac_static_metrics(
                    source["codes"], source["values"], bits=source.get("bits"),
                    ideal_step=_num(source.get("ideal_step"), None),
                    method=str(source.get("method", "endpoint")))}
    if kind in ("pnoise", "phase_noise"):
        source = {**params, **data}
        return {"check": check.get("name") or kind, "kind": kind,
                "metrics": pnoise.pnoise_metrics(
                    source["offset_hz"], source["dbc_hz"],
                    carrier_hz=float(source["carrier_hz"]),
                    fmin=float(source["fmin"]), fmax=float(source["fmax"]),
                    single_sideband=bool(source.get("single_sideband", True)),
                    power_mw=_num(source.get("power_mw"), None))}
    if kind in ("pll_transient", "pll"):
        source = {**params, **data}
        return {"check": check.get("name") or kind, "kind": kind,
                "metrics": pll.transient_metrics(
                    source["t"], source["freq"],
                    reference_freq=float(source["reference_freq"]),
                    lock_ppm=float(source.get("lock_ppm", 100)),
                    hold_s=float(source.get("hold_s", 1e-6)),
                    vctrl=source.get("vctrl"), vco=source.get("vco"),
                    phase_error=source.get("phase_error"),
                    vdd=source.get("vdd"), idd=source.get("idd"),
                    spur_span_hz=float(source.get("spur_span_hz", 100e6)))}
    result_id = str(check.get("result_id") or defaults.get("result_id") or "")
    if not result_id:
        raise ValueError("check.result_id 缺失")
    res, series = results.prepare_for_show(
        proj, sim, result_id, check.get("signal") or defaults.get("signal"))
    ui = _num(params.get("ui"), None)
    if ui is None and params.get("bit_rate"):
        ui = 1.0 / float(params["bit_rate"])
    if kind in ("reference_eye", "ref_eye"):
        m = postproc.reference_eye_metrics(
            res.get("scale") or [], series.get("values") or [], ui=ui,
            bit_rate=params.get("bit_rate"),
            reference_index=int(params.get("reference_index", 0)),
            valid_bits=int(params.get("valid_bits", 127)),
            sample_phase_ui=float(params.get("sample_phase_ui", 0.0)),
            polarity=int(params.get("polarity", 1)),
            threshold=_num(params.get("threshold"), None),
            start=_num(params.get("start"), None), stop=_num(params.get("stop"), None),
            reference_pattern=str(params.get("reference_pattern", "PRBS7")),
            reference_align=bool(params.get("reference_align", False)),
            best_phase=bool(params.get("best_phase", True)),
            phases=int(params.get("phases", 64)))
    elif kind in ("pam_eye", "pam3", "pam4"):
        m = pam.pam_metrics(
            res.get("scale") or [], series.get("values") or [],
            mode=str(params.get("mode", "PAM4")),
            baud=_num(params.get("baud"), None),
            levels=params.get("levels"), thresholds=params.get("thresholds"),
            reference_symbols=params.get("reference_symbols"),
            sample_phase_ui=float(params.get("sample_phase_ui", 0.5)),
            start=_num(params.get("start"), None), stop=_num(params.get("stop"), None),
            valid_symbols=params.get("valid_symbols"))
    elif kind in ("eye", "geometric_eye", "geometry_eye"):
        m = postproc.eye_metrics(
            res.get("scale") or [], series.get("values") or [], ui=ui,
            bit_rate=params.get("bit_rate"),
            fixed_phase_ui=float(params.get("fixed_phase_ui", 0.0)),
            offset=_num(params.get("offset"), 0.0) or 0.0,
            start=_num(params.get("start"), None), stop=_num(params.get("stop"), None),
            exclude_start=_num(params.get("exclude_start"), None),
            reference_pattern=str(params.get("reference_pattern", "PRBS7")),
            phases=int(params.get("phases", 64)))
    else:
        raise ValueError(f"不支持的 check.kind={kind}（当前 P0：reference_eye/geometry_eye）")
    return {"check": check.get("name") or kind, "kind": kind,
            "result_id": result_id, "signal": series.get("expr"),
            "metrics": m}


def run_recipe(proj: Project, sim, recipe: dict[str, Any],
               overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    overrides = overrides or {}
    if recipe.get("electrical_hash") and not overrides.get("allow_stale"):
        if recipe["electrical_hash"] != proj.doc.electrical_hash():
            raise ValueError("配方绑定的 electrical_hash 与当前电路不一致；"
                             "请使用旧结果快照或显式 allow_stale=true")
    checks = recipe.get("checks") or []
    if not checks:
        # 兼容单检查写法
        checks = [{"name": "eye", "kind": recipe.get("kind", "reference_eye"),
                   "result_id": recipe.get("run_id") or recipe.get("result_id"),
                   "signal": recipe.get("signal"), "params": recipe.get("params") or {}}]
    out = []
    for c in checks:
        out.append(_run_check(proj, sim, c, {**recipe, **overrides}))
    return {"name": recipe.get("name"), "project_id": proj.id,
            "doc_version": recipe.get("doc_version"),
            "electrical_hash": recipe.get("electrical_hash"),
            "checks": out, "ok": all(bool(x["metrics"]) for x in out)}
