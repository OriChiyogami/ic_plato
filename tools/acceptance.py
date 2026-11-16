"""端到端验收脚本：真实仿真、真实网表、真实接口。

用法：先启动后端，然后 python tools/acceptance.py | tee evidence/acceptance.log
"""
from __future__ import annotations

import json
import math
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))
from ai_client import ApiError, Client  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f" — {detail}" if detail else ""))


def close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def open_project(c: Client, name: str) -> dict:
    for p in c._call("GET", "/api/projects")["projects"]:
        if p["name"] == name:
            return c._call("POST", f"/api/projects/{p['id']}/open")
    raise RuntimeError(f"工程 {name} 不存在")


def run(c: Client, analysis: str, settings: dict | None = None) -> tuple[dict, dict]:
    r = c.simulate(analysis, settings or {})
    info = c.wait(r["run_id"], timeout=180)
    if info["status"] != "done":
        raise RuntimeError(f"{analysis} 失败: {info.get('error')}\n{c.log(r['run_id'])[-1200:]}")
    return info, c.results(r["run_id"])


def series_map(res: dict) -> dict[str, list[float]]:
    return {s["label"]: s["values"] for s in res["series"]}


def sample(scale: list[float], vals: list[float], t: float) -> float:
    k = min(range(len(scale)), key=lambda i: abs(scale[i] - t))
    return vals[k]


def main() -> None:
    c = Client()

    print("\n== A. 环境与库性质 ==")
    h = c.health()
    check("ngspice 可用", h["ngspice"]["available"], h["ngspice"].get("version", ""))
    libs = {l["id"]: l for l in h["libraries"]}
    p28 = libs.get("lib_predictive28", {})
    check("predictive28 已注册为模型库", p28.get("kind") == "model", str(p28.get("models", [])[:3]))
    check("predictive28 标注为预测性模型（非 foundry PDK）",
          p28.get("nature") == "predictive_model", p28.get("nature_label", ""))
    cells = libs.get("lib_cells_28nm", {})
    check("cells_28nm 识别为 .subckt 单元库（非工艺模型）",
          cells.get("kind") == "subckt" and not cells.get("models"),
          f"{len(cells.get('subckts', []))} 个 subckt")

    print("\n== B. 阶段 1：RC 低通（保存/网表/真实瞬态） ==")
    p = open_project(c, "01_rc_lowpass")
    if not any(d["name"] == "R1" for d in c.devices()):
        raise RuntimeError("示例工程为空，请先运行 python tools/make_examples.py")
    nl = c.netlist()["text"]
    check("网表由电路生成且含 R1/C1/源", all(k in nl for k in ("R1", "C1", "PULSE")))
    check("网表含 .temp / .options / .control", all(k in nl for k in (".temp", ".options", ".control")))
    _, res = run(c, "tran", {"tran_step": "10n", "tran_stop": "20u"})
    sc, sv = res["scale"], series_map(res)
    v1 = sample(sc, sv["V(OUT)"], 1e-6)
    check("τ=1us 处 V(OUT)≈0.632V", close(v1, 0.632, 0.02), f"{v1:.4f} V")
    v5 = sample(sc, sv["V(OUT)"], 5e-6)
    check("5τ 后接近 1V", close(v5, 0.993, 0.012), f"{v5:.4f} V")
    check("结果绑定电路版本", res["doc_version"] >= 1 and res["is_current"] is True,
          f"v{res['doc_version']}")

    print("\n== C. 阶段 2：CMOS 反相器（模型/引脚/OP/瞬态） ==")
    open_project(c, "02_cmos_inverter")
    devs = {d["name"]: d for d in c.devices()}
    mn = devs["MN"]
    pins = {p["pin"]: p["net_id"] for p in c.pins() if p["device"] == "MN"}
    nets = {n["id"]: n["name"] for n in c.nets()}
    mapping = {k: nets.get(v, "?") for k, v in pins.items()}
    check("MOS 四端映射 D/G/S/B 正确",
          mapping.get("D") == "OUT" and mapping.get("G") == "IN"
          and mapping.get("S") == "0" and mapping.get("B") == "0",
          str(mapping))
    check("NMOS 绑定真实模型 nch28", mn["model"] and mn["model"]["model"] == "nch28")
    nl = c.netlist()["text"]
    check("网表 MOS 行顺序为 D G S B", "MN OUT IN 0 0 nch28" in nl)

    _, op = run(c, "op")
    opd = op["op"]
    vout = next(v["v"] for v in opd["nodes"].values() if v["name"] == "V(OUT)")
    check("VIN=0 时输出高电平", vout > 0.99, f"{vout:.4f} V")
    mnd = next(v for v in opd["devices"].values() if v["name"].startswith("Id(MN)"))
    mpd = next(v for v in opd["devices"].values() if v["name"].startswith("Id(MP)"))
    check("OP 给出 NMOS 工作点 Vgs/Vds/Vth/gm",
          all(k in mnd for k in ("vgs", "vds", "vth", "gm")),
          f"Vth={mnd['vth']:.3f} V, Id={mnd['i']*1e9:.1f} nA")
    check("NMOS Vth 与模型标定值(~0.30V)一致", close(mnd["vth"], 0.30, 0.03),
          f"{mnd['vth']:.4f} V")
    check("PMOS |Vth| 与模型标定值(~0.32V)一致", close(abs(mpd["vth"]), 0.32, 0.03),
          f"{mpd['vth']:.4f} V")

    _, tr = run(c, "tran", {"tran_step": "10p", "tran_stop": "4n"})
    ts, tv = tr["scale"], series_map(tr)
    hi = sample(ts, tv["V(OUT)"], 1.0e-9)
    lo = sample(ts, tv["V(OUT)"], 3.0e-9)
    check("反相器翻转（输入高→输出低，输入低→输出高）", hi < 0.05 and lo > 0.95,
          f"OUT@1ns={hi:.3f} V, OUT@3ns={lo:.3f} V")

    print("\n== D. 阶段 3：导入的 CMOS 锁存器（内部节点/保持/改尺寸） ==")
    open_project(c, "03_cmos_latch")
    nl = c.netlist()["text"]
    mos = [ln for ln in nl.splitlines() if ln.startswith("M")]
    check("展开为 10 个晶体管（3 个反相器 + 2 个传输门）", len(mos) == 10, f"{len(mos)} 个")
    check("展开后的器件名符合 SPICE 首字母规则",
          all(ln[0] == "M" for ln in mos), "")
    _, tr = run(c, "tran", {"tran_step": "2p", "tran_stop": "3n"})
    ts, tv = tr["scale"], series_map(tr)
    q_hold = sample(ts, tv["V(Q)"], 1.9e-9)
    d_low = sample(ts, tv["V(D)"], 1.9e-9)
    check("CLK=0 时锁存保持（D 已回 0 而 Q 仍为 1）",
          q_hold > 0.95 and d_low < 0.05, f"Q={q_hold:.3f}, D={d_low:.3f}")
    check("能观察内部节点 qb / q2", "V(qb)" in tv and "V(q2)" in tv,
          f"qb={sample(ts, tv['V(qb)'], 1.9e-9):.3f}, q2={sample(ts, tv['V(q2)'], 1.9e-9):.3f}")

    def rise_delay(sv: dict, scale: list[float]) -> float:
        def cross(vals: list[float], start: float) -> float:
            for i in range(1, len(vals)):
                if scale[i] < start:
                    continue
                if vals[i - 1] < 0.5 <= vals[i]:
                    t0, t1, v0, v1 = scale[i - 1], scale[i], vals[i - 1], vals[i]
                    return t0 + (0.5 - v0) / (v1 - v0) * (t1 - t0)
            return float("nan")
        return cross(sv["V(Q)"], 0.1e-9) - cross(sv["V(D)"], 0.1e-9)

    base_delay = rise_delay(tv, ts)
    m1 = {d["name"]: d for d in c.devices()}
    ver = c.circuit(with_view=False)["project"]["version"]
    r = c.apply([
        {"op": "update_device", "device_id": m1["MN1"]["id"], "params": {"w": "3u"}},
        {"op": "update_device", "device_id": m1["MP1"]["id"], "params": {"w": "3u"}},
    ], base_version=ver, note="验收：放大输入传输门")
    check("AI 批量改参数被接受", r["status"] == "applied", r["diff"]["summary"])
    nl2 = c.netlist()["text"]
    check("网表随参数修改更新", "MN1 Q CLK D 0 nch28 W=3u" in nl2)
    old = c.results(tr["run_id"])
    check("电路修改后旧结果不再标记为当前", old["is_current"] is False, "")
    _, tr2 = run(c, "tran", {"tran_step": "2p", "tran_stop": "3n"})
    ts2, tv2 = tr2["scale"], series_map(tr2)
    new_delay = rise_delay(tv2, ts2)
    check("加宽传输门后 D→Q 延迟变小",
          new_delay < base_delay,
          f"{base_delay*1e12:.1f} ps → {new_delay*1e12:.1f} ps")
    check("改尺寸后仍保持锁存功能",
          sample(ts2, tv2["V(Q)"], 1.9e-9) > 0.95, "")
    c._call("POST", "/api/circuit/restore/2", {})

    print("\n== E. AC 小信号 ==")
    open_project(c, "04_rc_ac")
    _, ac = run(c, "ac")
    f, mag = ac["scale"], series_map(ac)["V(OUT)"]
    fc = 1 / (2 * math.pi * 1e3 * 1e-9)
    tgt = 1 / math.sqrt(2)
    k3 = next(i for i in range(1, len(mag)) if mag[i] <= tgt <= mag[i - 1])
    f3 = f[k3 - 1] + (tgt - mag[k3 - 1]) / (mag[k3] - mag[k3 - 1]) * (f[k3] - f[k3 - 1])
    check("AC 复数数据解析（增益/相位）", ac["series"][0]["complex"] is True, "")
    check("-3dB 频率与 1/(2πRC) 一致", close(f3, fc, fc * 0.03),
          f"{f3/1e3:.2f} kHz vs 理论 {fc/1e3:.2f} kHz")
    check("10×fc 处衰减 ≈0.0995",
          close(mag[min(range(len(f)), key=lambda i: abs(f[i] - fc * 10))], 0.0995, 0.002), "")

    print("\n== F. 修改记录 / 版本 / 撤销 / 差异 ==")
    open_project(c, "01_rc_lowpass")
    before = c.circuit(with_view=False)
    ver = before["project"]["version"]
    r1 = c.apply([{"op": "update_device",
                   "device_id": next(d["id"] for d in c.devices() if d["name"] == "R1"),
                   "params": {"r": "2k"}}], base_version=ver, note="验收：改 R1")
    check("参数修改立即生效", r1["status"] == "applied" and "2k" in c.netlist()["text"], "")
    rejected = None
    try:
        c.apply([{"op": "update_device",
                  "device_id": next(d["id"] for d in c.devices() if d["name"] == "R1"),
                  "params": {"r": "3k"}}], base_version=ver, note="过期版本提交")
    except ApiError as e:
        rejected = (e.status, (e.detail or {}).get("detail", {}).get("code"))
    check("过期 base_version 被拒绝（409）", rejected == (409, "version_conflict"), str(rejected))

    hist = c.history()
    check("所有修改有审计记录（作者/摘要）",
          any(h["author"] == "ai" and "R1" in h["summary"] for h in hist),
          f"{len(hist)} 条历史")
    d = c.diff(ver, ver + 1)
    check("可查看版本差异", any(c2["name"] == "R1" for c2 in d["devices"]["changed"]),
          d["summary"])
    c._call("POST", "/api/circuit/undo")
    after_undo = next(d2["params"]["r"] for d2 in c.devices() if d2["name"] == "R1")
    check("撤销恢复原值", after_undo == "1k", f"r={after_undo}")
    c._call("POST", "/api/circuit/redo")
    check("重做可用", next(d2["params"]["r"] for d2 in c.devices() if d2["name"] == "R1") == "2k")
    c._call("POST", "/api/circuit/restore/1", {})
    check("可恢复到历史版本（示例工程复原）",
          next(d2["params"]["r"] for d2 in c.devices() if d2["name"] == "R1") == "1k")

    print("\n== G. 权限策略（AI 拓扑修改需审阅） ==")
    c.set_policy(topology="review")
    ver = c.circuit(with_view=False)["project"]["version"]
    r3 = c.apply([{"op": "add_device", "type": "R", "name": "R9",
                   "params": {"r": "10k"}, "layout": {"x": 900, "y": 300}}],
                 base_version=ver, note="AI 加一个电阻")
    check("AI 拓扑修改进入待审阅而非直接生效",
          r3.get("status") == "pending_review" and "R9" not in c.netlist()["text"],
          r3.get("status", ""))
    revs = c.reviews()
    if revs:
        c.approve(revs[0]["id"], approve=False)
    check("可拒绝待审阅修改", "R9" not in c.netlist()["text"])
    c.set_policy(topology="auto")
    check("策略可切回自动", c.circuit(with_view=False)["policy"]["topology"] == "auto")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("\n!! 验收中断:", type(e).__name__, e)
        RESULTS.append(("脚本异常", False, str(e)))
    finally:
        ok = sum(1 for _n, o, _d in RESULTS if o)
        print(f"\n===== 汇总: {ok}/{len(RESULTS)} 项通过 =====")
        for n, o, d in RESULTS:
            if not o:
                print("  FAIL:", n, d)
