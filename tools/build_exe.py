"""Build and safely publish the ic_plato Windows desktop executable."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist_win"
TARGET = DIST / "ic_plato"


def _smoke_test(exe: Path, scratch: Path) -> None:
    shot = scratch / "startup.png"
    env = {k: v for k, v in os.environ.items() if not k.startswith("ICPLATO_")}
    env.update(ICPLATO_HOME=str(scratch / "test_home"), ICPLATO_NO_HTTP="1",
               ICPLATO_SHOT=str(shot), QT_QPA_PLATFORM="offscreen")
    try:
        subprocess.run([str(exe)], cwd=exe.parent, env=env, timeout=30, check=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"新 EXE 启动检查未通过，保留现有程序：{exc}") from None
    if not shot.is_file() or not shot.stat().st_size:
        raise SystemExit("新 EXE 未渲染主窗口，保留现有程序。")


def _publish(staged_app: Path) -> None:
    """Replace the runtime as a unit; stale DLLs must never survive an update."""
    runtime = TARGET / "_internal"
    new_runtime = staged_app / "_internal"
    backup = TARGET / "_internal.previous"
    if runtime.resolve() != runtime or new_runtime.resolve() != new_runtime or backup.exists():
        raise SystemExit(f"运行库路径异常或存在未完成的更新：{TARGET}")
    TARGET.mkdir(parents=True, exist_ok=True)
    if runtime.exists():
        runtime.rename(backup)
    try:
        new_runtime.rename(runtime)
    except OSError:
        if backup.exists():
            backup.rename(runtime)
        raise
    try:
        (staged_app / "ic_plato.exe").replace(TARGET / "ic_plato.exe")
    except OSError:
        runtime.rename(new_runtime)
        if backup.exists():
            backup.rename(runtime)
        raise
    if backup.exists():
        backup.rename(staged_app / "_internal.previous")


def main() -> None:
    if find_spec("PyInstaller") is None:
        print("请先安装：python -m pip install pyinstaller")
        raise SystemExit(1)

    if DIST.resolve() != DIST or TARGET.resolve() != TARGET:
        raise SystemExit(f"发布目录指向其他位置：{TARGET}")
    DIST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ic_plato_publish_", dir=DIST) as temp:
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
        frontend = ROOT / "frontend" / "dist"
        if (frontend / "index.html").is_file():
            args.extend(["--add-data", f"{frontend};frontend/dist"])
        # Host tools on PATH can shadow Windows DLLs. In particular, Poppler's
        # icuuc.dll does not provide the unversioned ICU symbols Qt expects.
        windows = Path(os.environ["SystemRoot"])
        build_path = (windows / "System32", windows, Path(sys.executable).parent, Path(sys.base_prefix))
        print("PyInstaller", *args)
        subprocess.run([sys.executable, "-m", "PyInstaller", *args], check=True,
                       env={**os.environ, "PATH": os.pathsep.join(map(str, build_path))})

        staged_app = staged_dist / "ic_plato"
        staged_exe = staged_app / "ic_plato.exe"
        if not staged_exe.is_file():
            raise SystemExit(f"PyInstaller 未生成预期程序：{staged_exe}")

        print("验证暂存 EXE 能启动并渲染主窗口…", flush=True)
        _smoke_test(staged_exe, staging)
        _publish(staged_app)

    print(f"\n完成：{TARGET / 'ic_plato.exe'}")
    print("工程、模型库与模块保留在源码目录 D:/ic_plato，不会随打包覆盖。")
    print("请关闭已打开的桌面版窗口后再启动更新后的快捷方式。")


if __name__ == "__main__":
    main()
