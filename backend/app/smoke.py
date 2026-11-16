"""后端核心冒烟测试（不经过 HTTP，直接验证数据层/网表层/仿真层）。

用法：cd backend && python -m app.smoke
"""
from __future__ import annotations

import asyncio
import json
import math
import shutil
from pathlib import Path

from .connectivity import build_view
from .library import LibraryRegistry
from .model import CircuitDoc
from .netlist import build_deck
from .ops import apply_ops
from .sim import SimManager
from .store import Store

ROOT = Path(__file__).resolve().parents[2]


def ok(cond: bool, msg: str) -> None:
    print(("  [PASS] " if cond else "  [FAIL] ") + msg)
    if not cond:
        raise SystemExit(1)


def main() -> None:
    print("== 1. 库注册 ==")
    reg = LibraryRegistry(ROOT / "libraries")
    for lib in reg.libs.values():
        print(f"  {lib.id}: kind={lib.kind} nature={lib.nature} "
              f"models={[m['name'] for m in lib.models]} subckts={[s['name'] for s in lib.subckts]}")
    pl = next((l for l in reg.libs.values() if "predictive28" in l.name and "ff" not in l.name
               and "ss" not in l.name), None)
    ok(pl is not None, "找到 predictive28 模型库")
    assert pl
    ok(any(m["name"] == "nch28" for m in pl.models), "库内有 nch28 模型")
    ok(reg.corner_names(pl.id) == ["tt", "ff", "ss"], f"工艺角: {reg.corner_names(pl.id)}")

    print("== 2. 建立 RC 电路 ==")
    store = Store(ROOT / "projects")
    proj = store.create("smoke_rc")
    ops = [
        {"op": "add_device", "type": "V", "name": "V1",
         "params": {"waveform": "pulse", "v1": "0", "v2": "1", "td": "0",
                    "tr": "1p", "tf": "1p", "pw": "10u", "per": "20u"},
         "layout": {"x": 100, "y": 200}},
        {"op": "add_device", "type": "R", "name": "R1", "params": {"r": "1k"},
         "layout": {"x": 300, "y": 120}},
        {"op": "add_device", "type": "C", "name": "C1", "params": {"c": "1n"},
         "layout": {"x": 500, "y": 200}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 300, "y": 320}},
    ]
    applied = apply_ops(proj.doc, ops, reg)
    doc = applied.doc
    ids = {d.name: d.id for d in doc.devices}
    conn = [
        {"op": "connect_pins", "from": {"device": "V1", "pin": "p"}, "to": {"device": "R1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "R1", "pin": "2"}, "to": {"device": "C1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "C1", "pin": "2"}, "to": {"device": "GND1", "pin": "0"}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "n"}, "to": {"device": "GND1", "pin": "0"}},
        {"op": "add_label", "text": "OUT", "x": 300, "y": 150},
    ]
    applied = apply_ops(doc, conn, reg)
    doc = applied.doc
    view = build_view(doc)
    print("  网络:", [(n.name, n.spice_name, len(n.pins)) for n in view.nets])
    print("  导线:", [(w.id, w.points) for w in doc.wires])
    ok(len([n for n in view.nets if not n.is_ground]) >= 2, "至少两个非地节点")
    ok(any(n.name == "OUT" for n in view.nets), "标签 OUT 生成同名节点")
    ok(not view.has_errors, f"无错误: {[d.message for d in view.diagnostics if d.level == 'error']}")

    print("== 3. 网表生成 ==")
    deck = build_deck(doc, reg)
    print("  " + "\n  ".join(deck.text.splitlines()[:12]))
    ok("R1" in deck.text and "1k" in deck.text, "网表含 R1 1k")
    ok(not deck.errors, f"网表无错误: {deck.errors}")

    print("== 4. 真实瞬态仿真 ==")
    doc.sim.analysis = "tran"
    doc.sim.tran_step, doc.sim.tran_stop = "10n", "20u"
    store.commit(doc, author="smoke", summary="build rc", ops=ops + conn)

    mgr = SimManager(store, reg)
    print("  ngspice:", mgr.status())
    run_id, run_dir, snap = mgr.prepare(proj, doc.sim, "smoke")
    asyncio.run(mgr.execute(run_id, timeout=120))
    info = mgr.info(run_id)
    print("  运行状态:", info["status"], "| 耗时", info.get("elapsed"), "s")
    ok(info["status"] == "done", f"仿真成功（错误: {info.get('error')}）")

    res = mgr.result(run_id)
    assert res
    out = next((s for s in res["series"] if s["label"] == "V(OUT)"), None)
    ok(out is not None, "拿到 V(OUT) 波形")
    scale = res["scale"]
    vals = out["values"]
    ok(len(scale) == len(vals), f"点数一致 {len(scale)}")

    # RC 时间常数：1k * 1n = 1us。PULSE 在 0 时刻上升、10us 回落。
    def at(t_target: float) -> tuple[float, float]:
        k = min(range(len(scale)), key=lambda i: abs(scale[i] - t_target))
        return scale[k], vals[k]

    t1, v1 = at(1e-6)
    print(f"  t={t1:.3e}s  V(OUT)={v1:.4f}V   (理论 0.632V)")
    ok(abs(v1 - 0.632) < 0.02, "RC 充电曲线与 τ=1us 相符（1τ 处 63.2%）")

    t2, v2 = at(5e-6)
    print(f"  t={t2:.3e}s  V(OUT)={v2:.4f}V   (理论 0.993V)")
    ok(abs(v2 - 0.993) < 0.01, "5τ 后基本稳定在 1V")

    t3, v3 = at(11e-6)
    print(f"  t={t3:.3e}s  V(OUT)={v3:.4f}V   (理论 0.368V，下降沿后 1τ)")
    ok(abs(v3 - 0.368) < 0.03, "下降沿后的放电也符合 τ")

    t4, v4 = at(19e-6)
    print(f"  t={t4:.3e}s  V(OUT)={v4:.4f}V   (理论 ~0V)")
    ok(abs(v4) < 0.01, "放电结束回到 0V")
    print("== 全部通过 ==")
    shutil.rmtree(proj.path, ignore_errors=True)


if __name__ == "__main__":
    main()
