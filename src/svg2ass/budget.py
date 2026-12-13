"""Complexity accounting and geometry reduction.

One face is an independently painted object (holes stay with its outer ring).
An open centerline also occupies one slot. An anchor is an on-curve point,
excluding handles and repetitions of a closing point.
"""

from __future__ import annotations

import math
from dataclasses import replace
from heapq import heappop, heappush

from PySide6.QtGui import QColor, QImage, QPainter, QPen

from .geometry import Contour, P, assembled, contours, cross, dot, mix, norm, union_rects, unit


def anchor_count(path):
    n = path.elementCount()
    count = 0
    start = last = None
    i = 0
    while i < n:
        e = path.elementAt(i)
        if e.isMoveTo():
            if start is not None and start == last:
                count -= 1
            start = (e.x, e.y)
        elif e.isCurveTo():
            i += 2
            e = path.elementAt(i)
        last = (e.x, e.y)
        count += 1
        i += 1
    if start is not None and start == last:
        count -= 1
    return max(0, count)


def counts(items):
    total = controls = 0
    for s in items:
        if s._anchors is None:
            object.__setattr__(s, "_anchors", anchor_count(s.path))
        total += s._anchors
        controls += s.path.elementCount()
    return len(items), total, controls


def _weights(items):
    """Estimate visible coverage and edge salience with an object-index pass."""
    if len(items) <= 1:
        return [1.0] if items else []
    bounds = union_rects(s.extents() for s in items)
    ratio = min(3.0, 1100 / max(1.0, bounds.width(), bounds.height()))
    w = max(2, math.ceil(bounds.width() * ratio) + 2)
    h = max(2, math.ceil(bounds.height() * ratio) + 2)
    image = QImage(w, h, QImage.Format.Format_RGB32)
    image.fill(0xFF000000)
    painter = QPainter(image)
    painter.translate(1, 1)
    painter.scale(ratio, ratio)
    painter.translate(-bounds.topLeft())
    rgb = [[0.0, 0.0, 0.0]]
    boxes = []
    for i, item in enumerate(items, 1):
        index = QColor.fromRgb(i)
        if item.fill:
            painter.fillPath(item.path, index)
        if item.stroke:
            painter.strokePath(item.path, QPen(index, max(item.width, 0.75 / ratio)))
        rgb.append(QColor(item.fill or item.stroke or "#000000").getRgb()[:3])
        box = item.extents()
        boxes.append(max(0.01, box.width() * box.height() * ratio * ratio))
    painter.end()
    import numpy as np

    ids = np.frombuffer(image.constBits(), dtype=np.uint32).reshape(h, w) & 0x00FFFFFF
    rgb = np.asarray(rgb, dtype=np.float32)
    area = np.bincount(ids.ravel(), minlength=len(items) + 1).astype(float)
    salience = np.zeros_like(area)
    for a, b in ((ids[:, :-1], ids[:, 1:]), (ids[:-1, :], ids[1:, :])):
        diff = a != b
        x, y = a[diff], b[diff]
        contrast = np.linalg.norm(rgb[x] - rgb[y], axis=1) / 255.0
        contrast[(x == 0) | (y == 0)] = 1.0
        for samples in (x, y):
            salience += np.bincount(samples, weights=contrast**1.5, minlength=len(area))
    result = area[1:] + salience[1:] * 1.65 + np.asarray(boxes) * 0.018
    # Weight strokes by recognisability, keep large underpainted bases viable.
    # A subpixel sliver with a large external keyline should not outscore
    # a whole label just because the outline covers many pixels.
    weights = []
    for value, s in zip(result, items):
        if s.fill and s.stroke and s.outside and s.width > 0:
            narrow = min(s.bounds.width(), s.bounds.height())
            value *= max(0.25, min(1.0, narrow / s.width))
        weights.append(float(value) * max(0.05, s.opacity))
    return weights


def _minimum(part):
    return min(len(part.nodes), 3 if part.closed else 2)


def _least(data):
    return sum(_minimum(part) for part in data)


def _curvature(node):
    left, right = node.incoming, node.outgoing
    if left is None or right is None:
        return 0.0
    return abs(cross(left - node.p, right - node.p)) * 0.14


def _simplify_parts(parts, goal, smooth):
    """Visvalingam-Whyatt elimination; never drop an open path endpoint.

    Kept adjacent cubic spans are exact. For a removed span the endpoint
    tangents are refitted to the chord length if the original was curved.
    """
    links = []
    protect = sum(min(len(part.nodes), 4 if part.closed else 2) for part in parts) <= goal

    def floor(part):
        return min(len(part.nodes), 4) if protect and part.closed else _minimum(part)

    count = 0
    pq = []

    def enqueue(k, i, previous=0.0):
        part = parts[k]
        left, right, live, version, remain = links[k]
        if i < 0 or not live[i] or remain <= floor(part):
            return
        a, b = left[i], right[i]
        if a < 0 or b < 0:
            return
        prev, cur, nxt = part.nodes[a], part.nodes[i], part.nodes[b]
        area = abs(cross(cur.p - prev.p, nxt.p - cur.p)) * 0.5
        # Curved spans and reversals deserve more protection than collinear runs.
        if dot(unit(cur.p - prev.p), unit(nxt.p - cur.p)) < -0.45:
            area += min(norm(cur.p - prev.p), norm(nxt.p - cur.p)) ** 2
        # Flat runs meeting an oblique corner carry structure even when the
        # neighbouring bevel is short. A missing corner can tilt an entire rail.
        for span in (cur.p - prev.p, nxt.p - cur.p):
            if min(abs(span.x()), abs(span.y())) < 0.18 and norm(span) > 16:
                area *= 12.0
        weight = max(previous, area + _curvature(cur))
        version[i] += 1
        heappush(pq, (weight, k, i, version[i]))

    for k, part in enumerate(parts):
        n = len(part.nodes)
        count += n
        left = [n - 1 if part.closed else -1] + list(range(n - 1))
        right = list(range(1, n)) + [0 if part.closed else -1]
        links.append([left, right, [True] * n, [0] * n, n])
        for i in range(n):
            enqueue(k, i)
    while pq and count > goal:
        weight, k, i, v = heappop(pq)
        left, right, live, version, remain = links[k]
        if not live[i] or version[i] != v or remain <= floor(parts[k]):
            continue
        prev, nxt = left[i], right[i]
        live[i] = False
        links[k][4] -= 1
        count -= 1
        right[prev], left[nxt] = nxt, prev
        enqueue(k, prev, weight)
        enqueue(k, nxt, weight)
    output = []
    for k, part in enumerate(parts):
        left, right, live, _, _ = links[k]
        nodes = [replace(p) for p in part.nodes]
        n = len(nodes)
        for i, node in enumerate(nodes):
            if not live[i] or right[i] < 0 or right[i] == (i + 1) % n:
                continue
            j = right[i]
            dest = nodes[j]
            gap = norm(dest.p - node.p)
            node.outgoing = None
            dest.incoming = None
            if smooth and gap > 0.001:
                fit = _refit_arc(part, i, j)
                if fit:
                    node.outgoing, dest.incoming = fit
                    continue
                # Fit over the actual removed span. Extrapolating an endpoint
                # tangent over a long straight edge easily produces large bows.
                span = []
                m = i
                while m != j:
                    a, b = part.nodes[m], part.nodes[(m + 1) % n]
                    if a.outgoing is not None or b.incoming is not None:
                        p1 = a.outgoing if a.outgoing is not None else a.p
                        p2 = b.incoming if b.incoming is not None else b.p
                        span.append((a.p + p1 * 3 + p2 * 3 + b.p) / 8)
                    m = (m + 1) % n
                    if m != j:
                        span.append(part.nodes[m].p)
                axis = unit(dest.p - node.p)
                ortho = P(-axis.y(), axis.x())
                heights = [dot(p - node.p, ortho) for p in span]
                magnitude = max([abs(v) for v in heights], default=0)
                if magnitude < 0.36 or magnitude > gap * 0.66:
                    continue
                ab = bc = ac = rhs1 = rhs2 = 0.0
                data = []
                for p, hh in zip(span, heights):
                    t = dot(p - node.p, axis) / gap
                    if 0 < t < 1:
                        b1, b2 = 3 * (1 - t) ** 2 * t, 3 * t * t * (1 - t)
                        ab += b1 * b1
                        bc += b2 * b2
                        ac += b1 * b2
                        rhs1 += b1 * hh
                        rhs2 += b2 * hh
                        data.append((b1, b2, hh))
                det = ab * bc - ac * ac
                if det < 1e-7 or not data:
                    continue
                limit = magnitude * 1.8
                av = min(limit, max(-limit, (rhs1 * bc - rhs2 * ac) / det))
                bv = min(limit, max(-limit, (rhs2 * ab - rhs1 * ac) / det))
                if sum((x * av + y * bv - z) ** 2 for x, y, z in data) < 0.7 * sum(z * z for x, y, z in data):
                    node.outgoing = mix(node.p, dest.p, 1 / 3) + ortho * av
                    dest.incoming = mix(node.p, dest.p, 2 / 3) + ortho * bv
        output.append(Contour([v for v, on in zip(nodes, live) if on], part.closed))
    return output


def _allocate(sizes, mins, weights, cap):
    result = mins.copy()
    remaining = cap - sum(mins)
    while remaining > 0:
        slots = [i for i, n in enumerate(sizes) if n > result[i]]
        if not slots:
            break
        weight = [math.sqrt((sizes[i] - result[i]) * math.sqrt(max(0.01, weights[i]))) for i in slots]
        total = sum(weight)
        quotas = [v * remaining / total for v in weight]
        adjusted = 0
        for i, q in zip(slots, quotas):
            take = min(int(q), sizes[i] - result[i])
            result[i] += take
            adjusted += take
        remaining -= adjusted
        if not adjusted:
            for j in sorted(range(len(slots)), key=lambda i: quotas[i], reverse=True)[:remaining]:
                result[slots[j]] += 1
                remaining -= 1
    return result


def constrain(items, faces=0, nodes=0, smooth=True, *, source_indices=None, layer_share=None):
    """Meet two independent hard limits. Source items are never mutated.

    A previously traced vector document should benefit from the same layer
    allocation as a fresh trace. Keep the source-to-result mapping associated
    with the winning candidate, even when input objects are interleaved.
    """
    faces, nodes = int(faces), int(nodes)
    result, report = _reduce(items, faces, nodes, smooth, source_indices, layer_share)
    if (
        layer_share is None
        and 3 <= nodes < report["original_nodes"] <= 12000
        and 1 < len(items) <= 1800
        and report["dropped"] > max(0, len(items) - (faces or len(items)))
        and len({(item.fill, item.stroke) for item in items}) > 1
    ):
        box = union_rects(s.extents() for s in items)
        if box.width() > 0 and box.height() > 0:
            score = raster_error(items, box.topLeft(), box.width(), box.height())
            baseline = score(result)
            if baseline > 1.0:
                indices = [] if source_indices is not None else None
                alternative, details = _reduce(items, faces, nodes, smooth, indices, 0.1)
                if score(alternative) + 0.025 < baseline:
                    if source_indices is not None:
                        source_indices[:] = indices
                    return alternative, details
    return result, report


def _reduce(items, faces, nodes, smooth, source_indices, layer_share):
    if faces < 0 or nodes < 0:
        raise ValueError("复杂度上限不能为负数")
    if 0 < nodes < 3:
        raise ValueError("总锚点上限至少为 3，填 0 表示不限")
    count, anchors, _ = counts(items)
    report = {
        "original_faces": count,
        "original_nodes": anchors,
        "limited": False,
        "nodes": anchors,
        "faces": count,
        "dropped": 0,
        "removed_holes": 0,
    }
    if (not faces or count <= faces) and (not nodes or anchors <= nodes):
        if source_indices is not None:
            source_indices[:] = range(count)
        return list(items), report
    report["limited"] = True
    importance = _weights(items)
    order = sorted(range(len(items)), key=lambda i: importance[i], reverse=True)
    if faces:
        order = order[:faces]
    if nodes:
        order = order[: max(1, nodes // 2)]
    chosen = sorted(order)
    if not nodes or sum(anchor_count(items[i].path) for i in chosen) <= nodes:
        result = [items[i] for i in chosen]
        retained_ids = chosen
    else:
        # Minimise missing areas before reducing fine details. Preserve inner
        # rings where feasible. Very tight budgets may require dropping holes.
        groups = []
        rest = nodes
        # Reserve room for details on large silhouettes. Allocating only the
        # topological minimum to hundreds of tiny rings destroys the structure.
        reserve = 0
        multicolor = len({(item.fill, item.stroke) for item in items}) > 1
        ratio, min_detail = (0.83, 8) if multicolor else (0.56, 4)
        if multicolor and layer_share is not None:
            # For dense colour stacks the upper paint often defines the
            # silhouette. Allow a larger share of the budget for these layers.
            ratio, min_detail = layer_share, (3 if layer_share < 0.18 else 4)

        def floor_for(parts):
            if len(parts) == 1 and len(parts[0].nodes) <= 8:
                return len(parts[0].nodes)
            return sum(min(len(p.nodes), max(min_detail, math.ceil(len(p.nodes) * ratio))) for p in parts)

        for i in order:
            if rest < 2:
                break
            parts = contours(items[i].path)
            if not parts:
                continue
            cost = _least(parts)
            richness = floor_for(parts)
            if groups and (cost > rest or reserve + richness > nodes):
                if rest < 3 or reserve > nodes * 0.96:
                    break
                continue
            reserve += richness
            if cost > rest:
                if groups and rest < 3:
                    continue
                # Keep the largest outer ring, then the largest counters.
                parts.sort(
                    key=lambda p: p.as_path().boundingRect().width() * p.as_path().boundingRect().height(),
                    reverse=True,
                )
                retained = []
                cost = 0
                for part in parts:
                    add = _minimum(part)
                    if cost + add <= rest:
                        retained.append(part)
                        cost += add
                if not retained:
                    continue
                report["removed_holes"] += len(parts) - len(retained)
                parts = retained
            groups.append((i, parts))
            rest -= cost
        if not groups:
            raise ValueError("上限不足以容纳一个图形，请提高锚点上限")
        groups.sort(key=lambda r: r[0])
        sizes = [sum(len(p.nodes) for p in parts) for _, parts in groups]
        floors = [floor_for(parts) for _, parts in groups]
        minimums = floors if sum(floors) <= nodes else [_least(parts) for _, parts in groups]
        quotas = _allocate(sizes, minimums, [importance[i] for i, _ in groups], nodes)
        result, retained_ids = [], []
        for (i, parts), goal, n in zip(groups, quotas, sizes):
            if goal < n:
                parts = _simplify_parts(parts, goal, smooth)
            item = items[i]
            path = assembled(parts, item.path.fillRule())
            if not path.isEmpty():
                result.append(replace(item, path=path))
                retained_ids.append(i)
    final, points, _ = counts(result)
    report.update(faces=final, nodes=points, dropped=count - final)
    if (faces and final > faces) or (nodes and points > nodes):
        raise ValueError("当前路径无法在该上限内保持有效，请略微提高限制")
    if source_indices is not None:
        source_indices[:] = retained_ids
    return result, report


def raster_error(items, origin, width, height):
    """Bounded premultiplied-colour error, including loss of opacity."""
    import numpy as np

    from .storage import rasterize

    zoom = min(1.0, 480 / max(width, height))

    def sample(objects):
        image = rasterize(objects, width, height, origin, zoom)
        # ARGB32 in native byte order. Work on owned, signed 16-bit data.
        argb = np.frombuffer(image.constBits(), np.uint32).reshape(-1, 1)
        return ((argb >> np.array([0, 8, 16, 24], dtype=np.uint32)) & 255).astype(np.int16)

    reference = sample(items)
    area = max(1, np.count_nonzero(reference[:, 3]))

    def measure(objects):
        delta = np.abs(sample(objects) - reference)
        return float(delta.sum() + 2 * delta[:, 3].sum()) / (3 * area)

    return measure


def _refit_arc(part, i, j):
    """Fit one cubic between the end tangents of a chain of cubic segments.

    Complex numbers keep the iterative projection loop in native arithmetic.
    Converting each sample to a QPointF would dominate colour-trace reduction.
    """
    nodes = part.nodes
    if nodes[i].outgoing is None or nodes[j].incoming is None:
        return None

    def xy(point):
        return complex(point.x(), point.y())

    def scalar(u, v):
        return u.real * v.real + u.imag * v.imag

    a, b = xy(nodes[i].p), xy(nodes[j].p)
    t0, t1 = xy(nodes[i].outgoing) - a, xy(nodes[j].incoming) - b
    if min(abs(t0), abs(t1)) < 1e-8:
        return None
    t0 /= abs(t0)
    t1 /= abs(t1)
    dp = scalar(t0, t1)
    span = [a]
    arc = [0.0]
    k = i
    while k != j:
        n, m = nodes[k], nodes[(k + 1) % len(nodes)]
        if n.outgoing is None or m.incoming is None:
            return None
        p0, p1, p2, p3 = xy(n.p), xy(n.outgoing), xy(m.incoming), xy(m.p)
        for s in range(1, 9):
            t = s * 0.125
            u = 1.0 - t
            pt = p0 * (u**3) + p1 * (3 * u * u * t) + p2 * (3 * u * t * t) + p3 * (t**3)
            arc.append(arc[-1] + abs(pt - span[-1]))
            span.append(pt)
        k = (k + 1) % len(nodes)
    length = arc[-1]
    if length < 1e-5 or abs(b - a) < 0.39 * length:
        return None
    params = [s / length for s in arc]
    for _ in range(4):
        aa = bb = ab = cc = ee = 0.0
        for pt, t in zip(span, params):
            u = 1.0 - t
            v1, v2 = 3 * u * u * t, 3 * u * t * t
            residual = pt - a * (u**3 + v1) - b * (t**3 + v2)
            aa += v1 * v1
            bb += v2 * v2
            ab += v1 * v2 * dp
            cc += v1 * scalar(residual, t0)
            ee += v2 * scalar(residual, t1)
        det = aa * bb - ab * ab
        if det < 1e-8:
            return None
        al, be = (cc * bb - ee * ab) / det, (ee * aa - cc * ab) / det
        if not (0 < al < 0.8 * length and 0 < be < 0.8 * length):
            return None
        x, y = a + t0 * al, b + t1 * be
        d1, d2, d3 = x - a, y - x, b - y
        worst = 0.0
        for k in range(1, len(params) - 1):
            pt, t = span[k], params[k]
            u = 1.0 - t
            diff = a * (u**3) + x * (3 * u * u * t) + y * (3 * u * t * t) + b * (t**3) - pt
            worst = max(worst, abs(diff))
            first = (d1 * (u * u) + d2 * (2 * t * u) + d3 * (t * t)) * 3
            second = ((d2 - d1) * u + (d3 - d2) * t) * 6
            den = scalar(first, first) + scalar(diff, second)
            if den > 1e-9:
                params[k] = min(params[k + 1], max(params[k - 1], t - scalar(first, diff) / den))
    if worst <= max(0.9, 0.056 * length):
        return P(x.real, x.imag), P(y.real, y.imag)
    return None
