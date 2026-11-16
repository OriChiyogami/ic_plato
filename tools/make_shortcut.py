"""在桌面创建 ic_plato 快捷方式（自己拼 .lnk 二进制，不依赖 COM）。

用法：python tools/make_shortcut.py [目标 exe]
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXE = ROOT / "dist_win" / "ic_plato" / "ic_plato.exe"

def desktop_dir() -> Path:
    import winreg  # type: ignore
    import os

    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
        val, _ = winreg.QueryValueEx(key, "Desktop")
        p = Path(os.path.expandvars(val))
        if p.exists():
            return p
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / "Desktop"


def _ansi(s: str) -> bytes:
    import locale
    encoding = locale.getpreferredencoding(False) or ("mbcs" if sys.platform == "win32" else "ascii")
    return s.encode(encoding, errors="replace") + b"\x00"


def _ustr(s: str) -> bytes:
    return struct.pack("<H", len(s)) + s.encode("utf-16-le")


def _volume_serial(drive: str) -> int:
    if not drive or sys.platform != "win32":
        return 0
    try:
        import ctypes

        serial = ctypes.c_uint32()
        max_component = ctypes.c_uint32()
        flags = ctypes.c_uint32()
        label = ctypes.create_unicode_buffer(261)
        filesystem = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            f"{drive}\\", label, len(label), ctypes.byref(serial),
            ctypes.byref(max_component), ctypes.byref(flags), filesystem,
            len(filesystem),
        )
        if ok:
            return serial.value
    except (AttributeError, OSError):
        pass
    return 0


def build_link_info(target: Path) -> bytes:
    """Build a local LinkInfo block with ANSI and Unicode target paths."""
    volume = struct.pack("<IIII", 17, 3, _volume_serial(target.drive), 16) + b"\x00"
    local_base_path = str(target.parent).rstrip("\\/") + "\\"
    local_path = _ansi(local_base_path)
    suffix = _ansi(target.name)
    local_path_unicode = (local_base_path + "\x00").encode("utf-16-le")
    suffix_unicode = (target.name + "\x00").encode("utf-16-le")

    header_size = 0x24
    volume_offset = header_size
    local_path_offset = volume_offset + len(volume)
    suffix_offset = local_path_offset + len(local_path)
    local_path_unicode_offset = suffix_offset + len(suffix)
    suffix_unicode_offset = local_path_unicode_offset + len(local_path_unicode)
    size = suffix_unicode_offset + len(suffix_unicode)
    header = struct.pack(
        "<IIIIIIIII", size, header_size, 0x01, volume_offset,
        local_path_offset, 0, suffix_offset,
        local_path_unicode_offset, suffix_unicode_offset,
    )
    return header + volume + local_path + suffix + local_path_unicode + suffix_unicode


def build_lnk(target: Path, workdir: Path, icon: Path, name: str) -> bytes:
    # Avoid hand-built Shell Item IDLists; malformed PIDLs can make Explorer reject the link.
    flags = 0x02 | 0x04 | 0x08 | 0x10 | 0x40 | 0x80
    header = struct.pack(
        "<I16sIIQQQIIIH",
        0x4C,
        bytes.fromhex("0114020000000000c000000000000046"),
        flags,
        0x20,
        0, 0, 0,
        0,
        0,
        1,
        0,
    ) + struct.pack("<HII", 0, 0, 0)

    link_info = build_link_info(target)
    strings = (
        _ustr(name) + _ustr(target.name) + _ustr(str(workdir)) + _ustr(str(icon))
    )
    return header + link_info + strings + struct.pack("<I", 0)


def main() -> None:
    exe = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_EXE
    if not exe.exists():
        raise SystemExit(f"目标不存在：{exe}")
    desk = desktop_dir()
    lnk = desk / "ic_plato.lnk"
    data = build_lnk(exe, exe.parent, exe, "ic_plato")
    lnk.write_bytes(data)
    print(f"已创建：{lnk}  ({len(data)} 字节)")
    print(f"目标：{exe}")


if __name__ == "__main__":
    main()
