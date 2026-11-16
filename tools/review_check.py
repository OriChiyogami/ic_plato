"""验证 AI 修改的双图审阅：前后电路、差异高亮、两边分别仿真。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from desktop.core import Workspace, store  # noqa: E402
from desktop.review import ReviewDialog  # noqa: E402

OUT = ROOT / "evidence"
RES: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RES.append((name, bool(ok), detail))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f" — {detail}" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ws = Workspace()
    for p in ws.projects():
        if p["name"].startswith("02_"):
            ws.open_project(p["id"])
            break
    proj = store.require()
    mn = next(d for d in proj.doc.devices if d.name == "MN")

    ops = [
        {"op": "update_device", "device_id": mn.id, "params": {"w": "4u"}},
        {"op": "add_device", "type": "R", "name": "R9", "params": {"r": "10k"},
         "layout": {"x": 880, "y": 300}},
        {"op": "connect_pins", "from": {"device": "R9", "pin": "1"},
         "to": {"device": "MP", "pin": "D"}},
        {"op": "connect_pins", "from": {"device": "R9", "pin": "2"},
         "to": {"device": "CL", "pin": "2"}},
    ]
    rid = "rev_test_1"
    proj.pending_reviews[rid] = {
        "id": rid, "author": "ai", "ops": ops, "summary": "调宽 MN，并在输出加 10k 负载",
        "base_version": proj.version, "created": "now", "classes": ["param", "topology"],
    }

    dlg = ReviewDialog(ws, proj.pending_reviews[rid])
    dlg.show()
    pump(900)
    check("窗口打开", dlg.isVisible())
    check("差异表有内容", dlg.table.rowCount() >= 3, f"{dlg.table.rowCount()} 行")
    check("右侧显示提案电路", dlg.proposed is not None and len(dlg.proposed.devices) == len(proj.doc.devices) + 1,
          f"{len(proj.doc.devices)} → {len(dlg.proposed.devices) if dlg.proposed else '?'}")
    hl = dlg.right.canvas.highlight
    check("新增器件被标绿", len(hl.get("added", set())) >= 1, str(hl.get("added")))
    check("修改器件被标黄", len(hl.get("changed", set())) >= 1, str(hl.get("changed")))
    dlg.grab().save(str(OUT / "72_review_diff.png"))

    # 两边各跑一次 OP
    dlg.left.run("op", dlg._on_result)
    for _ in range(200):
        pump(120)
        if dlg.left.result is not None:
            break
    check("左侧 OP 完成", dlg.left.result is not None and dlg.left.result.get("analysis") == "op",
          dlg.left.status.text())

    dlg.right.run("op", dlg._on_result)
    for _ in range(200):
        pump(120)
        if dlg.right.result is not None:
            break
    check("右侧 OP 完成", dlg.right.result is not None and dlg.right.result.get("analysis") == "op",
          dlg.right.status.text())

    if dlg.left.result and dlg.right.result:
        def vout(res):
            return next((v["v"] for v in (res.get("op") or {}).get("nodes", {}).values()
                         if v["name"] == "V(OUT)"), None)
        check("两侧结果可分别读取",
              vout(dlg.left.result) is not None and vout(dlg.right.result) is not None,
              f"{vout(dlg.left.result):.3f} V vs {vout(dlg.right.result):.3f} V")
    dlg.grab().save(str(OUT / "73_review_op.png"))

    # 右侧跑瞬态，看波形区
    dlg.right.run("tran", dlg._on_result)
    for _ in range(300):
        pump(120)
        if dlg.right.result is not None and dlg.right.result.get("analysis") == "tran":
            break
    check("右侧瞬态完成并显示波形", dlg.wave.isVisible(), dlg.wave_title.text())
    dlg.grab().save(str(OUT / "74_review_tran.png"))

    # 放弃，不应改变电路
    before = len(store.require().doc.devices)
    dlg._close(False)
    pump(300)
    after = len(store.require().doc.devices)
    check("放弃后电路不变", before == after, f"{before} → {after}")
    check("待审列表已清空", not store.require().pending_reviews)

    ok = sum(1 for _n, o, _d in RES if o)
    print(f"\n{ok}/{len(RES)} 项通过")


if __name__ == "__main__":
    main()
