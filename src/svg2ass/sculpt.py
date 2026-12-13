"""Local edits in vector space. Preserve unaffected curves and object order."""

from __future__ import annotations

from dataclasses import replace

from .geometry import Contour, Node, Rect, assembled, contours, dot, fresh, norm, outline, rdp
from .path_math import combine
from .svg import validate_path


def candidates(doc, box):
    for i in doc.editable if doc.selection else range(len(doc.items)):
        s = doc.items[i]
        if s.visible and not s.locked and s.opacity > 0 and s.extents().intersects(box):
            yield i, s


def _footprint(points, diameter):
    path = fresh()
    if len(points) == 1 or all(p == points[0] for p in points):
        path.addEllipse(points[0], diameter / 2, diameter / 2)
    else:
        poly = rdp(points, max(0.06, diameter * 0.008))
        path.moveTo(poly[0])
        for p in poly[1:]:
            path.lineTo(p)
        path = outline(path, diameter)
    return path


def erase(doc, points, diameter, whole=False):
    if not points:
        return 0
    path = _footprint(points, diameter)
    box = path.boundingRect()
    changes = {}
    for i, s in candidates(doc, box):
        paints = [(s.path, s.fill)] if s.fill else []
        if s.stroke:
            behind = s.outside and s.fill
            paints.insert(
                0 if behind else len(paints), (outline(s.path, s.width * (2 if behind else 1)), s.stroke)
            )
        if not any(p.intersects(path) for p, _ in paints):
            continue
        changes[i] = []
        if whole:
            continue
        for p, color in paints:
            if not p.intersects(path):
                remain = p
            else:
                remain = combine(p, path, "minus")
            if not remain.isEmpty():
                validate_path(remain)
                changes[i].append(replace(s, path=remain, fill=color, stroke=None, outside=False))
    if not changes:
        return 0
    output, ids = [], []
    for i, s in enumerate(doc.items):
        new = changes.get(i, [s])
        if i in doc.selection:
            ids.extend(range(len(output), len(output) + len(new)))
        output.extend(new)
    doc.set_items(output, "擦除对象" if whole else "局部擦除", ids)
    return len(changes)


def _near(pts, c, r):
    dx = max(min(p.x() for p in pts) - c.x(), c.x() - max(p.x() for p in pts), 0.0)
    dy = max(min(p.y() for p in pts) - c.y(), c.y() - max(p.y() for p in pts), 0.0)
    return dx * dx + dy * dy < r * r


def prepare(doc, center, radius):
    """Subdivide only the spans affected by the brush. Locked objects are skipped."""
    box = Rect(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
    cache = {}
    budget = 0
    for i, s in candidates(doc, box):
        if s.path.elementCount() > 120000:
            raise ValueError("请先简化或拆分该路径再使用推拉工具")
        parts = contours(s.path)
        active = False
        for part in parts:
            j = 0
            while j < len(part.nodes) - (0 if part.closed else 1):
                a, b = part.nodes[j], part.nodes[(j + 1) % len(part.nodes)]
                controls = (
                    a.p,
                    a.outgoing if a.outgoing is not None else a.p,
                    b.incoming if b.incoming is not None else b.p,
                    b.p,
                )
                if _near(controls, center, radius):
                    size = sum(norm(controls[t + 1] - controls[t]) for t in range(3))
                    if size > radius * 0.5:
                        part.split(j, 0.5)
                        budget += 1
                        if budget > 12000:
                            raise ValueError("笔刷覆盖的路径太多，请缩小笔刷或先选中要推拉的图形")
                        continue
                    if norm(a.p - center) < radius or norm(b.p - center) < radius:
                        active = True
                j += 1
        if active:
            budget += sum(len(part.nodes) for part in parts)
            if budget > 30000:
                raise ValueError("请先选择要推拉的对象或拆分路径")
            cache[i] = (s, parts)
    return cache


def pull(cache, center, radius, delta):
    """Compact cubic falloff. Transform endpoint tangents with the same Jacobian."""
    result = {}
    rr = radius * radius
    for i, (s, parts) in cache.items():
        output = []
        for part in parts:
            d = []
            nodes = []
            for n in part.nodes:
                v = n.p - center
                q = min(1.0, dot(v, v) / rr)
                weight = (1.0 - q) ** 2 * (1.0 + 2.0 * q)
                d.append(v * (12.0 * q * (q - 1.0) / rr))
                nodes.append(Node(n.p + delta * weight))
            for k, a, b in part.edges():
                j = (k + 1) % len(nodes)
                p, t = nodes[k], nodes[j]
                if a.outgoing is None and b.incoming is None and p.p == a.p and t.p == b.p:
                    continue
                u = a.outgoing - a.p if a.outgoing is not None else (b.p - a.p) / 3
                v = b.incoming - b.p if b.incoming is not None else (a.p - b.p) / 3
                p.outgoing = p.p + u + delta * dot(d[k], u)
                t.incoming = t.p + v + delta * dot(d[j], v)
            output.append(Contour(nodes, part.closed))
        path = assembled(output, s.path.fillRule())
        if not path.isEmpty():
            result[i] = replace(s, path=path)
    return result


def _brush_arc(nodes, closed, diameter, mask):
    """Refit only a brush-covered run. Keep handles on both untouched joins."""
    import numpy as np

    from .contour_fit import curve
    from .geometry import Matrix, cubic

    def point(p):
        return p.x(), p.y()

    arc = Contour(nodes, closed)
    unit = diameter / 72.0
    raw = []
    length = 0.0
    for _, a, b in arc.edges():
        raw.append(point(a.p))
        if a.outgoing is None and b.incoming is None:
            length += norm(a.p - b.p)
            if not mask.contains((a.p + b.p) * 0.5):
                return None
            continue
        u = a.outgoing if a.outgoing is not None else a.p
        v = b.incoming if b.incoming is not None else b.p
        size = norm(u - a.p) + norm(v - u) + norm(b.p - v)
        length += size
        steps = max(3, min(32, int(size / unit + 1)))
        for k in range(1, steps):
            p = cubic(a.p, u, v, b.p, k / steps)
            if not mask.contains(p):
                return None
            raw.append(point(p))
    if not closed:
        raw.append(point(nodes[-1].p))
    if length < 1e-4:
        return None
    # Never let a huge brush collapse a small island into one point.
    unit = min(unit, length / (56 if closed else 28))
    raw = np.asarray(raw)
    # Canonical direction makes coincident reversed paint edges agree.
    reverse = not closed and tuple(raw[0]) > tuple(raw[-1])
    if reverse:
        raw = raw[::-1]

    def tangent(handle, p, sign):
        if handle is None or norm(handle - p) < 1.0e-7:
            return None
        return np.array(point(handle - p)) * sign

    d0 = tangent(nodes[0].outgoing, nodes[0].p, 1.0)
    d1 = tangent(nodes[-1].incoming, nodes[-1].p, -1.0)
    ends = (d0, d1) if not reverse else tuple(-d if d is not None else None for d in (d1, d0))
    path = curve(raw / unit, 82, True, 46, 50, 0.4, closed, 3.2, ends)
    if path.isEmpty():
        return None
    if closed:

        def area(points):
            x, y = points.T
            return float(x @ np.roll(y, -1) - y @ np.roll(x, -1))

        poly = path.toSubpathPolygons(Matrix.fromScale(4, 4))
        if not poly:
            return None
        old = area(raw / unit)
        new = area(np.array([point(p) for p in poly[0]]) / 4.0)
        if abs(old) < 0.001 or not 0.85 < new / old < 1.15:
            return None
    out = contours(Matrix.fromScale(unit, unit).map(path))
    if not out or len(out[0].nodes) < (3 if closed else 2):
        return None
    if reverse:
        out[0].reverse()
    fitted = out[0].nodes
    if not closed:
        fitted[0].p = nodes[0].p
        fitted[-1].p = nodes[-1].p
        fitted[0].incoming = nodes[0].incoming
        fitted[-1].outgoing = nodes[-1].outgoing
    return fitted


def _brush_part(part, mask, diameter):
    nodes = part.nodes
    active = [mask.contains(n.p) for n in nodes]
    if sum(active) < 3:
        return False
    if part.closed and all(active):
        if len(nodes) < 6:
            return False
        result = _brush_arc(nodes, True, diameter, mask)
        if not result:
            return False
        part.nodes = result
        return True
    if part.closed and active[0] and active[-1]:
        cut = active.index(False)
        nodes = nodes[cut:] + nodes[:cut]
        active = active[cut:] + active[:cut]
    start = 0
    changed = False
    output = []
    while start < len(nodes):
        stop = start + 1
        if active[start]:
            while stop < len(nodes) and active[stop]:
                stop += 1
        run = nodes[start:stop]
        fitted = _brush_arc(run, False, diameter, mask) if len(run) >= 3 else None
        output.extend(fitted or run)
        changed |= bool(fitted)
        start = stop
    if changed:
        part.nodes = output
    return changed


def deburr(doc, points, diameter):
    """Smooth nearby spans as a single reversible vector edit, without retracing."""
    if not points:
        return 0
    mask = _footprint(points, diameter)
    box = mask.boundingRect()
    patches = {}
    budget = 0
    for i, shape in candidates(doc, box):
        budget += shape.path.elementCount()
        if budget > 95000:
            raise ValueError("笔刷覆盖的路径过多，请先选中要去毛边的对象")
        parts = contours(shape.path)
        touched = False
        for part in parts:
            touched |= _brush_part(part, mask, diameter)
        if touched:
            path = assembled(parts, shape.path.fillRule())
            validate_path(path)
            if path != shape.path:
                patches[i] = replace(shape, path=path)
    if patches:
        doc.patch(patches, "局部去毛边")
    return len(patches)
