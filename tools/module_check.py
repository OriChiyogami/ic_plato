"""验证「电路封装成模块 + 放置模块实例 + 网表 .subckt + 仿真」整条链路。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from app.modules import package, port_candidates, save_module  # noqa: E402

from desktop.core import Workspace  # noqa: E402

RES: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RES.append((name, bool(ok), detail))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f" — {detail}" if detail else ""))


def wait(ws: Workspace, run_id: str, timeout: float = 60) -> dict:
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        info = ws.sim_info(run_id)
        if info and info["status"] in ("done", "failed", "cancelled"):
            return info
        time.sleep(0.15)
    return {"status": "timeout"}


def main() -> None:
    ws = Workspace()
    for p in ws.projects():
        if p["name"].startswith("02_"):
            ws.open_project(p["id"])
            break

    doc = ws.doc
    inner = [d.id for d in doc.devices if d.type not in ("V", "I", "GND")]
    cands = port_candidates(doc, inner)
    print("  候选引脚:", [(c["spice"], c["default"]) for c in cands])
    ports = [c["id"] for c in cands if c["default"]]
    mod = package(doc, "cmos_inverter", inner, ports)
    path = save_module(mod)
    print("  模块文件:", path.name)
    print("  ---- subckt ----")
    for ln in mod["subckt"].splitlines():
        print("   ", ln)

    check("封装出 .subckt", mod["subckt"].startswith(".subckt cmos_inverter"))
    check("端口数量正确", len(mod["pins"]) == len(ports), str([p["name"] for p in mod["pins"]]))
    check("模块包含 3 个器件", mod["subckt"].count("\n") >= 4, f"{len(mod['subckt'].splitlines())} 行")

    # 新工程里放一个模块实例，接上源，再仿真
    ws.new_project("zz_module_demo")
    ops = [
        {"op": "add_device", "type": "V", "name": "VDD",
         "params": {"waveform": "dc", "dc": "1.0"}, "layout": {"x": 160, "y": 240}},
        {"op": "add_device", "type": "V", "name": "VIN",
         "params": {"waveform": "dc", "dc": "0"}, "layout": {"x": 160, "y": 460}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 160, "y": 560}},
        {"op": "add_block", "module": mod, "name": "XINV", "layout": {"x": 520, "y": 350}},
    ]
    ws.apply(ops, "放模块实例")
    blk = next(d for d in ws.doc.devices if d.name == "XINV")
    pins = blk.pin_positions()
    print("  模块引脚:", {k: (round(v[0]), round(v[1])) for k, v in pins.items()})

    # 连线：VDD→VDD 脚，VIN→IN 脚，GND→VDD 源的地
    ws.apply([
        {"op": "connect_pins", "from": {"device": "VDD", "pin": "p"}, "to": {"device": "XINV", "pin": "VDD"}},
        {"op": "connect_pins", "from": {"device": "VIN", "pin": "p"}, "to": {"device": "XINV", "pin": "IN"}},
        {"op": "connect_pins", "from": {"device": "VDD", "pin": "n"}, "to": {"device": "GND1", "pin": "0"}},
        {"op": "connect_pins", "from": {"device": "VIN", "pin": "n"}, "to": {"device": "GND1", "pin": "0"},
         "waypoints": [[160, 520], [160, 560]]},
        {"op": "add_label", "text": "OUT", "x": pins["OUT"][0], "y": pins["OUT"][1]},
    ], "接源")

    nl = ws.netlist()["text"]
    check("网表包含 .subckt 定义", ".subckt cmos_inverter" in nl)
    xline = next((ln for ln in nl.splitlines() if ln.startswith("XINV ")), "")
    check("网表包含模块实例行", bool(xline), xline)

    errs = [d.message for d in ws.view().diagnostics if d.level == "error"]
    check("电路无错误", not errs, str(errs[:2]))

    run_id = ws.start_sim("op", {})
    info = wait(ws, run_id)
    check("模块电路可仿真", info.get("status") == "done", info.get("error", "")[:120])
    if info.get("status") == "done":
        res = ws.sim_result(run_id) or {}
        vout = next((v["v"] for v in (res.get("op") or {}).get("nodes", {}).values()
                     if v["name"] == "V(OUT)"), None)
        check("工作点合理（输入 0 → 输出高）", vout is not None and vout > 0.99,
              f"{vout:.4f} V" if vout is not None else "无")

    ok = sum(1 for _n, o, _d in RES if o)
    print(f"\n{ok}/{len(RES)} 项通过")


if __name__ == "__main__":
    main()
