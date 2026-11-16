"""生成应用图标（PNG + 多尺寸 ICO），供 exe、窗口和桌面快捷方式使用。

用法：python tools/make_icon.py [--pick a|b|c]
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets"
BLUE1 = QColor("#3b82f6")
BLUE2 = QColor("#1e3a8a")
WHITE = QColor("#ffffff")
AMBER = QColor("#fbbf24")


def rounded_bg(p: QPainter, s: int) -> None:
    g = QLinearGradient(0, 0, s, s)
    g.setColorAt(0.0, BLUE1)
    g.setColorAt(1.0, BLUE2)
    p.setBrush(g)
    p.setPen(Qt.NoPen)
    r = QRectF(0, 0, s, s)
    p.drawRoundedRect(r, s * 0.22, s * 0.22)


def mos(p: QPainter, s: int, color: QColor, scale: float = 1.0,
        dx: float = 0.0, dy: float = 0.0, bulk: bool = False) -> None:
    """MOS 符号（栅极在左、沟道在右），坐标以图标中心为原点、±50 为画布边缘。"""
    p.save()
    p.translate(s / 2 + dx * s, s / 2 + dy * s)
    p.scale(scale * s / 100.0, scale * s / 100.0)
    pen = QPen(color, 8)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    # 栅极板（左）与栅引线
    p.drawLine(QPointF(-12, -16), QPointF(-12, 16))
    p.drawLine(QPointF(-34, 0), QPointF(-12, 0))
    # 沟道（右，与栅板留出间隙）
    pen.setWidthF(9)
    p.setPen(pen)
    p.drawLine(QPointF(6, -22), QPointF(6, 22))
    # 漏 / 源
    pen.setWidthF(7.5)
    p.setPen(pen)
    p.drawLine(QPointF(6, -22), QPointF(6, -40))
    p.drawLine(QPointF(6, 22), QPointF(6, 40))
    if bulk:
        p.drawLine(QPointF(6, 12), QPointF(30, 12))
        p.drawLine(QPointF(30, 12), QPointF(30, 26))
    p.restore()


def wave(p: QPainter, s: int, color: QColor, dy: float = 0.0, scale: float = 1.0) -> None:
    p.save()
    p.translate(s / 2, s / 2 + dy * s)
    p.scale(scale, scale)
    u = s / 100.0
    pen = QPen(color, 7.5 * u)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.moveTo(-30 * u, 9 * u)
    path.lineTo(-10 * u, 9 * u)
    path.lineTo(-10 * u, -9 * u)
    path.lineTo(10 * u, -9 * u)
    path.lineTo(10 * u, 9 * u)
    path.lineTo(30 * u, 9 * u)
    p.drawPath(path)
    p.restore()


def variant(kind: str, s: int) -> QPixmap:
    pm = QPixmap(s, s)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    rounded_bg(p, s)
    if kind == "a":
        mos(p, s, WHITE, scale=1.05, bulk=True)
    elif kind == "b":
        mos(p, s, WHITE, scale=0.78, dy=-0.14)
        wave(p, s, AMBER, dy=0.27, scale=0.82)
    elif kind == "d":
        # 字母组合 + 波形下划线
        f = QFont("Segoe UI", int(s * 0.46), QFont.Black)
        f.setLetterSpacing(QFont.PercentageSpacing, 92)
        p.setFont(f)
        p.setPen(WHITE)
        p.drawText(QRectF(0, -s * 0.10, s, s * 0.62), Qt.AlignCenter, "ic")
        pen = QPen(AMBER, s * 0.055)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(s * 0.26, s * 0.735)
        path.lineTo(s * 0.40, s * 0.735)
        path.lineTo(s * 0.40, s * 0.665)
        path.lineTo(s * 0.60, s * 0.665)
        path.lineTo(s * 0.60, s * 0.735)
        path.lineTo(s * 0.74, s * 0.735)
        p.drawPath(path)
    else:
        wave(p, s, WHITE, dy=0.02, scale=1.18)
        p.setPen(Qt.NoPen)
        p.setBrush(AMBER)
        p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.088, s * 0.088)
    p.end()
    return pm


def save_ico(images: list[QPixmap], path: Path) -> None:
    """把多尺寸 PNG 打包成 ICO（Vista+ 支持 PNG 压缩条目）。"""
    blobs: list[bytes] = []
    tmp = OUT / "_tmp.png"
    for pm in images:
        pm.save(str(tmp), "PNG")
        blobs.append(tmp.read_bytes())
    tmp.unlink(missing_ok=True)

    n = len(images)
    header = struct.pack("<HHH", 0, 1, n)
    offset = 6 + 16 * n
    entries = b""
    for pm, blob in zip(images, blobs):
        w = 0 if pm.width() >= 256 else pm.width()
        h = 0 if pm.height() >= 256 else pm.height()
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(header + entries + b"".join(blobs))


def main() -> None:
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)

    OUT.mkdir(exist_ok=True)
    pick = "b"
    if "--pick" in sys.argv:
        pick = sys.argv[sys.argv.index("--pick") + 1]
    for kind in ("a", "b", "c", "d"):
        for s in (256, 32):
            variant(kind, s).save(str(OUT / f"preview_{kind}_{s}.png"), "PNG")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [variant(pick, s) for s in sizes]
    save_ico(imgs, OUT / "ic_plato.ico")
    variant(pick, 512).save(str(OUT / "ic_plato_logo.png"), "PNG")
    variant(pick, 64).save(str(OUT / "ic_plato_64.png"), "PNG")
    print("生成：", OUT / "ic_plato.ico", "& ic_plato_logo.png", "（变体", pick, "）")


if __name__ == "__main__":
    main()
