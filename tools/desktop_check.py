"""桌面版端到端检查：真实 Qt 控件 + 真实仿真。

用法：python tools/desktop_check.py
（会短暂弹出窗口，跑完自动关闭并保存截图到 evidence/）
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from desktop.app import MainWindow  # noqa: E402

OUT = ROOT / "evidence"
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f" — {detail}" if detail else ""))


def pump(ms: int = 120) -> None:
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def wait_until(fn, timeout: float = 30) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        QApplication.processEvents()
        if fn():
            return True
        time.sleep(0.05)
    return False


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    w = MainWindow()
    w.show()
    pump(1200)

    print("== 1. 启动与工程 ==")
    check("窗口标题包含工程名", "ic_plato" in w.windowTitle(), w.windowTitle())
    check("ngspice 可用", bool(w.ws.ngspice_info().get("available")),
          str(w.ws.ngspice_info().get("version")))
    check("AI 接口默认自动开启", wait_until(lambda: _port_open(), 10),
          w.ai_server.state)
    check("状态与端口一致", w.ai_server.state == "on", str(w.ai_server.status()))
    st = w._toggle_http()
    check("可以关闭接口", wait_until(lambda: not _port_open(), 8),
          f"{st['state']} / 端口已关")
    st = w._toggle_http()
    check("可以再次开启", wait_until(lambda: _port_open(), 10), st["state"])

    # 切到反相器
    for i in range(w.proj_combo.count()):
        if str(w.proj_combo.itemText(i)).startswith("02_"):
            w.proj_combo.setCurrentIndex(i)
            break
    pump(900)
    check("切换到反相器工程", w.ws.project.name == "02_cmos_inverter", w.ws.project.name)

    print("== 2. 画布点选与属性面板 ==")
    dev = next(d for d in w.ws.doc.devices if d.name == "MN")
    pt = w.canvas.to_screen(dev.layout.x, dev.layout.y)
    QTest.mouseClick(w.canvas, Qt.LeftButton, Qt.NoModifier, QPoint(int(pt.x()), int(pt.y())))
    pump(400)
    check("点击画布选中器件", bool(w.canvas.selection) and w.canvas.selection.get("id") == dev.id,
          str(w.canvas.selection))
    check("属性页自动切换", w.tabs.currentWidget() is w.props)

    # 从属性面板的引脚表读出 D/G/S/B
    from PySide6.QtWidgets import QTableWidget
    pin_tbl = None
    for t in w.props.findChildren(QTableWidget):
        if t.rowCount() == 4 and t.columnCount() == 3:
            pin_tbl = t
            break
    mapping = {}
    if pin_tbl:
        for r in range(pin_tbl.rowCount()):
            mapping[pin_tbl.item(r, 0).text()] = pin_tbl.item(r, 1).text()
    check("属性面板显示 D/G/S/B → 网络", mapping.get("D") == "OUT" and mapping.get("G") == "IN"
          and mapping.get("S") == "0" and mapping.get("B") == "0", str(mapping))

    print("== 3. 改参数（走与界面一致的操作层）==")
    before = w.ws.netlist()["text"]
    w.apply_ops([{"op": "update_device", "device_id": dev.id, "params": {"w": "2u"}}], "检查：改 W")
    pump(300)
    after = w.ws.netlist()["text"]
    line = next((ln for ln in after.splitlines() if ln.startswith("MN ")), "")
    check("改 W 后网表跟随", "W=2u" in line, line)
    check("旧网表确实不同", before != after)
    w.apply_ops([{"op": "update_device", "device_id": dev.id, "params": {"w": "1u"}}], "检查：改回")

    print("== 4. OP 仿真与叠加标注 ==")
    w._run("op", {})
    ok = wait_until(lambda: w.result is not None and w.result.get("analysis") == "op", 60)
    check("OP 完成", ok, str(w.sim.status.text()))
    if ok:
        op = w.result.get("op") or {}
        vout = next((v["v"] for v in op.get("nodes", {}).values() if v["name"] == "V(OUT)"), None)
        check("OP 输出高电平", vout is not None and vout > 0.99,
              f"{vout:.4f} V" if vout is not None else "无")
        check("OP 表格有内容", w.sim.op_table.rowCount() > 0, f"{w.sim.op_table.rowCount()} 行")
        check("OP 标注已开启", w.canvas.show_op and w.canvas.op is not None)
        w.grab().save(str(OUT / "53_desktop_op.png"))

    print("== 5. 瞬态与波形 ==")
    w._run("tran", {"tran_step": "10p", "tran_stop": "4n"})
    ok = wait_until(lambda: w.result is not None and w.result.get("analysis") == "tran", 90)
    check("瞬态完成", ok, str(w.sim.status.text()))
    if ok:
        check("波形面板显示", w.wave_dock.isVisible(), "")
        check("默认勾选曲线数 > 0", len(w.wave_sel) > 0, str(len(w.wave_sel)))
        check("波形数据点 > 100", len(w.result["scale"]) > 100, str(len(w.result["scale"])))
        # 加入一条器件电流
        cur = next((s for s in w.result["series"] if s["kind"] == "current"), None)
        if cur:
            w._add_wave(cur["expr"])
            pump(200)
            check("可从支路追加波形", cur["expr"] in w.wave_sel, cur["label"])
        # 放游标
        w.wave.plot.cur_a = w.result["scale"][len(w.result["scale"]) // 3]
        w.wave.plot.update()
        pump(200)
        w.grab().save(str(OUT / "54_desktop_tran.png"))

    print("== 6. 撤销与历史 ==")
    v0 = w.ws.version
    w.apply_ops([{"op": "update_device", "device_id": dev.id, "params": {"l": "40n"}}], "检查：改 L")
    pump(200)
    w._undo()
    pump(300)
    l_now = next(d.params["l"] for d in w.ws.doc.devices if d.name == "MN")
    check("撤销恢复参数", l_now == "30n", f"L={l_now}")
    check("历史列表有记录", w.history.list.count() > 0, f"{w.history.list.count()} 条")

    print("== 7. 放置器件与画导线（画布真实点击）==")
    for i in range(w.proj_combo.count()):
        if str(w.proj_combo.itemText(i)).startswith("untitled"):
            w.proj_combo.setCurrentIndex(i)
            break
    pump(700)
    n_dev = len(w.ws.doc.devices)
    w._pick_tool("R")
    c = w.canvas.to_screen(300, 300)
    QTest.mouseClick(w.canvas, Qt.LeftButton, Qt.NoModifier, QPoint(int(c.x()), int(c.y())))
    pump(400)
    check("从器件面板放置电阻", len(w.ws.doc.devices) == n_dev + 1,
          f"{n_dev} → {len(w.ws.doc.devices)}")
    newdev = w.ws.doc.devices[-1]
    check("放置后自动选中", bool(w.canvas.selection) and w.canvas.selection["id"] == newdev.id)

    n_wire = len(w.ws.doc.wires)
    w.btn_wire.click()
    p1 = w.canvas.to_screen(newdev.layout.x, newdev.layout.y - 30)
    p2 = w.canvas.to_screen(newdev.layout.x, newdev.layout.y + 30)
    QTest.mouseClick(w.canvas, Qt.LeftButton, Qt.NoModifier, QPoint(int(p1.x()), int(p1.y())))
    pump(150)
    QTest.mouseClick(w.canvas, Qt.LeftButton, Qt.NoModifier, QPoint(int(p2.x()), int(p2.y())))
    pump(500)
    check("从引脚到引脚画导线", len(w.ws.doc.wires) == n_wire + 1,
          f"{n_wire} → {len(w.ws.doc.wires)}")
    w._undo()
    w._undo()
    pump(300)

    print("== 8. 器件标签跟随（负坐标不能钉死）==")
    for i in range(w.proj_combo.count()):
        if str(w.proj_combo.itemText(i)).startswith("02_"):
            w.proj_combo.setCurrentIndex(i)
            break
    pump(700)
    dev = next(d for d in w.ws.doc.devices if d.name == "MN")
    ox, oy = dev.layout.x, dev.layout.y
    dev.layout.x = 300.0
    a = w.canvas._label_pos(dev)[0] - 300.0
    a_y = w.canvas._label_pos(dev)[1] - dev.layout.y
    dev.layout.x = -300.0
    b = w.canvas._label_pos(dev)[0] + 300.0
    dev.layout.y = -260.0
    b_y = w.canvas._label_pos(dev)[1] + 260.0
    dev.layout.x, dev.layout.y = ox, oy
    check("水平标签偏移与坐标无关", abs(a - b) < 1e-6, f"x>0:{a:.1f} / x<0:{b:.1f}")
    check("垂直标签偏移与坐标无关", abs(a_y - b_y) < 1e-6, f"y:{a_y:.1f} / {b_y:.1f}")

    print("== 9. 移动已连接器件，导线跟随 ==")
    import json as _json
    w2 = {n.name: sorted((p.device_name, p.pin) for p in n.pins) for n in w.ws.view().nets}
    dev2 = next(d for d in w.ws.doc.devices if d.name == "MN")
    ox2, oy2 = dev2.layout.x, dev2.layout.y
    w.apply_ops([{"op": "move_device", "device_id": dev2.id,
                  "x": ox2 + 60, "y": oy2 + 40}], "检查：移动器件")
    pump(400)
    after2 = {n.name: sorted((p.device_name, p.pin) for p in n.pins) for n in w.ws.view().nets}
    check("移动后网络连接不变", w2 == after2,
          "一致" if w2 == after2 else f"{set(w2) ^ set(after2)}")
    w.apply_ops([{"op": "move_device", "device_id": dev2.id, "x": ox2, "y": oy2}], "移回")

    print("== 汇总 ==")
    ok_n = sum(1 for _n, o, _d in RESULTS if o)
    print(f"{ok_n}/{len(RESULTS)} 项通过")
    for n, o, d in RESULTS:
        if not o:
            print("  FAIL:", n, d)
    w.close()
    pump(300)


def _port_open() -> bool:
    import socket
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", 8017)) == 0
    finally:
        s.close()


if __name__ == "__main__":
    main()
