"""A planar paint graph shared by all faces of the trace.

Grid edges are directed with the owning component to their right in screen
coordinates.  A signed chain number refers to the same curve in either
direction.  Stacking cancels internal chains before emitting a lower layer.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import hypot

import numpy as np

from .contour_fit import curve
from .geometry import P, Shape, fresh
from .trace_options import PRESETS


def _crossings(regions):
    """Subpixel localization by conservation of coverage across each edge."""
    labels = regions.parts
    h, w = labels.shape
    table = regions.paints[regions.tones].astype(np.float32)
    if regions.background is not None:
        table[0] = regions.background
    out = []
    for axis in (0, 1):
        a = np.pad(labels, ((1, 1), (0, 0)) if axis == 0 else ((0, 0), (1, 1)))
        old, new = (a[:-1], a[1:]) if axis == 0 else (a[:, :-1], a[:, 1:])
        y, x = np.nonzero(old != new)
        if len(y) > 750000:
            raise ValueError("颜色边缘过于密集，请降低处理长边")
        i, j = old[y, x], new[y, x]
        start = (y * (w + 1) + x).astype(np.int32)
        end = start + (w + 1 if axis else 1)
        r, left_id = (i, j) if axis else (j, i)
        coord = np.column_stack((x, y)).astype(float)
        coord[:, axis] += 0.5
        inside = (x > 0) & (x < w) if axis else (y > 0) & (y < h)
        k = np.flatnonzero(inside)
        if k.size:
            y1, x1 = y[k], x[k]
            y0, x0 = y1 - (1 - axis), x1 - axis
            first, last = table[i[k]], table[j[k]]
            d = last - first
            denom = np.einsum("ij,ij->i", d, d)
            lo, hi = regions.rgb[y0, x0].astype(np.float32), regions.rgb[y1, x1].astype(np.float32)
            # If the two source pixels are mixed, their combined excess of the
            # old paint estimates the amount of its coverage past the grid line.
            offset = np.einsum("ij,ij->i", first + last - lo - hi, d) / np.maximum(denom, 520)
            offset *= np.clip(np.einsum("ij,ij->i", hi - lo, d) / np.maximum(1, denom * 0.28), 0, 1)
            blank = (i[k] == 0) | (j[k] == 0)
            if np.any(blank):
                a0, a1 = regions.alpha[y0, x0].astype(float), regions.alpha[y1, x1].astype(float)
                coverage = (a0 + a1) / 255.0 - 1.0
                offset[blank] = np.where(
                    (a0 != a1) & (np.minimum(a0, a1) < 245),
                    np.sign(a0 - a1) * coverage,
                    offset if regions.background is not None else 0.0,
                )[blank]
            coord[k, 1 - axis] += np.clip(offset, -0.49, 0.49)
        out.append((start, end, r, left_id, coord))
    return tuple(np.concatenate(pair) for pair in zip(*out))


@dataclass(slots=True)
class Chain:
    a: int
    b: int
    right: int
    left: int
    samples: np.ndarray
    loop: bool
    straight: bool
    t0: np.ndarray | None = None
    t1: np.ndarray | None = None


def _chains(regions):
    h, w = regions.parts.shape
    stride = w + 1
    src, dst, right, left, mid = _crossings(regions)
    if len(src) > 900000:
        raise ValueError("颜色边缘过于密集，请降低处理长边")
    both = np.r_[src, dst]
    # Dense integer vertex indices keep the walk linear even on photographs.
    degree = np.bincount(both, minlength=(h + 1) * stride).astype(np.uint8)
    links = np.arange(len(src), dtype=np.int32)
    adjacent = np.bincount(both, np.r_[links, links], minlength=len(degree)).astype(np.int32)
    for k in (0, w, h * stride, h * stride + w):
        degree[k] = 5
    split = degree != 2
    starts = np.flatnonzero(split[src] | split[dst]).tolist()
    used = bytearray(len(src))
    u, v = src.tolist(), dst.tolist()
    chains = []

    def walk(it, loop):
        for index in it:
            if used[index]:
                continue
            start = u[index] if loop or split[u[index]] else v[index]
            r, left_id = int(right[index]), int(left[index])
            if start == v[index]:
                r, left_id = left_id, r
            at = start
            order = []
            k = index
            while not used[k]:
                order.append(k)
                used[k] = 1
                at = v[k] if at == u[k] else u[k]
                if split[at]:
                    break
                k = int(adjacent[at]) - k
            if len(chains) > 70000:
                raise ValueError("色块交点过多，请提高忽略面积")
            points = mid[order]
            straight = False
            if not loop:
                x, y = start % stride, start // stride
                x1, y1 = at % stride, at // stride
                straight = (x == x1 and x in (0, w) and len(order) == abs(y - y1)) or (
                    y == y1 and y in (0, h) and len(order) == abs(x - x1)
                )
            chains.append(Chain(start, at, r, left_id, points, loop, straight))

    walk(starts, False)
    walk(range(len(src)), True)
    return chains


def _unit(v):
    return v / max(1e-9, hypot(*v))


def _junctions(chains, regions):
    """Infer a continuous contour through a T from geometry and colour contrast."""
    h, w = regions.parts.shape
    where = {}
    arms = defaultdict(list)
    colors = regions.paints[regions.tones].astype(float)
    for chain in chains:
        if chain.loop:
            continue
        distance = (
            float(np.linalg.norm(colors[chain.right] - colors[chain.left]))
            if chain.right and chain.left
            else 450.0
        )
        for k, back in ((chain.a, False), (chain.b, True)):
            if k not in where:
                where[k] = np.array([k % (w + 1), k // (w + 1)], float)
            if chain.straight:
                continue
            sample = chain.samples[-1:-7:-1] if back else chain.samples[:6]
            delta = sample[-1] - where[k]
            arms[k].append((chain, back, _unit(delta), distance, sample))
    for k, adj in arms.items():
        if len(adj) != 3 or where[k][0] in (0, w) or where[k][1] in (0, h):
            continue
        best, pair = 0, None
        for i, j in ((0, 1), (1, 2), (2, 0)):
            _, _, d0, c0, u = adj[i]
            _, _, d1, c1, v = adj[j]
            align = -float(d0 @ d1)
            if align < 0.65 or min(len(u), len(v)) < 2:
                continue
            score = align * (0.65 + 0.35 * min(1.0, min(c0, c1) / 110))
            if score > best:
                best, pair = score, (i, j)
        if not pair:
            continue
        i, j = pair
        d = _unit(adj[i][2] - adj[j][2])
        n = np.array([-d[1], d[0]])
        # Share one moved vertex with *all* incident edges. Averaging only
        # along the normal avoids sliding the tip along an outline.
        u, v = adj[i][4], adj[j][4]
        m = min(4, len(u), len(v))
        diff = 0.5 * (u[:m] + v[:m]).mean(axis=0) - where[k]
        where[k] += n * max(-0.76, min(0.76, float(n @ diff)))
        for idx, direction in ((i, d), (j, -d)):
            chain, back = adj[idx][:2]
            if back:
                chain.t1 = -direction
            else:
                chain.t0 = direction
    return where


@dataclass(slots=True)
class Mesh:
    chains: list[Chain]
    positions: dict
    areas: np.ndarray
    widths: np.ndarray


def build(regions):
    if len(regions.tones) > 30001:
        raise ValueError("色块过多，请提高忽略面积")
    pieces = _chains(regions)
    vertices = _junctions(pieces, regions)
    sizes = np.bincount(regions.parts.ravel(), minlength=len(regions.tones))
    perimeter = np.zeros(len(sizes), float)
    for edge in pieces:
        perimeter[edge.left] += len(edge.samples)
        perimeter[edge.right] += len(edge.samples)
    widths = 2 * sizes / np.maximum(1, perimeter)
    widths[0] = float("inf")
    return Mesh(pieces, vertices, sizes, widths)


def _primitive(v, cfg):
    """Recognize rectangles and circular or elliptical inlays from edge samples."""
    lo, hi = v.min(axis=0), v.max(axis=0)
    span = hi - lo
    if span.min() < 0.06:
        return None
    rect = np.minimum(v - lo, hi - v).min(axis=1).max() < 0.045
    if not rect:
        if len(v) < 7 or cfg.smoothness + cfg.deburr == 0:
            return None
        unit = (v - lo) * 2 / span - 1
        error = np.abs(np.hypot(unit[:, 0], unit[:, 1]) - 1.0) * 0.5 * max(span)
        if error.mean() > 0.235 or error.max() > 0.67:
            return None
    shape = fresh()
    if rect:
        shape.addRect(*lo, *span)
    else:
        shape.addEllipse(*lo, *span)
    x, y = v.T
    return shape if x @ np.roll(y, -1) > y @ np.roll(x, -1) else shape.toReversed()


def _square_turns(v, a, b):
    """Exact runs at a rectangular notch: do not melt a small cutout at a T."""
    if not (np.array_equal(a, np.round(a)) and np.array_equal(b, np.round(b))):
        return None
    if not np.array_equal(2 * v, np.round(2 * v)):
        return None
    vertical = v[:, 0] == np.round(v[:, 0])
    turns = np.flatnonzero(vertical[1:] != vertical[:-1]) + 1
    if len(turns) > 3:
        return None
    if len(turns) > 1 and (np.diff(turns).min() < 2 or turns[0] < 2 or len(v) - turns[-1] < 2):
        return None
    path = fresh()
    path.moveTo(*a)
    last = a
    for j in turns:
        p = np.where([vertical[j], not vertical[j]], v[j], v[j - 1])
        if np.all(p != last):
            return None
        path.lineTo(*p)
        last = p
    if np.all(last != b):
        return None
    path.lineTo(*b)
    return path


def _fit(edge, mesh, cfg, base):
    v = edge.samples
    if edge.loop:
        primitive = _primitive(v, cfg)
        if primitive is not None:
            return primitive
    else:
        a, b = mesh.positions[edge.a], mesh.positions[edge.b]
        if edge.straight or len(v) == 1:
            path = fresh()
            path.moveTo(*a)
            path.lineTo(*b)
            return path
        if cfg.protect_corners and (v[0, 0] * 2).is_integer() and (v[0, 1] * 2).is_integer():
            exact = _square_turns(v, a, b)
            if exact is not None:
                return exact
        v = np.concatenate(([a], v, [b]))
    width = min(mesh.widths[edge.left], mesh.widths[edge.right])
    scale = min(8.5, max(base, min(width / 4.3, len(v) / 30.0)))
    tol = 0.12 + (100 - cfg.detail) * 0.012 + cfg.smoothness * 0.0015
    return curve(
        v,
        cfg.deburr,
        cfg.protect_corners,
        cfg.corners,
        cfg.smoothness,
        tol,
        edge.loop,
        scale,
        (edge.t0, edge.t1),
    )


def _paint_plan(mesh, regions, stack):
    """Generate a bottom-to-top stack with coverage behind shared edges.

    Eliminate one paint at a time, combining adjacent regions by symmetric
    difference of signed boundaries. This keeps holes into true transparency,
    does not dilate the outside, and removes hidden outlines without expensive
    polygon Boolean operations. Guard against deeply nested, costly repeats.
    """
    n = len(mesh.areas)
    sides = [set() for _ in range(n)]
    weight = [0]
    owner = {}
    for k, c in enumerate(mesh.chains, 1):
        sides[c.right].add(k)
        sides[c.left].add(-k)
        owner[k] = c.right
        owner[-k] = c.left
        weight.append(len(c.samples))
    # Larger flat areas support small details. Adjacent shapes with the same
    # pigment stay together so that compact ASS can combine their events.
    tones = regions.tones
    areas = mesh.areas
    tone_area = np.bincount(tones[1:], weights=areas[1:])

    def rank(i):
        size = areas[i]
        band = 0 if size < 18 else 1 if size < 80 else 2 if size < 380 else 3 if size < 2100 else 4
        return (band, tone_area[tones[i]], int(tones[i]), size, i)

    order = sorted(range(1, n), key=rank)
    plan = []
    work = 0
    for i in order:
        contour = sides[i]
        if not contour:
            continue
        work += len(contour)
        plan.append((i, sorted(contour, key=abs)))
        if not stack:
            continue
        if work > 5 * len(mesh.chains) + 500:
            # Finish as adjoining shapes if the nesting is pathological.
            stack = False
            continue
        overlap = defaultdict(int)
        for k in contour:
            overlap[owner[-k]] += weight[abs(k)]
        overlap.pop(0, None)
        if not overlap:
            continue
        parent = max(overlap, key=lambda j: (overlap[j], areas[j], -j))
        base = sides[parent]
        for k in contour:
            if -k in base:
                base.remove(-k)
            else:
                base.add(k)
                owner[k] = parent
        sides[i] = None
    return reversed(plan)


def _underpaint(path, distance, loop):
    """Offset hidden copies towards the visible paint by <1 sampling pixel.

    Even when two reversed Béziers are geometrically identical, separate
    alpha compositing at their common boundary may show the layer beneath.
    Keep the top edge untouched. Use averaged curve normals at on-curve
    points, ease to zero at junctions and never touch the outside silhouette.
    """
    # Cubic controls use their corresponding endpoint normals. For a short
    # thin shape use less spread so it cannot leak into its other neighbours.
    n = path.elementCount()
    if n < 2:
        return path

    def point(i):
        e = path.elementAt(i)
        return complex(e.x, e.y)

    def normal(delta):
        return 1j * delta / max(1e-9, abs(delta))

    def vertex(z):
        return P(z.real, z.imag)

    pts = [point(i) for i in range(n)]
    anchors = [0]
    i = 1
    while i < n:
        i += 2 if path.elementAt(i).isCurveTo() else 0
        anchors.append(i)
        i += 1
    m = len(anchors) - 1
    if m == 0:
        return path
    delta = [normal(b - a) for a, b in zip(pts, pts[1:])]
    normals = [0j] * (m + 1)
    for j, k in enumerate(anchors):
        if j == 0 or j == m:
            if not loop:
                continue
            v = delta[-1] + delta[0]
        else:
            v = delta[k - 1] + delta[k]
        normals[j] = v * (distance / max(1.0, abs(v)))
    result = fresh()
    result.moveTo(vertex(pts[0] + normals[0]))
    for j, (a, b) in enumerate(zip(anchors, anchors[1:])):
        u, v = normals[j], normals[j + 1]
        z = pts[b] + v
        chord = pts[b] - pts[a]
        if b - a == 3:
            start = u or delta[a] * distance * 1.28
            end = v or delta[b - 1] * distance * 1.28
            result.cubicTo(vertex(pts[a + 1] + start), vertex(pts[b - 1] + end), vertex(z))
        elif abs(chord) > 4 and (not u or not v):
            d = delta[a] * distance * 1.25
            result.cubicTo(vertex(pts[a] + chord / 3 + d), vertex(pts[b] - chord / 3 + d), vertex(z))
        else:
            result.lineTo(vertex(z))
    if loop:
        result.closeSubpath()
    return result


def _assemble(boundary, chains, paths, hidden):
    """Euler walks on the directed subgraph. Winding cancels the inner rings."""
    out = fresh()
    edges = defaultdict(list)
    for k in boundary:
        c = chains[abs(k) - 1]
        p = hidden.get(abs(k), paths[abs(k) - 1])
        if k < 0:
            p = p.toReversed()
        if c.a == c.b:
            out.addPath(p)
        else:
            a, b = (c.a, c.b) if k > 0 else (c.b, c.a)
            edges[a].append((b, p))
    while edges:
        start = at = next(iter(edges))
        first = True
        while True:
            pool = edges[at]
            endpoint, p = pool.pop()
            if not pool:
                del edges[at]
            if first:
                out.addPath(p)
            else:
                out.connectPath(p)
            first = False
            at = endpoint
            if at == start:
                break
        out.closeSubpath()
    return out


def draw(mesh, regions, cfg):
    base = max(0.52, min(3.2, max(regions.parts.shape) / 335))
    paths = [_fit(edge, mesh, cfg, base) for edge in mesh.chains]
    paints = 255 - regions.paints if cfg.invert else regions.paints
    colors = ["#" + bytes(row).hex() for row in paints]
    name = PRESETS[cfg.preset][0]
    result = []
    count = 0
    plan = list(_paint_plan(mesh, regions, cfg.stack))
    # Determine which copy is the visible boundary. Only adjust geometry in
    # hidden layers, and only for an interface used by several layers.
    hidden = {}
    seen = {}
    if cfg.stack:
        for idx, (_, boundary) in enumerate(plan):
            for k in boundary:
                edge = mesh.chains[abs(k) - 1]
                if edge.right and edge.left:
                    seen[abs(k)] = (idx, k)
    for idx, (i, boundary) in enumerate(plan):
        for k in boundary:
            key = abs(k)
            if key not in seen:
                continue
            last, visible = seen[key]
            if idx == last:
                hidden.pop(key, None)
            elif key not in hidden:
                edge = mesh.chains[key - 1]
                width = mesh.widths[edge.right if visible > 0 else edge.left]
                amount = min(0.98, 0.36 * width, 0.14 * len(edge.samples))
                hidden[key] = _underpaint(paths[key - 1], amount if visible > 0 else -amount, edge.loop)
        path = _assemble(boundary, mesh.chains, paths, hidden)
        if path.isEmpty():
            continue
        count += path.elementCount()
        if count > 1500000:
            raise ValueError("生成的路径过多，请增大忽略面积")
        result.append(Shape(path, colors[regions.tones[i]], name=name))
    return result
