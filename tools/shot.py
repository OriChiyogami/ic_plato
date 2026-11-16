"""用已安装的 Chrome 打开界面并截图（用于验收证据）。

用法：python tools/shot.py <name> [--click selector] ...
简单起见，这里只做：打开页面 -> 等待 -> 截图；交互脚本见 tools/ui_check.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parents[1] / "evidence"
URL = "http://127.0.0.1:8017/"


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "shot"
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True,
                              args=["--force-device-scale-factor=1"])
        pg = b.new_page(viewport={"width": 1600, "height": 980})
        errors: list[str] = []
        pg.on("console", lambda m: errors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(1200)
        path = OUT / f"{name}.png"
        pg.screenshot(path=str(path))
        print("saved", path)
        if errors:
            print("CONSOLE ERRORS:")
            for e in errors[:10]:
                print("  ", e)
        b.close()


if __name__ == "__main__":
    main()
