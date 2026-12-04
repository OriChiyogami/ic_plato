"""Screen-space occupancy for pin/port names and schematic net labels."""
from __future__ import annotations

from collections import defaultdict
from math import floor

from PySide6.QtCore import QPointF, QRectF


class PinText:
    def __init__(self, bounds):
        self.bounds = bounds
        self.cells = defaultdict(list)

    @staticmethod
    def _cells(rect):
        for y in range(floor(rect.top() / 64), floor(rect.bottom() / 64) + 1):
            for x in range(floor(rect.left() / 64), floor(rect.right() / 64) + 1):
                yield x, y

    def reserve(self, rect):
        for cell in self._cells(rect):
            self.cells[cell].append(rect)

    def place(self, anchor, metrics, text, direction, *, port=False):
        w, h = metrics.horizontalAdvance(text), metrics.height()
        dx, dy = direction
        x, y = anchor.x(), anchor.y()
        if port:
            dx, dy = -dx, -dy
        if abs(dx) > abs(dy):
            left = x + 6 if dx > 0 else x - w - 6
            top = y - h - 2 if port else y + 2
            candidates = [(left, top), (left, y + 2 if port else y - h - 2),
                          (left + (10 if dx > 0 else -10), top + h + 3),
                          (left + (14 if dx > 0 else -14), top - h - 3)]
        else:
            top = y + 6 if dy >= 0 else y - h - 6
            candidates = [(x - w / 2, top), (x + 6, top), (x - w - 6, top),
                          (x + 8, top + (h + 2 if dy >= 0 else -h - 2))]
        for left, top in candidates:
            rect = QRectF(left, top, w, h)
            occupied = rect.adjusted(-2, -1, 2, 1)
            if (self.bounds.contains(rect) and not any(
                    occupied.intersects(box) for cell in self._cells(occupied) for box in self.cells[cell])):
                self.reserve(occupied)
                return QPointF(left, top + metrics.ascent()), rect
        return None
