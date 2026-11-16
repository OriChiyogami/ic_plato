"""ic_plato 桌面版入口（双击运行，无控制台窗口）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from desktop.app import main

if __name__ == "__main__":
    main()
