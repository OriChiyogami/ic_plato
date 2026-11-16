"""生成示例工程（阶段 1/2/3），全部通过公开 HTTP 接口完成。

用法：先启动后端，然后 python tools/make_examples.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from ai_client import Client  # noqa: E402


def new(c: Client, name: str) -> int:
    c.new_project(name)
    c.set_policy(topology="auto")   # 脚本扮演"已获授权的 AI"
    return c.circuit(with_view=False)["project"]["version"]


def rc(c: Client) -> None:
    v = new(c, "01_rc_lowpass")
    ops = [
        {"op": "add_device", "type": "V", "name": "V1",
         "params": {"waveform": "pulse", "v1": "0", "v2": "1", "td": "0",
                    "tr": "1p", "tf": "1p", "pw": "10u", "per": "20u"},
         "layout": {"x": 160, "y": 300}},
        {"op": "add_device", "type": "R", "name": "R1", "params": {"r": "1k"},
         "layout": {"x": 360, "y": 180}},
        {"op": "add_device", "type": "C", "name": "C1", "params": {"c": "1n"},
         "layout": {"x": 560, "y": 300}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 360, "y": 420}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "p"},
         "to": {"device": "R1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "R1", "pin": "2"},
         "to": {"device": "C1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "C1", "pin": "2"},
         "to": {"device": "GND1", "pin": "0"}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "n"},
         "to": {"device": "GND1", "pin": "0"}, "waypoints": [[160, 380], [360, 380]]},
        {"op": "add_label", "text": "OUT", "x": 360, "y": 210},
        {"op": "add_label", "text": "IN", "x": 160, "y": 270},
        {"op": "set_sim", "analysis": "tran", "tran_step": "10n", "tran_stop": "20u",
         "corner": "tt"},
    ]
    r = c.apply_or_raise(ops, base_version=v, note="搭建 RC 低通示例")
    print("01_rc_lowpass →", r["status"], r["diff"]["summary"])
    _report(c, "01_rc_lowpass")


def inverter(c: Client) -> None:
    v = new(c, "02_cmos_inverter")
    lib = next(l for l in c._call("GET", "/api/libraries")["libraries"]
               if l["id"] == "lib_predictive28")
    def model(name: str) -> dict:
        ent = next(d for d in lib["descriptor"]["devices"] if d["model"] == name)
        return {"library_id": lib["id"], "model": name, "entry_id": ent["entry_id"]}

    ops = [
        {"op": "add_device", "type": "V", "name": "VDD",
         "params": {"waveform": "dc", "dc": "1.0"}, "layout": {"x": 200, "y": 300}},
        {"op": "add_device", "type": "V", "name": "VIN",
         "params": {"waveform": "pulse", "v1": "0", "v2": "1.0", "td": "0",
                    "tr": "20p", "tf": "20p", "pw": "2n", "per": "4n"},
         "layout": {"x": 100, "y": 520}},
        {"op": "add_device", "type": "PMOS", "name": "MP",
         "params": {"w": "2u", "l": "30n"}, "model": model("pch28"),
         "layout": {"x": 520, "y": 240, "rot": 180, "mirror": True}},
        {"op": "add_device", "type": "NMOS", "name": "MN",
         "params": {"w": "1u", "l": "30n"}, "model": model("nch28"),
         "layout": {"x": 520, "y": 420}},
        {"op": "add_device", "type": "C", "name": "CL", "params": {"c": "10f"},
         "layout": {"x": 700, "y": 330}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 200, "y": 380}},
        {"op": "add_device", "type": "GND", "name": "GND2", "layout": {"x": 760, "y": 680}},

        # 电源/地母线（显式几何，与手绘一致）
        {"op": "add_wire", "points": [[200, 270], [200, 120], [560, 120]]},
        {"op": "add_wire", "points": [[520, 120], [520, 200]]},
        {"op": "add_wire", "points": [[560, 120], [560, 240]]},
        {"op": "add_wire", "points": [[200, 330], [200, 380]]},
        {"op": "add_wire", "points": [[520, 620], [760, 620], [760, 680]]},
        {"op": "add_wire", "points": [[520, 460], [520, 620]]},
        {"op": "add_wire", "points": [[560, 420], [560, 620]]},
        {"op": "add_wire", "points": [[700, 360], [700, 620]]},
        {"op": "add_wire", "points": [[100, 550], [100, 620], [520, 620]]},

        # 栅极与输出
        {"op": "connect_pins", "from": {"device": "MP", "pin": "G"},
         "to": {"device": "MN", "pin": "G"}},
        {"op": "connect_pins", "from": {"device": "VIN", "pin": "p"},
         "to": {"device": "MN", "pin": "G"}},
        {"op": "connect_pins", "from": {"device": "MP", "pin": "D"},
         "to": {"device": "MN", "pin": "D"}},
        {"op": "connect_pins", "from": {"device": "CL", "pin": "1"},
         "to": {"device": "MP", "pin": "D"}},

        {"op": "add_label", "text": "OUT", "x": 520, "y": 330},
        {"op": "add_label", "text": "IN", "x": 300, "y": 470},
        {"op": "add_label", "text": "VDD", "x": 400, "y": 120},
        {"op": "set_sim", "analysis": "tran", "tran_step": "10p", "tran_stop": "4n",
         "corner": "tt"},
    ]
    r = c.apply_or_raise(ops, base_version=v, note="搭建 CMOS 反相器示例")
    print("02_cmos_inverter →", r["status"], r["diff"]["summary"])
    _report(c, "02_cmos_inverter")


def latch(c: Client) -> None:
    """阶段 3：从 cells_28nm.lib 的副本导入 CMOS 锁存器（.subckt 展开为晶体管级）。"""
    v = new(c, "03_cmos_latch")
    r = c._call("POST", "/api/import/subckt", {
        "library_id": "lib_cells_28nm", "subckt": "latch", "base_version": v,
        "port_labels": {"vdd": "VDD", "vss": "0", "q": "Q", "d": "D", "clk": "CLK"},
    })
    print("03_cmos_latch →", r["status"], f"{r['devices']} 器件 / {r['nets']} 网络")
    for note in r["notes"]:
        print("   ", note)

    # 导入后加三个理想源：用同名网名标签接入，避免长走线穿过器件
    cur = c.circuit(with_view=False)
    v2 = cur["project"]["version"]
    ops = [
        {"op": "add_device", "type": "V", "name": "VDD",
         "params": {"waveform": "dc", "dc": "1.0"}, "layout": {"x": 100, "y": 200}},
        {"op": "add_device", "type": "V", "name": "VCLK",
         "params": {"waveform": "pulse", "v1": "0", "v2": "1.0", "td": "0",
                    "tr": "20p", "tf": "20p", "pw": "1n", "per": "2n"},
         "layout": {"x": 100, "y": 400}},
        {"op": "add_device", "type": "V", "name": "VD",
         "params": {"waveform": "pulse", "v1": "0", "v2": "1.0", "td": "0.25n",
                    "tr": "20p", "tf": "20p", "pw": "1.6n", "per": "4n"},
         "layout": {"x": 100, "y": 600}},
        {"op": "add_wire", "points": [[100, 170], [100, 120]]},
        {"op": "add_label", "text": "VDD", "x": 100, "y": 120},
        {"op": "add_wire", "points": [[100, 230], [100, 270]]},
        {"op": "add_label", "text": "0", "x": 100, "y": 270},
        {"op": "add_wire", "points": [[100, 370], [100, 330]]},
        {"op": "add_label", "text": "CLK", "x": 100, "y": 330},
        {"op": "add_wire", "points": [[100, 430], [100, 470]]},
        {"op": "add_label", "text": "0", "x": 100, "y": 470},
        {"op": "add_wire", "points": [[100, 570], [100, 530]]},
        {"op": "add_label", "text": "D", "x": 100, "y": 530},
        {"op": "add_wire", "points": [[100, 630], [100, 670]]},
        {"op": "add_label", "text": "0", "x": 100, "y": 670},
        {"op": "set_sim", "analysis": "tran", "tran_step": "5p", "tran_stop": "4n",
         "corner": "tt"},
    ]
    r2 = c.apply_or_raise(ops, base_version=v2, note="为锁存器接上激励")
    print("   加激励 →", r2["status"], r2["diff"]["summary"])
    _report(c, "03_cmos_latch")


def rc_ac(c: Client) -> None:
    """AC 分析示例：同一个 RC，但源带 AC 幅度。"""
    v = new(c, "04_rc_ac")
    ops = [
        {"op": "add_device", "type": "V", "name": "V1",
         "params": {"waveform": "dc", "dc": "0", "ac": "1"},
         "layout": {"x": 160, "y": 300}},
        {"op": "add_device", "type": "R", "name": "R1", "params": {"r": "1k"},
         "layout": {"x": 360, "y": 180}},
        {"op": "add_device", "type": "C", "name": "C1", "params": {"c": "1n"},
         "layout": {"x": 560, "y": 300}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 360, "y": 420}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "p"},
         "to": {"device": "R1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "R1", "pin": "2"},
         "to": {"device": "C1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "C1", "pin": "2"},
         "to": {"device": "GND1", "pin": "0"}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "n"},
         "to": {"device": "GND1", "pin": "0"}, "waypoints": [[160, 380], [360, 380]]},
        {"op": "add_label", "text": "OUT", "x": 360, "y": 210},
        {"op": "add_label", "text": "IN", "x": 160, "y": 270},
        {"op": "set_sim", "analysis": "ac", "ac_fstart": "1k", "ac_fstop": "100Meg",
         "ac_dec": 20, "corner": "tt"},
    ]
    r = c.apply_or_raise(ops, base_version=v, note="RC 低通 AC 示例")
    print("04_rc_ac →", r["status"], r["diff"]["summary"])
    _report(c, "04_rc_ac")


def prbs(bits: int = 64, seed: int = 7) -> list[int]:
    """确定性伪随机比特序列（LFSR），用于做眼图。"""
    reg = seed
    out = []
    for _ in range(bits):
        out.append(reg & 1)
        bit = ((reg >> 6) ^ (reg >> 5)) & 1
        reg = ((reg << 1) | bit) & 0x7F
    return out


def tx_eye(c: Client) -> None:
    """PRBS 驱动 + CMOS 反相器：用来观察发射机输出眼图。"""
    v = new(c, "05_tx_eye")
    ui, ramp, nbits = 100e-12, 15e-12, 64
    seq = prbs(nbits)
    pts: list[tuple[float, float]] = [(0.0, float(seq[0]))]
    for i in range(1, nbits):
        t = i * ui
        if seq[i] != seq[i - 1]:
            pts.append((t - ramp / 2, float(seq[i - 1])))
            pts.append((t + ramp / 2, float(seq[i])))
    pts.append((nbits * ui, float(seq[-1])))
    pwl = " ".join(f"{t:.4g} {v:.1f}" for t, v in pts)

    lib = next(l for l in c._call("GET", "/api/libraries")["libraries"]
               if l["id"] == "lib_predictive28")
    def model(name: str) -> dict:
        ent = next(d for d in lib["descriptor"]["devices"] if d["model"] == name)
        return {"library_id": lib["id"], "model": name, "entry_id": ent["entry_id"]}

    ops = [
        {"op": "add_device", "type": "V", "name": "VDD",
         "params": {"waveform": "dc", "dc": "1.0"}, "layout": {"x": 200, "y": 300}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 200, "y": 380}},
        {"op": "add_device", "type": "V", "name": "VDATA",
         "params": {"waveform": "pwl", "pwl": pwl}, "layout": {"x": 100, "y": 520}},
        {"op": "add_device", "type": "PMOS", "name": "MP",
         "params": {"w": "4u", "l": "30n"}, "model": model("pch28"),
         "layout": {"x": 520, "y": 240, "rot": 180, "mirror": True}},
        {"op": "add_device", "type": "NMOS", "name": "MN",
         "params": {"w": "2u", "l": "30n"}, "model": model("nch28"),
         "layout": {"x": 520, "y": 420}},
        {"op": "add_device", "type": "C", "name": "CL", "params": {"c": "10f"},
         "layout": {"x": 700, "y": 330}},
        {"op": "add_wire", "points": [[200, 270], [200, 120], [560, 120]]},
        {"op": "add_wire", "points": [[520, 120], [520, 200]]},
        {"op": "add_wire", "points": [[560, 120], [560, 240]]},
        {"op": "add_wire", "points": [[200, 330], [200, 380]]},
        {"op": "add_wire", "points": [[520, 620], [760, 620], [760, 680]]},
        {"op": "add_wire", "points": [[520, 460], [520, 620]]},
        {"op": "add_wire", "points": [[560, 420], [560, 620]]},
        {"op": "add_wire", "points": [[700, 360], [700, 620]]},
        {"op": "add_wire", "points": [[100, 550], [100, 620], [520, 620]]},
        {"op": "add_device", "type": "GND", "name": "GND2", "layout": {"x": 760, "y": 680}},
        {"op": "connect_pins", "from": {"device": "MP", "pin": "G"},
         "to": {"device": "MN", "pin": "G"}},
        {"op": "connect_pins", "from": {"device": "VDATA", "pin": "p"},
         "to": {"device": "MN", "pin": "G"}},
        {"op": "connect_pins", "from": {"device": "MP", "pin": "D"},
         "to": {"device": "MN", "pin": "D"}},
        {"op": "connect_pins", "from": {"device": "CL", "pin": "1"},
         "to": {"device": "MP", "pin": "D"}},
        {"op": "add_label", "text": "OUT", "x": 520, "y": 330},
        {"op": "add_label", "text": "IN", "x": 300, "y": 470},
        {"op": "add_label", "text": "VDD", "x": 400, "y": 120},
        {"op": "set_sim", "analysis": "tran", "tran_step": "2p", "tran_stop": "6.4n",
         "corner": "tt"},
    ]
    r = c.apply_or_raise(ops, base_version=v, note="PRBS 发射机眼图示例")
    print("05_tx_eye →", r["status"], r["diff"]["summary"])
    _report(c, "05_tx_eye")


def _report(c: Client, name: str) -> None:
    nets = c.nets()
    print("   网络:", [(n["name"], len(n["pins"])) for n in nets])
    errs = [d for d in c.diagnostics() if d["level"] == "error"]
    warns = [d for d in c.diagnostics() if d["level"] == "warning"]
    print("   错误:", [e["message"] for e in errs] or "无")
    if warns:
        print("   警告:", [w["message"] for w in warns])


if __name__ == "__main__":
    cl = Client()
    rc(cl)
    inverter(cl)
    latch(cl)
    rc_ac(cl)
    tx_eye(cl)
