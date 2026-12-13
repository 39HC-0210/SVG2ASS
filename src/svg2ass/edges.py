"""Optional per-object width estimation for mixed-weight outlines."""

from __future__ import annotations

import numpy as np

from .geometry import Matrix


def border_model(rgba, field, items, guess, variable):
    """Verify the candidate on the exterior, excluding lettering inside signs."""
    if min(field.shape) < 10 or not items:
        return None
    major = sorted(
        range(len(items)), key=lambda i: items[i].bounds.width() + items[i].bounds.height(), reverse=True
    )[:5]
    weights = {i: items[i].bounds.width() + items[i].bounds.height() for i in major}
    if any(items[i].path.elementCount() > 50000 for i in major):
        return (guess[0], [guess[1]] * len(items)) if guess else None
    for color in (guess[0],) if guess else ("#ffffff", "#000000"):
        r, g, b = rgba[:, :, 0], rgba[:, :, 1], rgba[:, :, 2]
        if color == "#ffffff":
            light = np.minimum(r, np.minimum(g, b))
        else:
            light = 255 - np.maximum(r, np.maximum(g, b))
        light[rgba[:, :, 3] < 120] = 0
        depth = guess[1] if guess else 6.0
        measured = {i: estimate(light, field, items[i].path, depth) for i in major}
        valid = [i for i in major if measured[i] is not None]
        if not valid or sum(weights[i] for i in valid) < 0.44 * sum(weights.values()):
            continue
        common = measured[valid[0]]
        if guess and abs(guess[1] - common) < 0.76:
            common = guess[1]
        if not variable:
            return color, [common] * len(items)
        out = []
        # Bound independent measurements on dense sheets of tiny components.
        for i, item in enumerate(items):
            if i not in measured and i < 512 and item.path.elementCount() <= 50000:
                measured[i] = estimate(light, field, item.path, depth)
            out.append(measured.get(i) or common)
        return color, out
    return None


def estimate(light, field, path, width):
    def take(data, x, y):
        x = np.clip(x - 0.5, 0, data.shape[1] - 1.0001)
        y = np.clip(y - 0.5, 0, data.shape[0] - 1.0001)
        ix = x.astype(np.int32)
        iy = y.astype(np.int32)
        u = x - ix
        v = y - iy
        top = data[iy, ix] * (1 - u) + data[iy, ix + 1] * u
        bottom = data[iy + 1, ix] * (1 - u) + data[iy + 1, ix + 1] * u
        return top * (1 - v) + bottom * v

    scale = 3.0
    polygons = path.toSubpathPolygons(Matrix.fromScale(scale, scale))
    if not polygons:
        return
    poly = max(polygons, key=lambda p: p.boundingRect().width() * p.boundingRect().height())
    if len(poly) < 3:
        return
    points = np.array([(p.x() / scale, p.y() / scale) for p in poly])
    area = np.sum(points[:-1, 0] * points[1:, 1] - points[:-1, 1] * points[1:, 0])
    if area < 0:
        points = points[::-1]
    s = points[:-1]
    d = points[1:] - s
    length = np.hypot(d[:, 0], d[:, 1])
    idx = np.cumsum(length)
    n = min(900, int(idx[-1]))
    if n < 8:
        return
    t = (np.arange(n) + 0.5) * idx[-1] / n
    ids = np.searchsorted(idx, t, side="right")
    d = d[ids] / length[ids, None]
    p = s[ids] + d * (length[ids] + t - idx[ids])[:, None]
    nx, ny = d[:, 1], -d[:, 0]
    # verify source colour on interior, and absence on the outside
    inside = take(field, p[:, 0] - nx * 0.8, p[:, 1] - ny * 0.8)
    outside = take(field, p[:, 0] + nx * 0.85, p[:, 1] + ny * 0.85)
    good = (inside > 0.65) & (outside < 0.38)
    if good.sum() < 8:
        return
    steps = np.arange(0, min(28, max(width * 3 + 2.0, 9.0)), 0.25)
    x = p[good, 0, None] + nx[good, None] * steps
    y = p[good, 1, None] + ny[good, None] * steps
    profile = take(light, x, y)
    # First peak, drop, outer side. Skip runs ending within the fill colour.
    on = profile >= 152
    start = on.argmax(1)
    good = (start <= 6) & on.any(1)
    with_on = on | (np.arange(len(steps))[None, :] < start[:, None])
    ends = (~with_on).argmax(1)
    good &= (ends > start) & (ends < len(steps) - 4)
    # Resampling can leave several rising-edge samples already above 152,
    # yet still below the adaptive half-height. Only look for the falling
    # crossing after the local maximum of this particular bounded run.
    crest = np.where(np.arange(len(steps)) < ends[:, None], profile, 0)
    peak = crest.max(1)
    peak_index = crest.argmax(1)
    good &= peak > 170
    i = np.arange(len(start))
    edge = profile[i, ends]
    base = profile[i, np.minimum(ends + 3, len(steps) - 1)]
    base = np.minimum(base, edge)
    threshold = (base + peak) * 0.5
    ends2 = ((profile <= threshold[:, None]) & (np.arange(len(steps))[None, :] > peak_index[:, None])).argmax(1)
    good &= ends2 > 0
    prev = profile[i, ends2 - 1]
    cur = profile[i, ends2]
    weight = (prev - threshold) / np.maximum(1e-6, prev - cur)
    distances = steps[ends2 - 1] + np.clip(weight, 0, 1) * 0.25
    touch = (
        take(field, x[i, np.minimum(ends2 + 4, len(steps) - 1)], y[i, np.minimum(ends2 + 4, len(steps) - 1)])
        > 0.45
    )
    if np.sum(good & ~touch) > max(n * 0.13, 10):
        good &= ~touch
    valid = distances[good]
    if len(valid) < max(8, round(n * 0.135)):
        return
    center = float(np.median(valid))
    if float(np.median(np.abs(valid - center))) > max(0.65, 0.28 * center):
        return
    return max(0.5, round(center * 2) * 0.5)
