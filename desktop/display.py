"""Pure display helpers shared by the schematic canvas and tests."""


def labels_visible(scale: float, threshold: float = 0.62) -> bool:
    return scale >= threshold


def segment_rect_interval(a: list[float], b: list[float],
                          bounds: tuple[float, float, float, float]) -> tuple[float, float] | None:
    x0, y0, x1, y1 = bounds
    dx, dy = b[0] - a[0], b[1] - a[1]
    low, high = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]),
                 (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return None
    return max(0.0, low), min(1.0, high)
