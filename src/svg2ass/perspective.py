"""Apply a four-corner projection, keeping editable cubic segments.

A perspective transform of a cubic is rational. Transforming just the four
original control points therefore gives the wrong curve. Work in homogeneous
coordinates, preserve endpoint tangents, and recursively split spans until a
Bernstein bound on the screen-space residual is below the requested tolerance.
"""

from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtGui import QPolygonF

from .geometry import LIMIT, Matrix, P, cross, fresh, norm, outline
from .svg import validate_path


def corners(bounds):
    return [bounds.topLeft(), bounds.topRight(), bounds.bottomRight(), bounds.bottomLeft()]


def projection(bounds, points):
    if len(points) != 4 or min(bounds.width(), bounds.height()) < 1e-5:
        raise ValueError("不能对零宽或零高的图形设置透视")
    if any(not math.isfinite(v) or abs(v) > LIMIT for p in points for v in (p.x(), p.y())):
        raise ValueError("角点坐标无效")
    edges = [points[(i + 1) % 4] - points[i] for i in range(4)]
    span = max(map(norm, edges))
    if any(cross(edges[i], edges[(i + 1) % 4]) <= max(1e-10, span**2 * 1e-6) for i in range(4)):
        raise ValueError("四个角须围成凸四边形，不能交叉或折回")
    m = Matrix.quadToQuad(QPolygonF(corners(bounds)), QPolygonF(points))
    if m is None or not m.isInvertible():
        raise ValueError("透视变换过于极端")
    for p, q in zip(corners(bounds), points):
        weight = m.m13() * p.x() + m.m23() * p.y() + m.m33()
        if not math.isfinite(weight) or weight < 1e-7 or norm(m.map(p) - q) > 0.002:
            raise ValueError("透视变换过于极端，请减小变形幅度")
    return m


def _half(a, b):
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5)


def _point(a):
    if a[2] <= 1e-9:
        raise ValueError("路径超出透视平面，请减小变形幅度")
    return P(a[0] / a[2], a[1] / a[2])


# Bernstein product coefficients for two cubics elevated to degree six.
_WEIGHT = tuple(
    tuple(
        (i, k - i, math.comb(3, i) * math.comb(3, k - i) / math.comb(6, k))
        for i in range(max(0, k - 3), min(k, 3) + 1)
    )
    for k in (2, 3, 4)
)


def _within(h, control, tolerance):
    # H.xyz=(X,Y,W). Bound (X - W*Bx, Y - W*By) / W over [0,1].
    # Coefficients at 0,1,5,6 vanish by position and tangent interpolation.
    limit = min(q[2] for q in h) * tolerance
    if limit <= 0:
        return False
    for row in _WEIGHT:
        xx = yy = 0.0
        for i, j, f in row:
            xx += (h[i][0] - h[i][2] * control[j].x()) * f
            yy += (h[i][1] - h[i][2] * control[j].y()) * f
        if math.hypot(xx, yy) > limit:
            return False
    return True


def _cubic(path, a, b, c, d, tol, depth=0):
    start, end = _point(a), _point(d)
    h1 = start + (P(b[0], b[1]) - start * b[2]) / a[2]
    h2 = end + (P(c[0], c[1]) - end * c[2]) / d[2]
    if _within((a, b, c, d), (start, h1, h2, end), tol):
        path.cubicTo(h1, h2, end)
        return
    if depth >= 13 or path.elementCount() > 1_000_000:
        raise ValueError("曲线在该透视下过于复杂，请减小变形幅度")
    ab, bc, cd = _half(a, b), _half(b, c), _half(c, d)
    left, right = _half(ab, bc), _half(bc, cd)
    mid = _half(left, right)
    _cubic(path, a, ab, left, mid, tol, depth + 1)
    _cubic(path, mid, right, cd, d, tol, depth + 1)


def project_path(path, m, tolerance=0.075):
    if m.isAffine():
        out = m.map(path)
        validate_path(out)
        return out
    a, b, c = m.m11(), m.m12(), m.m13()
    d, e, f = m.m21(), m.m22(), m.m23()
    g, h, k = m.m31(), m.m32(), m.m33()

    def transform(element):
        x, y = element.x, element.y
        return a * x + d * y + g, b * x + e * y + h, c * x + f * y + k

    out = fresh(path.fillRule())
    previous = None
    i = 0
    while i < path.elementCount():
        element = path.elementAt(i)
        target = transform(element)
        if element.isMoveTo():
            out.moveTo(_point(target))
        elif element.isLineTo():
            out.lineTo(_point(target))
        elif element.isCurveTo():
            handle = transform(path.elementAt(i + 1))
            end = transform(path.elementAt(i + 2))
            _cubic(out, previous, target, handle, end, tolerance)
            target = end
            i += 2
        previous = target
        i += 1
    validate_path(out)
    return out


def project_objects(objects, bounds, points, expand=False):
    """Return layers per source index, preserving the original paint order."""
    m = projection(bounds, points)
    output = {}
    total = 0
    for key, s in objects.items():
        if expand and s.stroke:
            behind = bool(s.outside and s.fill)
            stroke = outline(s.path, s.width * (2 if behind else 1))
            layer = replace(s, path=stroke, fill=s.stroke, stroke=None, outside=False, name=s.name + " 描边")
            layers = [replace(s, stroke=None, outside=False)] if s.fill else []
            layers.insert(0 if behind else len(layers), layer)
        else:
            layers = [s]
        items = []
        for item in layers:
            path = project_path(item.path, m)
            total += path.elementCount()
            if total > 2_000_000:
                raise ValueError("透视后的锚点过多，请先精简选区")
            if not path.isEmpty():
                items.append(replace(item, path=path))
        if not items:
            raise ValueError("图形发生退化，请调整角点")
        output[key] = items
    return output
