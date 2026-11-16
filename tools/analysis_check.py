"""验证界面上的眼图 / 频谱 / 统计，以及分级帮助窗口。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from desktop.analysis_ui import AnalysisDialog  # noqa: E402
from desktop.app import MainWindow  # noqa: E402

OUT = ROOT / "evidence"
RES: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RES.append((name, bool(ok), detail))
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f" — {detail}" if detail else ""))


def pump(ms: int = 150) -> None:
    end = time.time() + ms / 1000
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    w = MainWindow()
    w.show()
    pump(900)
    for i in range(w.proj_combo.count()):
        if str(w.proj_combo.itemText(i)).startswith("02_"):
            w.proj_combo.setCurrentIndex(i)
            break
    pump(700)

    w._run("tran", {"tran_step": "5p", "tran_stop": "8n"})
    t0 = time.time()
    while time.time() - t0 < 90:
        pump(150)
        if w.result and w.result.get("analysis") == "tran":
            break
    check("瞬态完成", bool(w.result), "" if w.result else "无结果")
    if not w.result:
        return

    dlg = AnalysisDialog(w.result, w)
    dlg.show()
    pump(600)
    # 眼图
    dlg.tabs.setCurrentIndex(0)
    dlg.period.setText("4n")
    dlg._compute()
    pump(300)
    check("眼图有轨迹", len(dlg.eye_plot.series) > 0, f"{len(dlg.eye_plot.series)} 条")
    dlg.grab().save(str(OUT / "82_eye.png"))
    # 频谱
    dlg.tabs.setCurrentIndex(1)
    pump(300)
    check("频谱有数据", len(dlg.fft_plot.series) > 0 and len(dlg.fft_plot.series[0][0]) > 10,
          dlg.hint.text())
    dlg.grab().save(str(OUT / "83_fft.png"))
    # 统计
    dlg.tabs.setCurrentIndex(2)
    pump(300)
    check("统计表有内容", dlg.table.rowCount() >= 8, f"{dlg.table.rowCount()} 行")
    dlg.grab().save(str(OUT / "84_stats.png"))
    dlg.close()

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog

    def snap_and_close():
        for d in QApplication.topLevelWidgets():
            if isinstance(d, QDialog) and d.isVisible():
                d.grab().save(str(OUT / "85_help.png"))
                d.close()
    QTimer.singleShot(900, snap_and_close)
    w._show_help()
    pump(300)
    check("帮助窗口可打开", (OUT / "85_help.png").exists(), "")

    ok = sum(1 for _n, o, _d in RES if o)
    print(f"\n{ok}/{len(RES)} 项通过")
    w.close()


if __name__ == "__main__":
    main()
