"""界面端到端检查：真实点击/输入，验证原理图编辑、OP 标注、波形与 API 一致性。

用法：python tools/ui_check.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

OUT = Path(__file__).resolve().parents[1] / "evidence"
URL = "http://127.0.0.1:8017/"


def api(path: str, method: str = "GET", body: dict | None = None) -> dict:
    req = urllib.request.Request(
        URL.rstrip("/") + path,
        data=json.dumps(body).encode() if body else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())


def pick_project(pg: Page, prefix: str) -> None:
    sel = pg.locator("select.proj-select")
    opts = sel.locator("option").all_inner_texts()
    target = next((o for o in opts if o.startswith(prefix)), None)
    if target is None:
        raise RuntimeError(f"找不到工程 {prefix}，实际有: {opts}")
    sel.select_option(label=target)
    pg.wait_for_timeout(1000)


def run_and_wait(pg: Page, analysis: str, shot: str) -> None:
    pg.get_by_role("button", name="仿真").first.click()
    pg.wait_for_timeout(300)
    label = {"op": "OP 工作点", "tran": "瞬态", "ac": "AC 小信号"}[analysis]
    pg.get_by_role("button", name=label).click()
    pg.wait_for_timeout(200)
    pg.get_by_role("button", name="运行仿真").click()
    # 等状态变成 done/failed
    for _ in range(160):
        txt = pg.locator(".status-box").first.inner_text() if pg.locator(".status-box").count() else ""
        if "done" in txt or "failed" in txt:
            break
        pg.wait_for_timeout(250)
    try:
        pg.locator(".dock, .status-box").first.wait_for(timeout=15000)
    except Exception:
        pass
    pg.wait_for_timeout(900)
    pg.screenshot(path=str(OUT / shot))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        pg = b.new_page(viewport={"width": 1600, "height": 1000})
        errs: list[str] = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(800)

        # ---- 阶段 2：反相器 OP ----
        pick_project(pg, "02_cmos_inverter")
        pg.screenshot(path=str(OUT / "10_inverter_schematic.png"))
        run_and_wait(pg, "op", "11_inverter_op.png")
        print("OP 结果:", pg.locator(".status-box").first.inner_text().replace("\n", " | ")[:200])

        # ---- 阶段 2：瞬态 + 波形 ----
        run_and_wait(pg, "tran", "12_inverter_tran.png")

        # ---- 点击器件看属性（用精确文本，避免命中左侧器件面板）----
        pg.locator("svg text").filter(has_text="MN").first.click()
        pg.wait_for_timeout(600)
        pg.screenshot(path=str(OUT / "13_device_props.png"))

        # ---- 通过界面把 W 从 1u 改成 3u ----
        before = api("/api/ai/query?kind=devices")
        mn_before = next(d for d in before["devices"] if d["name"] == "MN")
        wfield = pg.locator(".field", has_text="Width W").locator("input").first
        wfield.fill("3u")
        wfield.press("Enter")
        pg.wait_for_timeout(900)
        after = api("/api/ai/query?kind=devices")
        mn_after = next(d for d in after["devices"] if d["name"] == "MN")
        print("界面改 W:", mn_before["params"].get("w"), "->", mn_after["params"].get("w"))
        pg.screenshot(path=str(OUT / "14_after_width_edit.png"))

        # ---- 网表应自动跟随 ----
        nl = api("/api/netlist")["text"]
        line = [l for l in nl.splitlines() if l.startswith("MN ")][0]
        print("网表器件行:", line)
        assert "W=3u" in line, "网表没有跟随界面修改"

        # ---- AI 接口做同样修改，验证一致 ----
        ver = api("/api/ai/circuit?include_view=false")["project"]["version"]
        r = api("/api/ai/apply", "POST", {
            "base_version": ver,
            "ops": [{"op": "update_device",
                     "device_id": mn_after["id"], "params": {"w": "1u"}}],
            "author": "ai", "note": "AI 改回 1u",
        })
        assert r["status"] == "applied", r
        nl2 = api("/api/netlist")["text"]
        line2 = [l for l in nl2.splitlines() if l.startswith("MN ")][0]
        print("AI 改回后:", line2)
        assert "W=1u" in line2

        # ---- 版本冲突检测 ----
        try:
            api("/api/ai/apply", "POST", {
                "base_version": ver,
                "ops": [{"op": "update_device", "device_id": mn_after["id"],
                         "params": {"w": "5u"}}],
                "author": "ai",
            })
            print("FAIL: 过期版本竟然被接受")
        except urllib.error.HTTPError as e:
            print("版本冲突检测:", e.code, json.loads(e.read().decode())["detail"]["code"])

        # ---- 历史与差异 ----
        pg.get_by_role("button", name="历史").first.click()
        pg.wait_for_timeout(700)
        pg.screenshot(path=str(OUT / "15_history.png"))

        # ---- 阶段 1：RC 瞬态 ----
        pick_project(pg, "01_rc_lowpass")
        pg.wait_for_timeout(800)
        run_and_wait(pg, "tran", "16_rc_tran.png")
        pg.locator(".wave-panel").screenshot(path=str(OUT / "17_rc_wave_zoom.png"))

        # ---- 阶段 3：锁存器瞬态 ----
        pick_project(pg, "03_cmos_latch")
        pg.wait_for_timeout(800)
        pg.screenshot(path=str(OUT / "20_latch_schematic.png"))
        run_and_wait(pg, "tran", "21_latch_tran.png")
        pg.locator(".wave-panel").screenshot(path=str(OUT / "22_latch_wave_zoom.png"))

        print("页面错误:", errs or "无")
        b.close()


if __name__ == "__main__":
    main()
