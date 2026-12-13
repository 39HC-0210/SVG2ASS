"""Scalar field to editable paths at sub-pixel precision.

Edge interpolations are shared between adjacent marching cells. Rings are
directed with the filled side to their right, including holes. Curves are
least-squares fits with explicit hard corners and bounded sampled residuals.
"""

from __future__ import annotations

import math

import numpy as np

from .geometry import P, Rect, Shape, fresh

# TL, TR, BR, BL bits. edge 0 top, 1 right, 2 bottom, 3 left.
_LINKS = (
    (),
    ((0, 3),),
    ((1, 0),),
    ((1, 3),),
    ((2, 1),),
    ((0, 3), (2, 1)),
    ((2, 0),),
    ((2, 3),),
    ((3, 2),),
    ((0, 2),),
    ((1, 0), (3, 2)),
    ((1, 2),),
    ((3, 1),),
    ((0, 1),),
    ((3, 0),),
    (),
    ((0, 1), (2, 3)),
    ((1, 2), (3, 0)),
)


def rings(coverage, cutoff=0.5, min_area=0.0, budget=1_600_000):
    """Trace an antialiased signal, not the centers of thresholded pixels."""
    f = np.pad(np.asarray(coverage, dtype=np.float32), 1, constant_values=0.0)
    rows, cols = f.shape
    on = (f >= cutoff).astype(np.uint8)
    cells = on[:-1, :-1] + (on[:-1, 1:] << 1) + (on[1:, 1:] << 2) + (on[1:, :-1] << 3)
    y, x = np.nonzero((cells != 0) & (cells != 15))
    if not len(x):
        return
    if len(x) > budget:
        raise ValueError("边缘过于密集，请增加降噪、缩小区域或降低分辨率")
    codes = cells[y, x]
    amb = (codes == 5) | (codes == 10)
    if amb.any():
        r, c = y[amb], x[amb]
        v = f[r, c] + f[r, c + 1] + f[r + 1, c] + f[r + 1, c + 1]
        codes[amb] = np.where(v > 4 * cutoff, np.where(codes[amb] == 5, 16, 17), codes[amb])
    base = 2 * (y * cols + x)
    add = np.array([0, 3, 2 * cols, 1], dtype=np.int64)
    table = np.array([(links[0] if links else (0, 0)) for links in _LINKS])
    a, b = base + add[table[codes, 0]], base + add[table[codes, 1]]
    if amb.any():
        table2 = np.array([(links[1] if len(links) > 1 else (0, 0)) for links in _LINKS])
        a = np.concatenate((a, base[amb] + add[table2[codes[amb], 0]]))
        b = np.concatenate((b, base[amb] + add[table2[codes[amb], 1]]))
    # Compact successor indices: no per-pixel graph and no Python dict of edges.
    order = a.argsort()
    nxt = order[np.searchsorted(a, b, sorter=order)].tolist()
    r, c = np.divmod(a >> 1, cols)
    v = a & 1
    start = f[r, c]
    finish = f[r + v, c + 1 - v]
    t = np.clip((cutoff - start) / (finish - start), 0.015, 0.985)
    xy = np.column_stack((c - 0.5 + t * (1 - v), r - 0.5 + t * v))
    del a, b, r, c, order, base, x, y, f, on, cells
    n = 0
    for i, j in enumerate(nxt):
        if j == -1:
            continue
        idx = []
        while nxt[i] != -1:
            idx.append(i)
            nxt[i], i = -1, nxt[i]
        if len(idx) < 4 or len(idx) ** 2 < min_area * 8:
            continue
        pts = xy[idx]
        area = (
            float(
                pts[-1, 0] * pts[0, 1]
                - pts[0, 0] * pts[-1, 1]
                + np.sum(pts[:-1, 0] * pts[1:, 1] - pts[1:, 0] * pts[:-1, 1])
            )
            * 0.5
        )
        if abs(area) + 1e-5 < min_area:
            continue
        n += 1
        if n > 30000:
            raise ValueError("色块超过 30000 个，请增大忽略面积或缩小区域")
        yield pts, area


def _length(v):
    return math.hypot(*v)


def _unit(v):
    return v / max(_length(v), 1e-10)


def _dist_to_line(points, start, end):
    d = end - start
    den = _length(d)
    p = points - start
    if den < 1e-9:
        return np.hypot(p[:, 0], p[:, 1])
    return np.abs(p[:, 0] * d[1] - p[:, 1] * d[0]) / den


def _simplified(pts, tolerance):
    keep = {0, len(pts) - 1}
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        ds = _dist_to_line(pts[i + 1 : j], pts[i], pts[j])
        k = int(ds.argmax())
        if ds[k] > tolerance:
            k += i + 1
            keep.add(k)
            stack.extend(((i, k), (k, j)))
    return sorted(keep)


def _cubic_fit(path, pts, err, first=None, last=None, depth=0):
    """Chord parameterization and a constrained two-variable LS solve."""
    a, b = pts[0], pts[-1]
    n = len(pts)
    if n <= 2 or (n < 3 and _length(b - a) < 0.01):
        path.lineTo(*b)
        return
    d = _dist_to_line(pts, a, b)
    if d.max() <= err * 0.86 or depth > 22:
        path.lineTo(*b)
        return
    length = np.diff(pts, axis=0)
    chord = np.cumsum(np.hypot(length[:, 0], length[:, 1]))
    total = chord[-1]
    if total < 0.0001:
        return
    t = np.empty(n)
    t[0] = 0
    t[1:] = chord / total
    u = 1.0 - t
    lead = min(max(1, n // 7), 4)
    t0 = _unit(pts[lead] - a) if first is None else first
    t1 = _unit(pts[-lead - 1] - b) if last is None else last
    b1, b2 = 3 * u * u * t, 3 * u * t * t
    guess = (u * u * u + b1)[:, None] * a + (t * t * t + b2)[:, None] * b
    r = pts - guess
    aa, bb, ab = b1 @ b1, b2 @ b2, (b1 @ b2) * (t0 @ t1)
    det = aa * bb - ab * ab
    al = be = total / 3
    if det > 1e-10:
        c, e = (b1 @ r) @ t0, (b2 @ r) @ t1
        al, be = (c * bb - e * ab) / det, (e * aa - c * ab) / det
    if not (0.005 < al < total * 0.95 and 0.005 < be < total * 0.95):
        al = be = total / 3
    residual = r - b1[:, None] * (al * t0) - b2[:, None] * (be * t1)
    ds = np.hypot(residual[:, 0], residual[:, 1])
    split = int(ds.argmax())
    if ds[split] <= err or n <= 3:
        path.cubicTo(*(a + al * t0), *(b + be * t1), *b)
        return
    split = min(n - 2, max(1, split))
    tangent = _unit(pts[split + 1] - pts[split - 1])
    _cubic_fit(path, pts[: split + 1], err, t0, -tangent, depth + 1)
    _cubic_fit(path, pts[split:], err, tangent, t1, depth + 1)


def _straighten(pts, indices, eps):
    # Restore CAD-like intersections of long, almost axis-aligned spans.
    n = len(indices)
    anchors = pts[indices].copy()
    for i in range(n):
        j = (i + 1) % n
        a, b = indices[i], indices[j]
        seg = pts[a : b + 1] if j else np.concatenate((pts[a:], pts[: b + 1]))
        if len(seg) < 18:
            continue
        delta = np.abs(anchors[i] - anchors[j])
        axis = int(delta.argmin())
        if delta[axis] > max(1.05, eps * 1.5) or delta[1 - axis] < 6:
            continue
        trim = max(1, len(seg) // 10)
        coord = seg[trim:-trim, axis]
        val = float(np.median(coord))
        if np.abs(coord - val).max() <= max(0.52, eps):
            if abs(round(val) - val) < 0.16:
                val = round(val)
            anchors[i, axis] = anchors[j, axis] = val
    return anchors


def smooth_samples(points, amount, *, closed=True):
    """Filter marching samples along a contour, never across opposite edges.

    A pair of Gaussians attenuates pixel-scale direction changes. Subtracting
    a fraction of the wider blur cancels most of the shrinkage on gentle arcs.
    Sustained changes of direction protect corners. Endpoints stay fixed on
    open skeletons, including branch junctions.
    """
    n = len(points)
    if not amount or n < 9:
        return points
    strength = min(1.0, amount / 100.0)
    sigma = min(0.55 + 2.95 * strength, max(0.9, n / 13))
    radius = min(n // 2, int(math.ceil(5.5 * sigma)))
    # The marching contour advances by one grid crossing per sample. This
    # small convolution is O(n), without an n by window temporary.
    steps = np.arange(-radius, radius + 1, dtype=float)
    inner = np.exp(-0.5 * (steps / sigma) ** 2)
    outer = np.exp(-0.5 * (steps / (1.9 * sigma)) ** 2)
    weights = 1.34 * inner / inner.sum() - 0.34 * outer / outer.sum()
    pad = np.pad(points, ((radius, radius), (0, 0)), mode="wrap" if closed else "edge")
    filtered = np.column_stack([np.convolve(pad[:, k], weights, "valid") for k in (0, 1)])
    d = min(radius, max(3, round(sigma * 1.85)))
    left = points - pad[radius - d : radius - d + n]
    right = pad[radius + d : radius + d + n] - points
    lengths = np.hypot(left[:, 0], left[:, 1]) * np.hypot(right[:, 0], right[:, 1])
    cosine = np.einsum("ij,ij->i", left, right) / np.maximum(1e-9, lengths)
    # A corner supported by both arms is distinct from a single pixel step.
    gain = np.clip((cosine - 0.12) / 0.58, 0, 1)
    gain *= min(1.0, 2.8 * strength)
    if not closed:
        gain[[0, -1]] = 0
    drift = filtered - points
    limit = 0.18 + 0.78 * strength
    gain = np.minimum(gain, limit / np.maximum(1e-9, np.hypot(drift[:, 0], drift[:, 1])))
    return points + drift * gain[:, None]


def fit_ring(
    pts,
    area,
    tolerance=0.55,
    corner=56.0,
    mode="spline",
    straight=True,
    smoothness=0,
    deburr=0,
    protect_corners=True,
    edge_scale=1.0,
):
    path = fresh()
    n = len(pts)
    if n < 3:
        return path
    lo, hi = pts.min(0), pts.max(0)
    w, h = hi - lo
    tol = min(tolerance, max(0.16, min(w, h) * 0.135))
    amount = smoothness / 100.0 if mode == "spline" else 0.0
    # Exact rectangles and ellipses reduce node count, without squaring off
    # the rounded end of a narrow stroke.
    if straight and w * h > 0 and min(w, h) > 2 and w * h - abs(area) < min(1.8, 0.5 + tol * 1.6):
        rect = Rect(*lo, w, h)
        path.addRect(rect)
        if area < 0:
            path = path.toReversed()
        return path
    if amount and straight and 0 < min(w, h) < 2.5 and max(w, h) > 20 * min(w, h):
        # At sub-pixel widths snapping both sides onto the same coordinate
        # destroys the stroke. Preserve its mean thickness and centreline.
        axis = 0 if w < h else 1
        center = float(np.median(pts[:, axis]))
        thickness = abs(area) / max(w, h)
        if thickness > 0.18 and np.percentile(np.abs(pts[:, axis] - center), 95) < max(0.8, thickness * 0.9):
            lo[axis] = center - thickness / 2
            hi[axis] = center + thickness / 2
            path.addRect(Rect(*lo, *(hi - lo)))
            return path if area > 0 else path.toReversed()
    if mode == "spline" and min(w, h) > 5:
        center = (lo + hi) * 0.5
        delta = (pts - center) / ((hi - lo) * 0.5)
        # At icon sizes a black/white scan can put both extremes of an
        # ellipse on the wrong side of a pixel centre. Use the whole ring,
        # constraining the axes to the original bounds within one pixel.
        if amount and 0.71 < abs(area) / (w * h) < 0.86 and max(w, h) < 420:
            x, y = delta.T
            matrix = np.column_stack((x * x, y * y, x, y))
            params = np.linalg.lstsq(matrix, np.ones(len(x)), rcond=None)[0]
            axes = params[:2]
            if np.all(axes > 0.5):
                shift = -params[2:] / (2 * axes)
                scale = np.sqrt((1 + axes @ (shift**2)) / axes)
                radii = (hi - lo) * 0.5
                change = (np.abs(shift) + np.abs(scale - 1)) * radii
                if max(change) < min(0.85, amount * 1.6):
                    trial = (delta - shift) / scale
                    rho = np.hypot(trial[:, 0], trial[:, 1])
                    radial = trial * (radii * scale)
                    radial_length = np.hypot(radial[:, 0], radial[:, 1])
                    residual = np.abs(rho - 1) * np.where(
                        rho > 1e-6, radial_length / np.maximum(rho, 1e-6), max(radii)
                    )
                    if residual.max() < max(0.59, amount * 0.85) and residual.mean() < max(0.22, amount * 0.33):
                        r = radii * scale
                        path.addEllipse(Rect(*(center + shift * radii - r), *(r * 2)))
                        return path if area > 0 else path.toReversed()
        error = np.abs(np.hypot(delta[:, 0], delta[:, 1]) - 1.0) * max(w, h) * 0.5
        if error.max() < max(0.38 + amount * 0.55, tol * 0.98) and np.mean(error) < max(
            0.19 + amount * 0.18, tol * 0.42
        ):
            path.addEllipse(Rect(*lo, w, h))
            if area < 0:
                path = path.toReversed()
            return path
    if straight and mode == "spline":
        box = rounded_box(pts, area, tol)
        if box is not None:
            return box
    if deburr and mode == "spline" and n >= 9:
        from .contour_fit import curve

        result = curve(
            pts,
            deburr,
            protect_corners,
            (102 - corner) / 0.8,
            smoothness,
            min(tol, 0.16 + smoothness * 0.006) + 0.045,
            True,
            edge_scale,
        )
        if not result.isEmpty():
            return result
    if straight:
        pts = axis_runs(pts)
    if amount:
        pts = smooth_samples(pts, smoothness)
        tol = min(max(0.16, min(w, h) * 0.135), max(tol, 0.12 + amount * 0.62) + 0.18 * amount**2)
    # End at the same point. Split at a pair of distant samples first.
    start = int(np.argmax(np.sum((pts - (lo + hi) * 0.5) ** 2, axis=1)))
    pts = np.roll(pts, -start, axis=0)
    far = int(np.argmax(np.sum((pts - pts[0]) ** 2, axis=1)))
    if not far:
        return path
    pts = np.vstack((pts, pts[:1]))
    anchors = _simplified(pts[: far + 1], max(0.09, tol * 0.9))[:-1]
    anchors += [k + far for k in _simplified(pts[far:], max(0.09, tol * 0.9))[:-1]]
    if len(anchors) < 3:
        anchors = [0, n // 3, (2 * n) // 3]
    pos = _straighten(pts[:-1], anchors, tol) if straight else pts[anchors].copy()
    if mode == "polygon" or n < 8:
        path.moveTo(*pos[0])
        for xy in pos[1:]:
            path.lineTo(*xy)
        path.closeSubpath()
        return path
    hard = []
    lines = set()
    pinned = set()
    if amount and straight:
        # A straight side ending at a rounded corner must not be fitted as
        # part of the same cubic as the bend. Pin both ends of long runs.
        for i, idx in enumerate(anchors):
            j = (i + 1) % len(anchors)
            end = anchors[j] if j else n
            delta = np.abs(pos[j] - pos[i])
            axis = int(delta.argmin())
            if delta[1 - axis] < 4 or delta[axis] > 1.05:
                continue
            # Short horizontal flats are common on pixelated arcs. Only
            # protect a short run when it meets a perpendicular straight.
            if delta[1 - axis] < 15:
                prev = np.abs(pos[i] - pos[i - 1])
                nxt = np.abs(pos[(j + 1) % len(anchors)] - pos[j])
                if not any(v[axis] >= 9 and v[1 - axis] < 1 for v in (prev, nxt)):
                    continue
            trim = 2 if end - idx >= 8 else 1
            core = pts[idx + trim : end - trim + 1, axis]
            if len(core) < 3:
                continue
            center = float(np.median(core))
            if np.max(np.abs(core - center)) > 0.57:
                continue
            if abs(round(center) - center) < 0.12:
                center = round(center)
            pos[i, axis] = pos[j, axis] = center
            pinned.update((idx, anchors[j]))
            lines.add((idx, anchors[j]))
    for i, idx in enumerate(anchors):
        if idx in pinned:
            hard.append(idx)
            continue
        prev, nxt = pos[i - 1], pos[(i + 1) % len(pos)]
        a, b = pos[i] - prev, nxt - pos[i]
        cos = _unit(a) @ _unit(b)
        # A strong corner or both ends of a long straight segment.
        long_span = max(_length(a), _length(b)) > 12
        if cos < math.cos(math.radians(corner)) or (long_span and cos < 0.952 - amount * 0.17):
            if amount and n >= 16:
                # Judge a possible corner over a few *source pixels* as well.
                # Two chords of an arc can make a large angle even at a
                # perfectly smooth join, especially with few anchor points.
                step = min(5, max(2, round(2 + 3 * amount)), n // 5)
                before = pts[idx] - pts[(idx - step) % n]
                after = pts[(idx + step) % n] - pts[idx]
                local_cos = _unit(before) @ _unit(after)
                if local_cos > math.cos(math.radians(min(53, corner * (0.5 + 0.34 * amount)))):
                    continue
            hard.append(idx)
    soft_joins = {}
    if len(hard) < 2:
        if amount:
            for index in (0, far):
                if index not in hard:
                    soft_joins[index] = _unit(pts[(index + 2) % n] - pts[(index - 2) % n])
        hard = sorted(set(hard + [0, far]))
    if straight:
        pts[anchors] = pos
        pts[-1] = pts[0]
    path.moveTo(*pts[hard[0]])
    for i, idx in enumerate(hard):
        end = hard[(i + 1) % len(hard)]
        seg = pts[idx : end + 1] if end > idx else np.vstack((pts[idx:-1], pts[: end + 1]))
        if (idx, end) in lines:
            path.lineTo(*pts[end])
            continue
        t0 = soft_joins.get(idx)
        t1 = soft_joins.get(end)
        _cubic_fit(path, seg, tol, t0, -t1 if t1 is not None else None)
    path.closeSubpath()
    return path


def trace_field(
    coverage,
    color,
    noise,
    tolerance,
    corner,
    mode,
    straight=True,
    holes=True,
    name="色块",
    seed=None,
    plates=False,
    smoothness=0,
    deburr=0,
    protect_corners=True,
):
    """Assign each inner contour to the tightest surrounding outer contour."""
    solids, voids, restored = [], [], []
    for xy, area in rings(coverage, min_area=noise):
        if area < 0 and not holes:
            continue
        scale = 1.0
        if deburr:
            # Hydraulic radius is a useful thickness estimate for long ink strokes.
            thickness = 2 * abs(area) / max(len(xy) * 0.83, 1)
            scale = min(max(1.0, max(coverage.shape) / 180, thickness / 8), 8.0)
        path = fit_ring(xy, area, tolerance, corner, mode, straight, smoothness, deburr, protect_corners, scale)
        if path.isEmpty():
            continue
        if area > 0:
            box = path.boundingRect()
            if (
                plates
                and 1.25 <= box.width() / max(0.001, box.height()) <= 15
                and area > box.width() * box.height() * 0.91
                and min(box.width(), box.height()) >= (7 if smoothness and mode == "spline" else 8)
            ):
                plate = rounded_box(xy, area, max(1.0, tolerance))
                if plate is not None:
                    path = plate
                    restored.append((box, path))
            solids.append((path, box, area))
        else:
            voids.append((path, P(*xy[0])))
    if restored:
        # Remove counters and small positive islands inside the restored label.
        voids = [
            (p, q) for p, q in voids if not any(r.contains(q) and plate.contains(q) for r, plate in restored)
        ]
        solids = [
            (p, b, a)
            for p, b, a in solids
            if not any(p is not plate and r.contains(b) for r, plate in restored)
        ]
    solids.sort(key=lambda r: r[2])
    # Spatial buckets avoid O(n²) behaviour on sheets full of glyphs.
    grid = {}
    if voids or not holes:
        for i, (_, r, _) in enumerate(solids):
            left, top, right, bottom = (math.floor(x / 64) for x in r.adjusted(-1, -1, 1, 1).getCoords())
            for y in range(top, bottom + 1):
                for x in range(left, right + 1):
                    grid.setdefault((x, y), []).append(i)
    for hole, point in voids:
        for i in grid.get((int(point.x() // 64), int(point.y() // 64)), ()):
            outer, box, size = solids[i]
            if box.contains(point) and outer.contains(point):
                outer.addPath(hole)
                break
    if not holes:
        # Once the counters are filled, their same-colour islands are already
        # covered. Keeping those islands would add a second outline inside.
        visible = []
        for i, (path, box, area) in enumerate(solids):
            p = box.center()
            key = int(p.x() // 64), int(p.y() // 64)
            hidden = False
            for j in reversed(grid.get(key, ())):
                if j <= i:
                    break
                candidate, bounds, _ = solids[j]
                if bounds.contains(box) and candidate.contains(path):
                    hidden = True
                    break
            if not hidden:
                visible.append((path, box, area))
        solids = visible
    items = [
        Shape(path, color, name=name)
        for path, _, _ in reversed(solids)
        if seed is None or path.contains(P(*seed))
    ]
    return items


def rounded_box(pts, area, tolerance):
    """Fit a rounded rect by the signed distance to its boundary."""
    lo, hi = pts.min(0), pts.max(0)
    w, h = hi - lo
    if min(w, h) < 7 or abs(area) < w * h * 0.84:
        return None
    mid, half = (hi + lo) / 2, (hi - lo) / 2
    for ax in (0, 1):
        near = np.abs(pts[:, 1 - ax] - mid[1 - ax]) < half[1 - ax] * 0.45
        for edge, sign in ((lo, -1), (hi, 1)):
            values = pts[near & ((pts[:, ax] - mid[ax]) * sign > 0), ax]
            if not len(values):
                return None
            edge[ax] = np.median(values)
    w, h = hi - lo
    mid, half = (hi + lo) / 2, (hi - lo) / 2
    base = np.abs(pts - mid) - half
    ideal = math.sqrt(max(0, w * h - abs(area)) / (4 - math.pi))
    best = (float("inf"), 0, 0)
    for r in np.unique(np.clip(np.linspace(ideal - 3, ideal + 3, 13), 0, min(w, h) / 2)):
        q = base + r
        sd = np.abs(
            np.hypot(np.maximum(0, q[:, 0]), np.maximum(0, q[:, 1]))
            + np.minimum(np.maximum(q[:, 0], q[:, 1]), 0)
            - r
        )
        err = float(sd.mean() + sd.max() * 0.15)
        best = min(best, (err, r, sd.max()))
    err, r, worst = best
    if err > max(0.39, tolerance * 0.65) or worst > max(1.02, tolerance * 1.65):
        return None
    path = fresh()
    if r < 1.35:
        path.addRect(Rect(*lo, w, h))
    else:
        path.addRoundedRect(Rect(*lo, w, h), r, r)
    return path if area > 0 else path.toReversed()


def axis_runs(pts):
    """Snap long constant-coordinate signals before the corner detector."""
    if len(pts) < 32:
        return pts
    result = pts.copy()
    for axis in (0, 1):
        # Extra samples at the ends let runs cross the contour's start.
        data = np.concatenate((pts[-10:], pts, pts[:10]))
        win = np.lib.stride_tricks.sliding_window_view(data[:, axis], 11)
        delta = np.abs(data[10:, 1 - axis] - data[:-10, 1 - axis])
        ok = (np.ptp(win, axis=1) < 1.16) & (delta > 7.95)
        bounds = np.nonzero(np.diff(np.r_[False, ok, False].astype(np.int8)))[0]
        for i, j in bounds.reshape(-1, 2):
            a, b = max(0, i - 8), min(len(pts), j - 2)
            if b - a < 21:
                continue
            run = pts[a:b, axis]
            v = np.median(run)
            if np.abs(run - v).max() > 0.92:
                continue
            if abs(v - round(v)) < 0.12:
                v = round(v)
            while a > 0 and abs(pts[a - 1, axis] - v) < 0.67:
                a -= 1
            while b < len(pts) and abs(pts[b, axis] - v) < 0.67:
                b += 1
            result[a:b, axis] = v
    return result
