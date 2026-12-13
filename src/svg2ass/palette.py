"""Deterministic colour reduction for poster art and pixel graphics."""

import numpy as np


def _lab(srgb):
    linear = srgb.astype(np.float32) / 255
    linear = np.where(linear <= 0.04045, linear / 12.92, ((linear + 0.055) / 1.055) ** 2.4)
    lms = linear @ np.array(
        [
            [0.41222147, 0.2119035, 0.08830246],
            [0.53633254, 0.68069955, 0.28171884],
            [0.05144599, 0.10739696, 0.6299787],
        ],
        np.float32,
    )
    result = np.cbrt(lms) @ np.array(
        [
            [0.21045426, 1.9779985, 0.02590404],
            [0.79361778, -2.4285922, 0.78277177],
            [-0.00407205, 0.4505937, -0.80867577],
        ],
        np.float32,
    )
    result[:, 1:] *= 1.55
    return result


def _nearest(points, centers):
    best = np.full(len(points), np.inf, np.float32)
    ids = np.zeros(len(points), np.int32)
    for i, center in enumerate(centers):
        diff = points - center
        d = np.einsum("ij,ij->i", diff, diff)
        mask = d < best
        best[mask] = d[mask]
        ids[mask] = i
    return ids, best


def _averages(data, ids, weights, n):
    count = np.maximum(1e-7, np.bincount(ids, weights=weights, minlength=n))
    return np.column_stack([np.bincount(ids, data[:, k] * weights, minlength=n) / count for k in range(3)])


def reduce_colors(rgba, n, exact=False):
    """Reduce only opaque pixels, retaining original colours on small sprites."""
    mask = rgba[:, :, 3] > 0
    data = rgba[mask, :3].astype(np.int32)
    if not len(data):
        return 0
    if exact:
        val = data[:, 0] << 16 | data[:, 1] << 8 | data[:, 2]
        if np.unique(val).size <= n:
            return len(np.unique(val))
    # Weighted histogram prevents gradients or a busy background consuming
    # every swatch. Keep six significant bits on each channel.
    code = (data[:, 0] >> 2) << 12 | (data[:, 1] >> 2) << 6 | (data[:, 2] >> 2)
    bins = np.bincount(code)
    active = np.flatnonzero(bins)
    weight = bins[active].astype(np.float64)
    rgb = np.column_stack([np.bincount(code, data[:, k])[active] / weight for k in range(3)])
    n = min(n, len(active))
    if not n:
        return 0
    points = _lab(rgb)
    seeds = [points[weight.argmax()]]
    best = np.full(len(points), np.inf)
    while len(seeds) < n:
        delta = points - seeds[-1]
        best = np.minimum(best, np.einsum("ij,ij->i", delta, delta))
        j = int(np.argmax(best * weight**0.42))
        if best[j] < 1e-10:
            break
        seeds.append(points[j])
    centers = np.array(seeds)
    previous = None
    for _ in range(7 if n <= 32 else 4):
        ids, _ = _nearest(points, centers)
        if previous is not None and np.array_equal(ids, previous):
            break
        previous = ids
        centers = _averages(points, ids, weight**0.85, len(centers)).astype(np.float32)
    palette = np.clip(np.rint(_averages(rgb, ids, weight, len(centers))), 0, 255).astype(np.uint8)
    lut = np.zeros((len(bins), 3), np.uint8)
    lut[active] = palette[ids]
    rgba[mask, :3] = lut[code]
    return len(palette)
