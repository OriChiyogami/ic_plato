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


def edge_targets(start, ends, bounds):
    """Group offscreen destinations by the edge reached by the guide ray."""
    left, top, right, bottom = bounds
    x = max(left, min(start[0], right))
    y = max(top, min(start[1], bottom))
    edges = {}
    for ex, ey in ends:
        dx, dy = ex-x, ey-y
        tx = (left-x if dx < 0 else right-x) / dx if dx else float("inf")
        ty = (top-y if dy < 0 else bottom-y) / dy if dy else float("inf")
        if tx <= ty:
            side = (-1 if dx < 0 else 1, 0)
        else:
            side = (0, -1 if dy < 0 else 1)
        t = min(tx, ty)
        hit = (x + dx*t, y + dy*t)
        distance = abs(dx) + abs(dy)
        count, nearest, pos = edges.get(side, (0, distance, hit))
        edges[side] = (count+1, distance, hit) if distance < nearest else (count+1, nearest, pos)
    return [(side, pos, count) for side, (count, _, pos) in edges.items()]
