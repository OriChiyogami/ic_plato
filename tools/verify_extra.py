"""补充验证：保存/重开、终止仿真、点击支路加波形。"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))
from ai_client import Client  # noqa: E402

OUT = ROOT / "evidence"
URL = "http://127.0.0.1:8017/"


def main() -> None:
    c = Client()
    projs = c._call("GET", "/api/projects")["projects"]
    rc = next(p for p in projs if p["name"].startswith("01_rc"))
    latch = next(p for p in projs if p["name"].startswith("03_"))

    print("== 1. 保存 / 重新打开 ==")
    c._call("POST", f"/api/projects/{rc['id']}/open")
    before = c.circuit()
    c._call("POST", f"/api/projects/{latch['id']}/open")
    c._call("POST", f"/api/projects/{rc['id']}/open")
    after = c.circuit()
    same = before["electrical_hash"] == after["electrical_hash"]
    same_layout = all(
        a["layout"] == b["layout"] and a["params"] == b["params"]
        for a, b in zip(
            sorted(before["doc"]["devices"], key=lambda d: d["id"]),
            sorted(after["doc"]["devices"], key=lambda d: d["id"]),
        )
    )
    print(f"  [{'PASS' if same else 'FAIL'}] 重开后电气一致（hash {before['electrical_hash'][:10]}）")
    print(f"  [{'PASS' if same_layout else 'FAIL'}] 重开后布局与参数一致")
    print(f"  [{'PASS' if len(before['doc']['wires']) == len(after['doc']['wires']) else 'FAIL'}] "
          f"导线数量一致（{len(after['doc']['wires'])} 条）")

    print("== 2. 后台运行 + 终止 ==")
    c._call("POST", f"/api/projects/{latch['id']}/open")
    r = c.simulate("tran", {"tran_step": "0.1p", "tran_stop": "1"})   # 故意极长
    t0 = time.time()
    st = None
    while time.time() - t0 < 5:
        st = c.run_status(r["run_id"])["status"]
        if st == "running":
            break
        time.sleep(0.2)
    print("  启动后状态:", st)
    cancelled = c.cancel(r["run_id"])
    time.sleep(1.2)
    info = c.run_status(r["run_id"])
    print(f"  [{'PASS' if info['status'] == 'cancelled' else 'FAIL'}] 终止成功（status={info['status']}）")

    print("== 3. 点击支路加入波形（界面） ==")
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        pg = b.new_page(viewport={"width": 1600, "height": 1000})
        errs: list[str] = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(800)
        # 打开 RC 工程并跑一次瞬态
        sel = pg.locator("select.proj-select")
        target = next(o for o in sel.locator("option").all_inner_texts() if o.startswith("01_rc"))
        sel.select_option(label=target)
        pg.wait_for_timeout(1000)
        pg.get_by_role("button", name="仿真").first.click()
        pg.get_by_role("button", name="瞬态").click()
        pg.get_by_role("button", name="运行仿真").click()
        pg.wait_for_timeout(3500)
        # 取消所有勾选，再点导线加波形
        for _ in range(12):
            n = pg.locator(".series-item input:checked").count()
            if n == 0:
                break
            pg.locator(".series-item input:checked").first.click()
            pg.wait_for_timeout(120)
        unchecked_before = pg.locator(".series-item input:checked").count()
        # 点中 R1（器件名），用属性面板的"查看电流波形"加入支路波形
        pg.locator("svg text").filter(has_text="R1").first.click()
        pg.wait_for_timeout(700)
        btn = pg.locator("button", has_text="查看电流波形").first
        clicked = False
        if btn.count():
            btn.click()
            clicked = True
            pg.wait_for_timeout(500)
        checked_after = pg.locator(".series-item input:checked").count()
        pg.screenshot(path=str(OUT / "31_add_wave_from_wire.png"))
        print(f"  点击前勾选 {unchecked_before} 条，点击导线后 {checked_after} 条（按钮存在={clicked}）")
        print(f"  [{'PASS' if checked_after > unchecked_before else 'FAIL'}] 可从原理图支路添加波形")
        print("  页面错误:", errs or "无")
        b.close()


if __name__ == "__main__":
    main()
