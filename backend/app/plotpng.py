"""纯标准库 PNG 眼图导出（无 numpy/Pillow 依赖）。"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path


def _png(path: Path, w: int, h: int, pixels: bytearray) -> None:
    raw = b"".join(b"\x00" + bytes(pixels[y * w * 3:(y + 1) * w * 3]) for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6))
            + chunk(b"IEND", b""))
    path.write_bytes(data)


def eye_png(traces: list[list[list[float]]], levels: dict[str, float],
            path: str | Path, *, width: int = 960, height: int = 540,
            title: str = "") -> Path:
    target = Path(path)
    w, h = width, height
    pix = bytearray(b"\xff" * (w * h * 3))

    def put(x: int, y: int, c=(30, 80, 160)) -> None:
        if 0 <= x < w and 0 <= y < h:
            i = (y * w + x) * 3
            pix[i], pix[i + 1], pix[i + 2] = c

    def line(x0, y0, x1, y1, c=(30, 100, 210)) -> None:
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx - dy
        while True:
            put(x0, y0, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy

    # 网格
    for i in range(9):
        x = 40 + (w - 80) * i // 8
        line(x, 30, x, h - 30, (232, 236, 245))
    for i in range(7):
        y = 30 + (h - 60) * i // 6
        line(40, y, w - 40, y, (232, 236, 245))
    # 眼图轨迹（X 归一化到 0..1）
    for tr in traces[:300]:
        pts = [(int(40 + (w - 80) * min(1.0, max(0.0, float(p[0])))),
                int(h - 30 - (float(p[1]) - levels["low"]) /
                    max(1e-12, levels["high"] - levels["low"]) * (h - 60)))
               for p in tr if len(p) >= 2]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            line(x0, y0, x1, y1, (20, 70 + (hash(str(tr[:1])) & 0x7f), 190))
    target.parent.mkdir(parents=True, exist_ok=True)
    _png(target, w, h, pix)
    return target
