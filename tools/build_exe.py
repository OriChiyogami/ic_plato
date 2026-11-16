"""Build and safely publish the ic_plato Windows desktop executable."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist_win"
BUILD = ROOT / ".build"
TARGET = DIST / "ic_plato"


def _publish_tree(source: Path, destination: Path) -> None:
    """Overlay immutable runtime files without deleting user-managed files."""
    for current, dirs, files in os.walk(source):
        rel = Path(current).relative_to(source)
        out_dir = destination / rel
        out_dir.mkdir(parents=True, exist_ok=True)
        for directory in dirs:
            (out_dir / directory).mkdir(parents=True, exist_ok=True)
        for filename in files:
            src = Path(current) / filename
            dst = out_dir / filename
            tmp = dst.with_name(dst.name + ".new")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)


def main() -> None:
    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("请先安装：python -m pip install pyinstaller")
        raise SystemExit(1) from None

    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ic_plato_publish_") as temp:
        staging = Path(temp)
        staged_dist = staging / "dist"
        staged_work = staging / "work"
        staged_spec = staging / "spec"
        for path in (staged_dist, staged_work, staged_spec):
            path.mkdir(parents=True, exist_ok=True)

        args = [
            str(ROOT / "run_desktop.pyw"),
            "--name", "ic_plato",
            "--windowed",
            "--icon", str(ROOT / "assets" / "ic_plato.ico"),
            "--noconfirm",
            "--clean",
            "--distpath", str(staged_dist),
            "--workpath", str(staged_work),
            "--specpath", str(staged_spec),
            "--paths", str(ROOT / "backend"),
            "--collect-submodules", "app",
            "--collect-submodules", "desktop",
            "--collect-submodules", "uvicorn",
            "--hidden-import", "uvicorn.logging",
            "--hidden-import", "uvicorn.loops.auto",
            "--hidden-import", "uvicorn.protocols.http.auto",
            "--hidden-import", "uvicorn.protocols.websockets.auto",
            "--hidden-import", "uvicorn.lifespan.on",
            "--hidden-import", "app",
            "--hidden-import", "app.main",
            "--add-data", f"{ROOT / 'assets'};assets",
        ]
        print("PyInstaller", *args)
        pyi.run(args)

        staged_app = staged_dist / "ic_plato"
        staged_exe = staged_app / "ic_plato.exe"
        if not staged_exe.is_file():
            raise SystemExit(f"PyInstaller 未生成预期程序：{staged_exe}")

        TARGET.mkdir(parents=True, exist_ok=True)
        # Publish runtime files first and the launcher last. Existing projects,
        # libraries, modules, logs and other user data are never copied or removed.
        _publish_tree(staged_app / "_internal", TARGET / "_internal")
        exe_tmp = TARGET / "ic_plato.exe.new"
        shutil.copy2(staged_exe, exe_tmp)
        os.replace(exe_tmp, TARGET / "ic_plato.exe")

    print(f"\n完成：{TARGET / 'ic_plato.exe'}")
    print("工程、模型库与模块保留在源码目录 D:/ic_plato，不会随打包覆盖。")
    print("请关闭已打开的桌面版窗口后再启动更新后的快捷方式。")


if __name__ == "__main__":
    main()
