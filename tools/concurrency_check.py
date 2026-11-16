"""验收：后台仿真（不卡 UI）、并发批量、AI 入口说明。

运行：python tools/concurrency_check.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desktop.app import MainWindow  # noqa: E402
from desktop.core import Workspace  # noqa: E402

OUT = ROOT / "evidence"
OUT.mkdir(exist_ok=True)
app = QApplication.instance() or QApplication(sys.argv)

results: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((ok, name, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def pump(ms: int) -> None:
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.003)


print("== 1. 后台仿真：启动即返回，运行时可编辑 ==")
w = MainWindow()
w.show()
beat = {"last": time.perf_counter(), "worst": 0.0}
timer = QTimer()
timer.setInterval(50)
timer.timeout.connect(lambda: (
    beat.update(worst=max(beat["worst"], (time.perf_counter() - beat["last"]) * 1000),
                last=time.perf_counter())))
timer.start()
pump(900)
for i in range(w.proj_combo.count()):
    if str(w.proj_combo.itemText(i)).startswith("02_"):
        w.proj_combo.setCurrentIndex(i)
        break
pump(600)

beat.update(last=time.perf_counter(), worst=0.0)
t0 = time.perf_counter()
w._run("tran", {"tran_step": "2p", "tran_stop": "200n"})
click_ms = (time.perf_counter() - t0) * 1000
check("点击运行立即返回", click_ms < 200, f"{click_ms:.0f} ms")
check("任务在后台", w.job is not None and w.job.active, w.job.state if w.job else "-")

pump(120)
dev = next(d for d in w.ws.doc.devices if d.name == "MN")
new_w = "2.5u" if dev.params.get("w") != "2.5u" else "2u"
t1 = time.perf_counter()
w.apply_ops([{"op": "update_device", "device_id": dev.id,
              "params": {"w": new_w}}], "运行中改参数")
edit_ms = (time.perf_counter() - t1) * 1000
check("仿真进行中可改电路", edit_ms < 800, f"改参数 {edit_ms:.0f} ms")

while w.job and w.job.active and time.perf_counter() - t0 < 120:
    pump(50)
pump(500)
total_ms = (time.perf_counter() - t0) * 1000
check("仿真完成并出结果", bool(w.result), f"{total_ms:.0f} ms")
check("UI 全程无明显卡顿", beat["worst"] < 600, f"最大间隔 {beat['worst']:.0f} ms")
check("改过电路后结果标记为过期",
      bool(w.result) and w.result.get("is_current") is False,
      f"is_current={None if not w.result else w.result.get('is_current')}")

print("== 2. 并发批量：分析 × 工艺角 ==")
settings = {"tran_step": "10p", "tran_stop": "4n", "ac_start": "1k",
            "ac_stop": "100Meg", "temperature": 27}
ws = Workspace()
t0 = time.perf_counter()
b1 = ws.start_batch(["op", "tran"], ["tt", "ff", "ss"], settings, parallel=1)
while not b1.finished and time.perf_counter() - t0 < 180:
    time.sleep(0.05)
seq = time.perf_counter() - t0
t0 = time.perf_counter()
b3 = ws.start_batch(["op", "tran"], ["tt", "ff", "ss"], settings, parallel=3)
while not b3.finished and time.perf_counter() - t0 < 180:
    time.sleep(0.05)
par = time.perf_counter() - t0
check("6 组全部完成（并发 3）",
      sum(1 for r in b3.runs if r.state == "done") == 6,
      f"{sum(1 for r in b3.runs if r.state == 'done')}/6")
check("并发确实更快", par < seq, f"串行 {seq:.2f}s → 并发 {par:.2f}s")
check("每组都有指标", all(r.metric for r in b3.runs if r.state == "done"),
      b3.runs[0].metric)

print("== 3. 给 AI 的入口说明 ==")
from app.help import entry  # noqa: E402

e = entry()
check("接入说明含入口地址", "127.0.0.1:8017" in e["prompt"], e["base"])
check("接入说明指向分级 help", "/api/ai/help" in e["prompt"], "")
check("主题列表非空", len(e["topics"]) >= 8, ", ".join(e["topics"][:4]))

w.close()

print("== 汇总 ==")
ok = sum(1 for r in results if r[0])
print(f"{ok}/{len(results)} 项通过")
for good, name, detail in results:
    if not good:
        print(f"  FAIL: {name} — {detail}")
sys.exit(0 if ok == len(results) else 1)
