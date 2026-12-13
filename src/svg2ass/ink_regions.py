"""Ink-aware palette selection and connected-region simplification.

Palette entries model opaque paints. Mixed samples on a JPEG / antialiased
edge vote for the paints on its two sides rather than for a new outline.
No external image service or machine-learning runtime is needed.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .palette import _lab, _nearest


def _neighbors(a):
    p = np.pad(a, ((1, 1), (1, 1)) + ((0, 0),) * (a.ndim - 2), mode="edge")
    return (p[1:-1, :-2], p[1:-1, 2:], p[:-2, 1:-1], p[2:, 1:-1])


def _clean(rgb, active, amount):
    # A weak bilateral pass removes JPEG ringing inside flats while retaining
    # the extremum of a one-pixel black or coloured line.
    center = rgb.astype(np.float32)
    accum = center.copy()
    norm = np.ones(active.shape, np.float32)
    stable = np.zeros_like(norm)
    span = 13.0 + min(amount, 25.0) * 0.74
    for sample, valid in zip(_neighbors(center), _neighbors(active)):
        delta = sample - center
        d2 = np.einsum("ijk,ijk->ij", delta, delta)
        weight = (1 / (1 + d2 / (3 * span * span))) ** 2
        weight[~valid] = 0.0
        stable += np.minimum(d2, 11000) * valid
        norm += weight
        accum += sample * weight[:, :, None]
    raw = accum / norm[:, :, None] if amount else center
    confidence = 0.016 + 0.984 / (1 + (stable / 2900) ** 1.35)
    confidence[~active] = 0
    return np.rint(raw).astype(np.uint8), confidence


def _train(rgb, confidence, n, cartoon):
    # Compress to a sparse histogram; quantizing the palette is much cheaper
    # here than doing a full image pass for every Lloyd iteration.
    a, b, c = rgb.transpose(2, 0, 1).astype(np.int32)
    code = ((a >> 2) << 12) | ((b >> 2) << 6) | (c >> 2)
    del a, b, c
    k = code.ravel()
    wt = confidence.ravel()
    mass = np.bincount(k, wt)
    live = np.flatnonzero(mass)
    counts = mass[live]
    values = np.column_stack([np.bincount(k, rgb[:, :, i].ravel() * wt)[live] / counts for i in range(3)])

    def metric(samples):
        xyz = _lab(samples)
        # Near-black antialiasing is common on the edge of stickers. Compress
        # only the dark end so these samples don't absorb the colour budget.
        if cartoon:
            xyz[:, 0] **= 1.52
        return xyz

    cloud = metric(values)
    n = min(n, len(live))
    if cartoon:
        n = min(n, max(4, round(5 + 2.9 * (rgb.shape[0] * rgb.shape[1] / 1000.0) ** 0.52)))
    power = 0.52 if cartoon else 0.68
    # Select small but coherent chromatic accents before spending another
    # colour on a smooth ramp. The minimum separation decreases with budget.
    floor = (0.032 if cartoon else 0.019) * min(1.0, (18 / n) ** 0.7)
    weights = counts**power
    picks = [cloud[counts.argmax()]]
    distance = np.full(len(live), np.inf, np.float32)
    while len(picks) < n:
        d = cloud - picks[-1]
        distance = np.minimum(distance, np.einsum("ij,ij->i", d, d))
        scores = distance * weights
        scores[(distance < floor**2) | (counts < min(0.75, 0.0015 * counts.max()))] = 0
        j = int(scores.argmax())
        if not scores[j] > 1e-12:
            break
        picks.append(cloud[j])
    centers = np.array(picks, dtype=np.float32)
    # Stable high-contrast core samples carry more weight than edge fringes.
    for it in range(5 if n <= 32 else 3):
        ids, err = _nearest(cloud, centers)
        w = counts**0.93 / (1 + err / 0.0064)
        count = np.maximum(np.bincount(ids, w, minlength=len(centers)), 1e-8)
        means = np.column_stack([np.bincount(ids, v * w, minlength=len(centers)) / count for v in values.T])
        next_centers = metric(means)
        if np.max(abs(centers - next_centers)) < 0.0004:
            break
        centers = next_centers
    palette = np.clip(np.rint(means), 0, 255).astype(np.uint8)
    if cartoon:
        chosen = []
        for j in np.argsort(-count, kind="stable"):
            floor_rgb = 21 if means[j].max() < 23 else 13
            if not chosen or np.abs(means[chosen] - means[j]).max(1).min() >= floor_rgb * min(
                1.0, (18 / n) ** 0.68
            ):
                chosen.append(j)
        palette = palette[chosen]
    ids, _ = _nearest(cloud, metric(palette))
    table = np.full(len(mass), -1, np.int16)
    table[live] = ids
    return table[code], palette


def _fringes(rgb, labels, palette):
    """Direction tests for colour mixtures; do not average across an ink ridge."""
    border = np.zeros_like(labels, dtype=bool)
    for side in _neighbors(labels):
        border |= labels != side
    y, x = np.nonzero(border & (labels >= 0))
    if not len(y):
        return
    if len(y) > 780000:
        raise ValueError("颜色边缘过于密集，请降低处理长边或减少颜色数")
    palette = palette.astype(np.float32)
    field = np.pad(labels, 2, mode="edge")
    for start in range(0, len(y), 88000):
        yy = y[start : start + 88000]
        xx = x[start : start + 88000]
        color = rgb[yy, xx].astype(np.float32)
        current = labels[yy, xx]
        delta = color - palette[current]
        loss = np.einsum("ij,ij->i", delta, delta)
        # A lone intermediate paint is often an antialiasing fringe. Local
        # colour support prevents a real thin line from being washed out.
        i, j = yy + 2, xx + 2
        votes = sum(
            (field[i + dy, j + dx] == current).astype(np.int8) for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1))
        )
        loss += np.where(votes <= 1, 225, 4)
        choice = current.copy()
        for dy, dx in ((1, 0), (0, 1), (1, 1), (1, -1), (2, 0), (0, 2), (2, 1), (1, 2), (2, -1), (1, -2)):
            a, b = field[i + dy, j + dx], field[i - dy, j - dx]
            indices = np.flatnonzero((a != b) & (a >= 0) & (b >= 0))
            if not len(indices):
                continue
            u, v = a[indices], b[indices]
            dv = palette[u] - palette[v]
            residual = color[indices] - palette[v]
            den = np.einsum("ij,ij->i", dv, dv)
            fraction = np.clip(np.einsum("ij,ij->i", residual, dv) / np.maximum(1, den), 0, 1)
            residual -= fraction[:, None] * dv
            cost = np.einsum("ij,ij->i", residual, residual)
            distance = abs(dx) + abs(dy)
            cost += distance * 18 + np.where((u != current[indices]) & (v != current[indices]), 62.0, 0.0)
            good = (cost < loss[indices]) & (den > 1400)
            ii = indices[good]
            choice[ii] = np.where(fraction[good] >= 0.5, u[good], v[good])
            loss[ii] = cost[good]
        labels[yy, xx] = choice


def _polish(rgb, labels, palette, strength):
    """Snap noisy samples on a thin line to its locally supported pigment.

    Optimise a colour + contrast-sensitive boundary energy on checkerboard
    passes. The high cost of crossing a real ridge keeps a one-pixel line
    connected even when the original JPEG fractured it into many tones.
    """
    if not strength or len(palette) < 3:
        return
    rim = np.zeros(labels.shape, bool)
    for nb in _neighbors(labels):
        rim |= nb != labels
    y, x = np.nonzero(rim & (labels >= 0))
    if not len(y):
        return
    pal = palette.astype(np.float32)
    field = np.pad(labels, 1, mode="edge")
    samples = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
    dirs = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, -1), (-1, 1), (1, -1))
    # Keep scratch space independent of image size; order is deterministic.
    small = min(rgb.shape[:2]) <= 270
    for parity in (0, 1) if small else (0, 1, 0, 1):
        mask = (y + x) % 2 == parity
        yy, xx = y[mask] + 1, x[mask] + 1
        for start in range(0, len(yy), 36000):
            i, j = yy[start : start + 36000], xx[start : start + 36000]
            color = samples[i, j].astype(np.float32)
            current = field[i, j]
            neighbors = np.stack([field[i + dy, j + dx] for dy, dx in dirs], axis=1)
            weights = []
            for k, (dy, dx) in enumerate(dirs):
                error = samples[i + dy, j + dx] - color
                d = np.einsum("ij,ij->i", error, error)
                weights.append((1.0 if k < 4 else 0.53) / (1 + d / 5300))
            weights = np.stack(weights, axis=1) * min(4600, 1600 + strength * 190) * (0.4 if small else 1)

            def cost(proposal):
                err = pal[proposal] - color
                return np.einsum("ij,ij->i", err, err) - np.sum(
                    weights * (neighbors == proposal[:, None]), axis=1
                )

            best = current.copy()
            loss = cost(current) - 100
            for candidate in neighbors[:, :4].T:
                score = cost(candidate)
                better = (candidate >= 0) & (score < loss)
                best[better] = candidate[better]
                loss[better] = score[better]
            field[i, j] = best
    labels[:] = field[1:-1, 1:-1]


def components(labels):
    """Four-connected labels, using a run graph. Background has index zero."""
    changed = np.empty_like(labels, dtype=bool)
    changed[:, 0] = True
    changed[:, 1:] = labels[:, 1:] != labels[:, :-1]
    num = int(changed.sum())
    if num > 1050000:
        raise ValueError("色块过多，请增大忽略面积或降低处理长边")
    runs = np.cumsum(changed, dtype=np.int32).reshape(labels.shape) - 1
    join = (changed[1:] | changed[:-1]) & (labels[1:] == labels[:-1])
    a, b = runs[1:][join], runs[:-1][join]
    parent = np.arange(num, dtype=np.int32)
    while a.size:
        np.minimum.at(parent, np.maximum(a, b), np.minimum(a, b))
        while True:
            level = parent[parent]
            if np.array_equal(parent, level):
                break
            parent = level
        a, b = parent[a], parent[b]
        active = a != b
        a, b = a[active], b[active]
    tone = labels[changed]
    roots = (parent == np.arange(num)) & (tone >= 0)
    lut = np.cumsum(roots, dtype=np.int32)[parent]
    lut[tone < 0] = 0
    return lut[runs], np.r_[-1, tone[roots]].astype(np.int16)


def _adjacent(parts, count):
    left, right = [], []
    for a, b in ((parts[1:], parts[:-1]), (parts[:, 1:], parts[:, :-1])):
        edge = a != b
        left.append(a[edge])
        right.append(b[edge])
    a, b = np.concatenate(left), np.concatenate(right)
    n = count
    code = np.minimum(a, b).astype(np.int64) * n + np.maximum(a, b)
    key, len0 = np.unique(code, return_counts=True)
    i, j = key // n, key % n
    pair = np.r_[i, j], np.r_[j, i], np.r_[len0, len0]
    return pair


def _coarsen(labels, palette, minimum, cartoon, *, budget=0):
    """Merge an insignificant region with a TOUCHING paint, never punch a hole."""
    h, w = labels.shape
    col = palette.astype(np.float32)
    lab = _lab(col)
    for iteration in range(6 if budget else 5):
        parts, tone = components(labels)
        n = len(tone)
        if n <= 2 or (budget and n - 1 <= budget) or (not budget and minimum == 0):
            break
        a, b, common = _adjacent(parts, n)
        valid = (a > 0) & (b > 0)
        a, b, common = a[valid], b[valid], common[valid].astype(float)
        if not a.size:
            break
        areas = np.bincount(parts.ravel(), minlength=n)
        contact = np.bincount(a, weights=common, minlength=n)
        shade = lab[tone]
        v = shade[a] - shade[b]
        diff = np.sqrt(np.einsum("ij,ij->i", v, v))
        strength = np.bincount(a, weights=common * diff, minlength=n) / np.maximum(1.0, contact)
        # Ignore soft islands and JPEG crumbs more aggressively than a dark
        # stroke, the glint of an eye, or a small, isolated saturated accent.
        short = 2 * areas / np.maximum(1, contact)
        if budget:
            salience = (areas**0.82) * (strength + 0.023) ** 1.42 + contact * (strength**1.8) * 0.85
            salience[0] = np.inf
            order = np.empty(n, dtype=np.int32)
            order[np.argsort(salience, kind="stable")] = np.arange(n)
            small = (order < n - 1 - budget) & (contact > 0)
            direction = order[b] > order[a]
        else:
            scale = min(3.0, max(0.5, max(h, w) / 540))
            cutoff = minimum * (0.22 + 1.34 * scale**1.4) * np.clip((0.17 / (strength + 0.017)) ** 1.8, 0.18, 5)
            if cartoon:
                # One-pixel bands in areas of similar colour are not hidden
                # outlines. Keep narrow regions with real contrast.
                low = (short < 1.45 * min(1.6, scale + 0.4)) & (strength < 0.115)
                cutoff[low] *= 5
                # Thin fragments bounded by two candidate paints often encode
                # an edge mixture. Preserve dark crests and saturated details.
                if len(a):
                    edge_sort = np.lexsort((-common, a))
                    ranked = a[edge_sort]
                    start = np.flatnonzero(np.r_[True, ranked[1:] != ranked[:-1]])
                    start = start[np.diff(np.r_[start, len(ranked)]) > 1]
                    p, q = edge_sort[start], edge_sort[start + 1]
                    ix = a[p]
                    c = col[tone]
                    base = c[b[p]]
                    d = c[b[q]] - base
                    rel = c[ix] - base
                    energy = np.maximum(1.0, (d * d).sum(1))
                    frac = (rel * d).sum(1) / energy
                    err = ((rel - frac[:, None] * d) ** 2).sum(1)
                    mix = (
                        (err < 330 + energy * 0.015)
                        & (frac > -0.025)
                        & (frac < 1.025)
                        & (common[q] > contact[ix] * 0.19)
                    )
                    # JPEG chroma subsampling also produces a saturated
                    # overshoot just beside a very high-contrast step.
                    broad = (areas[b[p]] > 4 * areas[ix]) & (areas[b[q]] > 4 * areas[ix])
                    flank = (common[q] > contact[ix] * 0.17) & broad
                    weak = np.minimum(diff[p], diff[q]) < 0.16
                    streak = (
                        (short[ix] < 1.44) & flank & ((energy > 20000) & weak | (err < 1800) & (energy > 15000))
                    )
                    fine = (short[ix] < 1.36) & flank & (energy > 25000) & (areas[ix] < minimum * 3.2)
                    blend = mix & (short[ix] < 1.48)
                    cutoff[ix[blend | streak | fine]] = minimum * min(30, 5 + scale * 7)
                # Compact, supported light inlays on a single paint are
                # often eye highlights, even at just 3x3 pixels.
                degree = np.bincount(a, minlength=n)
                bright = col[tone[a]].mean(1) - col[tone[b]].mean(1) > 22
                glint = a[(degree[a] == 1) & bright & (short[a] >= 1.04)]
                cutoff[glint] = np.minimum(cutoff[glint], minimum * 0.5 * scale)
                cutoff *= np.where(short < 1.2, 1.95, 1.0)
                cutoff = np.maximum(cutoff, np.minimum(12, minimum * (0.30 + 0.68 * scale**1.4)))
            small = areas < cutoff
            small[0] = False
            direction = (areas[b] > areas[a]) | ((areas[b] == areas[a]) & (b < a))
        # Edges form a DAG toward larger/more important regions. This makes
        # the simultaneous reduction deterministic even for a checkerboard.
        keep = small[a] & direction
        if cartoon and not budget and iteration < 2:
            keep &= diff < (0.115 + 0.08 * iteration)
            if not np.any(keep):
                continue
        if not np.any(keep):
            break
        a, b = a[keep], b[keep]
        cost = (0.042 + diff[keep]) / (common[keep] ** 0.53)
        order = np.lexsort((b, cost, a))
        a, b = a[order], b[order]
        first = np.r_[True, a[1:] != a[:-1]]
        parent = np.arange(n)
        parent[a[first]] = b[first]
        while not np.array_equal(parent, parent[parent]):
            parent = parent[parent]
        labels = tone[parent[parts]]
    else:
        return components(labels)
    return parts, tone


def exterior(labels, candidate):
    """Discard only edge-connected background, e.g. black outside a sticker."""
    bg, _ = components(np.where(candidate, 0, -1))
    boundary = np.unique(np.concatenate((bg[0], bg[-1], bg[:, 0], bg[:, -1])))
    remove = np.zeros(int(bg.max()) + 1, bool)
    remove[boundary] = True
    remove[0] = False
    # A transparent frame may already have been stripped from a clipped image.
    if not remove.any() and np.any(labels < 0):
        edge = np.zeros_like(candidate)
        for nb in _neighbors(labels):
            edge |= nb < 0
        remove[bg[edge]] = True
        remove[0] = False
    return remove[bg]


@dataclass(slots=True)
class Regions:
    parts: np.ndarray
    tones: np.ndarray
    paints: np.ndarray
    rgb: np.ndarray
    alpha: np.ndarray
    background: np.ndarray | None = None


def separate(rgba, cfg, drop=None):
    valid = rgba[:, :, 3] >= cfg.alpha
    valid &= rgba[:, :, 3] > 0
    if not np.any(valid):
        raise ValueError("没有可见像素，请调整透明阈值")
    cartoon = cfg.preset == "anime"
    rgb, confidence = _clean(rgba[:, :, :3], valid, cfg.noise)
    if cfg.preset == "gray":
        g = rgb[:, :, 0] * 0.2126 + rgb[:, :, 1] * 0.7152 + rgb[:, :, 2] * 0.0722
        labels = np.rint(g * (cfg.colors - 1) / 255.0).astype(np.int16)
        palette = np.repeat(np.rint(np.linspace(0, 255, cfg.colors)).astype(np.uint8)[:, None], 3, axis=1)
    else:
        labels, palette = _train(rgb, confidence, cfg.colors, cartoon)
    labels[~valid] = -1
    _fringes(rgb, labels, palette)
    if cartoon:
        _polish(rgb, labels, palette, cfg.noise)
    if drop is not None:
        d = np.abs(palette.astype(np.float32) - drop)
        remove = (0.78 * d.max(1) + 0.22 * d.mean(1)) <= cfg.tolerance * 2.55
        gone = remove[labels] & valid
        if cfg.ignore == "edge" and cartoon:
            gone = exterior(labels, gone)
        labels[gone] = -1
    if not np.any(labels >= 0):
        raise ValueError("去底后没有可见色块，请降低容差")
    parts, tones = _coarsen(labels, palette, cfg.noise, cartoon)
    return Regions(parts, tones, palette, rgba[:, :, :3], rgba[:, :, 3], drop)


def _collapse(source, budget):
    """Agglomerate adjacent paints with a live cost per boundary.

    A static ranking can erase *every* fragment of a dark line simultaneously.
    Rebuilding contacts after each merge gives the joined stroke a new area
    and makes it more expensive to remove. Reuse the larger pigment, preserving
    palette identity and never inventing a translucent colour.
    """
    from heapq import heapify, heappop, heappush

    parts, tone = source.parts, source.tones
    n = len(tone)
    size = np.bincount(parts.ravel(), minlength=n).tolist()
    a, b, length = _adjacent(parts, n)
    edges = [{} for _ in range(n)]
    boundary = [0] * n
    for i, j, d in zip(a.tolist(), b.tolist(), length.tolist()):
        if i and j:
            edges[i][j] = d
            boundary[i] += d
    lab = _lab(source.paints.astype(np.float32))
    rgb = source.paints.astype(float) / 255.0
    # A small RGB term reduces the tendency to over-value almost-black detail.
    gap = 0.73 * np.linalg.norm(lab[:, None] - lab, axis=-1) + 0.16 * np.linalg.norm(
        rgb[:, None] - rgb, axis=-1
    )
    loss = (gap**1.65).tolist()
    hue = tone.tolist()
    parent = list(range(n))

    def rank(i, j):
        if (size[i], i) > (size[j], j):
            i, j = j, i
        cost = loss[hue[i]][hue[j]] * size[i] ** 0.78
        weight = max(1.0, boundary[i] / edges[i][j]) ** 0.29
        # A small enclosed high-contrast accent can carry more information
        # than one of several neighbouring background shading levels.
        if len(edges[i]) == 1:
            weight *= 1.45
        return cost * weight, i, j

    queue = [rank(i, j) for i in range(1, n) for j in edges[i] if i < j]
    heapify(queue)
    pending = n - 1
    while queue:
        old, i, j = heappop(queue)
        if j not in edges[i]:
            continue
        best = rank(i, j)
        if old != best[0] or best[1] != i:
            heappush(queue, best)
            continue
        if pending <= budget and old > 0:
            break
        parent[i] = j
        pending -= 1
        size[j] += size[i]
        boundary[j] += boundary[i] - 2 * edges[j].pop(i)
        del edges[i][j]
        for k, d in edges[i].items():
            del edges[k][i]
            edges[k][j] = edges[j][k] = edges[j].get(k, 0) + d
            heappush(queue, rank(j, k))
        edges[i].clear()
    roots = np.asarray(parent, dtype=np.int32)
    while not np.array_equal(roots, roots[roots]):
        roots = roots[roots]
    return components(tone[roots[parts]])


def with_budget(source, faces):
    if not faces or len(source.tones) - 1 <= faces:
        return source
    if len(source.tones) <= 5500:
        parts, tones = _collapse(source, faces)
    else:
        parts, tones = _coarsen(source.tones[source.parts], source.paints, 0, True, budget=faces)
    return Regions(parts, tones, source.paints, source.rgb, source.alpha, source.background)
