"""Flat-art tracer for icons and multicolour logos.

Estimate solid inks from stable neighbourhoods. Treat antialiasing samples
as a mixture of two nearby inks, then fit subpixel contours to the resulting
coverage fields. This lets tiny flat regions keep their original RGB values.
"""

from __future__ import annotations

import numpy as np

from .fit import trace_field
from .palette import _lab, _nearest


def _key(a):
    x = a.astype(np.int32)
    return (x[:, :, 0] >> 2) << 12 | (x[:, :, 1] >> 2) << 6 | (x[:, :, 2] >> 2)


def _inks(a, visible, key, n):
    # Core pixels have the same quantized colour in all four directions.
    core = visible.copy()
    for axis in (0, 1):
        left = key[1:, :] if not axis else key[:, 1:]
        right = key[:-1, :] if not axis else key[:, :-1]
        match = left == right
        if not axis:
            core[1:] &= match
            core[:-1] &= match
        else:
            core[:, 1:] &= match
            core[:, :-1] &= match
    if np.count_nonzero(core) < max(2, 0.012 * np.count_nonzero(visible)):
        return None
    codes = key[core]
    colors = a[core]
    count = np.bincount(codes)
    idx = np.flatnonzero(count)
    if len(idx) > 1500:
        idx = idx[np.argpartition(count[idx], -1500)[-1500:]]
    means = np.stack([np.bincount(codes, colors[:, i])[idx] / count[idx] for i in range(3)], 1)
    colorspace = _lab(means)
    weights = count[idx].astype(np.float32)
    selected = [int(weights.argmax())]
    best = np.full(len(idx), np.inf)
    while len(selected) < min(n, len(idx)):
        delta = colorspace - colorspace[selected[-1]]
        best = np.minimum(best, np.einsum("ij,ij->i", delta, delta))
        rank = best * weights**0.68
        rank[best < 0.00018] = 0
        k = int(np.argmax(rank))
        if rank[k] <= 0:
            break
        selected.append(k)
    return np.rint(means[selected]).astype(np.float32)


def _components(source, active, palette, key):
    hist = np.bincount(key.ravel())
    keys = np.flatnonzero(hist)
    colors = np.stack(
        [np.bincount(key.ravel(), source[:, :, i].ravel())[keys] / hist[keys] for i in range(3)], 1
    ).astype(np.float32)
    indices, _ = _nearest(colors, palette)
    lookup = np.empty(len(hist), np.int16)
    lookup[keys] = indices
    region = lookup[key]
    region[~active] = -1
    # Inspect only heterogeneous pixels. Two neighbouring solid colours
    # explain a fringe more accurately than a third, slightly closer ink.
    boundary = np.zeros_like(active)
    boundary[1:] |= region[1:] != region[:-1]
    boundary[:-1] |= region[1:] != region[:-1]
    boundary[:, 1:] |= region[:, 1:] != region[:, :-1]
    boundary[:, :-1] |= region[:, 1:] != region[:, :-1]
    yy, xx = np.nonzero(boundary & active)
    if len(yy) > 235000:
        return None
    second = np.full_like(region, -1)
    fraction = np.ones(region.shape, np.float32)
    if not len(yy):
        return region, second, fraction
    initial = region[yy, xx]
    original = source[yy, xx].astype(np.float32)
    err = original - palette[initial]
    scores = np.einsum("ij,ij->i", err, err)
    need = scores > 2
    yy, xx, original, scores = yy[need], xx[need], original[need], scores[need]
    if not len(yy):
        return region, second, fraction
    main = region[yy, xx]
    minor = second[yy, xx]
    ratios = fraction[yy, xx]
    data = np.pad(region, 2, mode="edge")
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1), (0, 2), (2, 0)):
        y, x = yy + 2, xx + 2
        a = data[y + dy, x + dx]
        b = data[y - dy, x - dx]
        use = (a != b) & (a >= 0) & (b >= 0)
        if not np.any(use):
            continue
        take = np.nonzero(use)[0]
        aa, bb = a[take], b[take]
        diff = palette[aa] - palette[bb]
        colour = original[take] - palette[bb]
        den = np.einsum("ij,ij->i", diff, diff)
        t = np.clip(np.einsum("ij,ij->i", colour, diff) / np.maximum(1.0, den), 0.0, 1.0)
        error = colour - t[:, None] * diff
        residual = np.einsum("ij,ij->i", error, error)
        pick = (residual + 1.0 < scores[take]) & (den > 80)
        ids = take[pick]
        scores[ids] = residual[pick]
        t = t[pick]
        main[ids] = np.where(t >= 0.5, aa[pick], bb[pick])
        minor[ids] = np.where(t >= 0.5, bb[pick], aa[pick])
        ratios[ids] = np.maximum(t, 1.0 - t)
    region[yy, xx] = main
    second[yy, xx] = minor
    fraction[yy, xx] = ratios
    return region, second, fraction


def trace_flats(image, cfg, drop=None):
    source = image[:, :, :3].copy()
    alpha = image[:, :, 3].astype(np.float32) / 255.0
    active = alpha > 0.01
    if not active.any():
        return []
    key = _key(source)
    palette = _inks(source, (alpha >= cfg.alpha / 255.0), key, min(32, cfg.colors))
    if palette is None:
        return None
    parts = _components(source, active, palette, key)
    if parts is None:
        return None
    region, second, ratio = parts
    tone = np.clip(0.5 + (alpha - cfg.alpha / 255.0) * 1.05, 0.0, 1.0)
    order = np.argsort(-np.bincount(region[active], minlength=len(palette)))
    if drop is not None:
        err = np.abs(palette - drop)
        good = err.max(1) * 0.78 + err.mean(1) * 0.22 > cfg.tolerance * 2.55
        order = order[good[order]]
    ranks = np.full(len(palette) + 1, -1, np.int16)
    ranks[order] = np.arange(len(order), dtype=np.int16)
    primary, secondary = ranks[region], ranks[second]
    h, w = region.shape
    output = []
    for rank, i in enumerate(order):
        color = palette[i].astype(np.uint8)
        if cfg.invert:
            color = 255 - color
        name = "#" + color.tobytes().hex()
        coverage = np.where(primary == rank, ratio, np.where(secondary == rank, 1.0 - ratio, 0.0))
        if not np.any(coverage >= 0.5):
            continue
        if cfg.stack:
            # A complete support plate eliminates seams under opaque flat art.
            # For later colours create a narrow overlap only under higher inks.
            if rank == 0 and np.all(primary >= 0):
                coverage = np.ones((h, w), np.float32)
            elif rank < len(order) - 1:
                expanded = coverage.copy()
                expanded[1:] = np.maximum(expanded[1:], coverage[:-1])
                expanded[:-1] = np.maximum(expanded[:-1], coverage[1:])
                expanded[:, 1:] = np.maximum(expanded[:, 1:], coverage[:, :-1])
                expanded[:, :-1] = np.maximum(expanded[:, :-1], coverage[:, 1:])
                support = (primary > rank) | ((primary == rank) & (secondary > rank))
                coverage[support] = expanded[support]
        coverage *= tone
        shapes = trace_field(
            coverage,
            name,
            cfg.noise,
            0.18 + (100 - cfg.detail) * 0.018,
            103.0 - cfg.corners * 0.78,
            cfg.mode,
            cfg.straighten,
            True,
            "原色图标",
            smoothness=cfg.smoothness,
        )
        output.extend(shapes)
        if len(output) > 30000:
            raise ValueError("色块过多，请提高忽略面积")
    return output
