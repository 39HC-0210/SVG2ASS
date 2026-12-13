"""Geometry shared by the canvas, converters and trace engine.

The editing model holds absolute cubic handles. The document holds implicitly
shared QPainterPaths, so undo of a single edit never clones the entire drawing.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QPointF as P
from PySide6.QtCore import QRectF as Rect
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainterPath as Path
from PySide6.QtGui import QPainterPathStroker
from PySide6.QtGui import QTransform as Matrix

WIND = Qt.FillRule.WindingFill
ODD = Qt.FillRule.OddEvenFill
EPS = 1e-6
LIMIT = 10_000_000


def fresh(rule=WIND):
    path = Path()
    path.setFillRule(rule)
    return path


def norm(p: P) -> float:
    return math.hypot(p.x(), p.y())


def unit(p: P) -> P:
    return p / max(EPS, norm(p))


def mix(a: P, b: P, t: float) -> P:
    return a + (b - a) * t


def dot(a: P, b: P):
    return a.x() * b.x() + a.y() * b.y()


def cross(a: P, b: P):
    return a.x() * b.y() - a.y() * b.x()


def num(x: float, digits=3):
    if not math.isfinite(x) or abs(x) > LIMIT:
        raise ValueError("坐标超出可用范围")
    val = round(x, digits)
    return str(int(val)) if val == int(val) else str(val)


def around(center: P, sx=1.0, sy=1.0, rotation=0.0):
    return (
        Matrix()
        .translate(center.x(), center.y())
        .rotate(rotation)
        .scale(sx, sy)
        .translate(-center.x(), -center.y())
    )


def offset(p: P):
    return Matrix.fromTranslate(p.x(), p.y())


def styled_stroke(width, rounded=True):
    s = QPainterPathStroker()
    s.setWidth(max(0.001, width))
    s.setJoinStyle(Qt.PenJoinStyle.RoundJoin if rounded else Qt.PenJoinStyle.MiterJoin)
    s.setCapStyle(Qt.PenCapStyle.RoundCap if rounded else Qt.PenCapStyle.FlatCap)
    return s


def outline(path: Path, width: float):
    return styled_stroke(width).createStroke(path)


def union_rects(rects: Iterable[Rect]) -> Rect:
    # QRectF.united drops null rectangles and can lose vertical lines.
    it = iter(rects)
    first = next(it, None)
    if first is None:
        return Rect()
    left, top, right, bottom = first.getCoords()
    for box in it:
        left = min(left, box.left())
        top = min(top, box.top())
        right = max(right, box.right())
        bottom = max(bottom, box.bottom())
    return Rect(left, top, right - left, bottom - top)


@dataclass(frozen=True, slots=True, eq=False)
class Shape:
    path: Path
    fill: str | None = "#147d77"
    stroke: str | None = None
    width: float = 2.0
    opacity: float = 1.0
    name: str = "路径"
    visible: bool = True
    locked: bool = False
    group: str = ""
    outside: bool = False
    # Only set while isolation overrides this object's previous visibility.
    before_solo: bool | None = None
    # Pre-computing the bounding box speeds up hit testing of dense traces.
    bounds: Rect = field(init=False, repr=False)
    # Shape snapshots are immutable. replace() resets this derived value.
    _anchors: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "bounds", self.path.boundingRect())

    def transform(self, m: Matrix):
        return replace(self, path=m.map(self.path))

    def moved(self, d: P):
        return replace(self, path=self.path.translated(d))

    def extents(self):
        w = self.width / (1 if self.outside and self.fill else 2) if self.stroke else 0.0
        return self.bounds.adjusted(-w, -w, w, w)

    def hit(self, p, tol=0.0):
        box = self.extents().adjusted(-tol, -tol, tol, tol)
        if not box.contains(p):
            return False
        if self.fill and self.path.contains(p):
            return True
        w = (self.width * (2 if self.outside and self.fill else 1) if self.stroke else 0.0) + 2 * tol
        return w > 0 and outline(self.path, w).contains(p)

    def painted(self):
        """Expand a centerline when a solid shape is required."""
        if self.stroke and self.width > 0:
            stroke = outline(self.path, self.width * (2 if self.outside and self.fill else 1))
            from .path_math import combine

            return combine(self.path, stroke, "unite") if self.fill else stroke
        return self.path


@dataclass(slots=True)
class Node:
    p: P
    incoming: P | None = None
    outgoing: P | None = None

    def move(self, delta):
        self.p = self.p + delta
        if self.incoming is not None:
            self.incoming = self.incoming + delta
        if self.outgoing is not None:
            self.outgoing = self.outgoing + delta

    def set_handle(self, which, target, linked=False, mirror=False):
        other = "outgoing" if which == "incoming" else "incoming"
        old = getattr(self, other)
        before = getattr(self, which)
        smooth = False
        if before is not None and old is not None:
            smooth = dot(unit(old - self.p), unit(before - self.p)) < -0.999
        setattr(self, which, target)
        if mirror:
            setattr(self, other, self.p * 2 - target)
        elif linked and smooth and old is not None:
            setattr(self, other, self.p - unit(target - self.p) * norm(old - self.p))


@dataclass(slots=True)
class Contour:
    nodes: list[Node]
    closed: bool = True

    def edges(self):
        n = len(self.nodes)
        for i in range(n if self.closed else n - 1):
            yield i, self.nodes[i], self.nodes[(i + 1) % n]

    def add_to(self, path: Path):
        if not self.nodes:
            return
        path.moveTo(self.nodes[0].p)
        for _, a, b in self.edges():
            if a.outgoing is None and b.incoming is None:
                path.lineTo(b.p)
            else:
                path.cubicTo(
                    a.p if a.outgoing is None else a.outgoing, b.p if b.incoming is None else b.incoming, b.p
                )
        if self.closed:
            path.closeSubpath()

    def as_path(self):
        path = fresh()
        self.add_to(path)
        return path

    def reverse(self):
        self.nodes.reverse()
        for a in self.nodes:
            a.incoming, a.outgoing = a.outgoing, a.incoming

    def smooth(self, i):
        n = len(self.nodes)
        if n < 2:
            return
        a = self.nodes[i]
        prev = self.nodes[i - 1].p if self.closed or i else a.p
        nxt = self.nodes[(i + 1) % n].p if self.closed or i < n - 1 else a.p
        u = unit(unit(a.p - prev) + unit(nxt - a.p))
        if norm(u) < EPS:
            u = unit(nxt - a.p)
            u = P(-u.y(), u.x())
        a.incoming = a.p - u * norm(a.p - prev) / 3 if prev != a.p else None
        a.outgoing = a.p + u * norm(nxt - a.p) / 3 if nxt != a.p else None

    def curve(self, i, enabled=True):
        a, b = self.nodes[i], self.nodes[(i + 1) % len(self.nodes)]
        a.outgoing = mix(a.p, b.p, 1 / 3) if enabled else None
        b.incoming = mix(a.p, b.p, 2 / 3) if enabled else None

    def split(self, i, t):
        """Exact subdivision, including the closing edge of a cubic."""
        a, b = self.nodes[i], self.nodes[(i + 1) % len(self.nodes)]
        if a.outgoing is None and b.incoming is None:
            node = Node(mix(a.p, b.p, t))
        else:
            c = a.outgoing if a.outgoing is not None else a.p
            d = b.incoming if b.incoming is not None else b.p
            e, f, g = mix(a.p, c, t), mix(c, d, t), mix(d, b.p, t)
            h, j = mix(e, f, t), mix(f, g, t)
            a.outgoing, b.incoming = e, g
            node = Node(mix(h, j, t), h, j)
        self.nodes.insert(i + 1, node)
        return i + 1


def contours(path: Path):
    """Decompose a Qt path. A closed contour stores its first node once."""
    out = []
    nodes = []

    def done():
        closed = len(nodes) >= 2 and norm(nodes[0].p - nodes[-1].p) < EPS
        if closed:
            nodes[0].incoming = nodes.pop().incoming
        if nodes:
            out.append(Contour(nodes, closed))

    i = 0
    while i < path.elementCount():
        elem = path.elementAt(i)
        p = P(elem.x, elem.y)
        if elem.isMoveTo():
            done()
            nodes = [Node(p)]
        elif elem.isCurveTo():
            d, e = path.elementAt(i + 1), path.elementAt(i + 2)
            nodes[-1].outgoing = p
            nodes.append(Node(P(e.x, e.y), incoming=P(d.x, d.y)))
            i += 2
        else:
            nodes.append(Node(p))
        i += 1
    done()
    return out


def assembled(parts, rule=WIND):
    path = fresh(rule)
    for sub in parts:
        sub.add_to(path)
    return path


def cubic(a, b, c, d, t):
    s = 1.0 - t
    return a * (s * s * s) + b * (3 * s * s * t) + c * (3 * s * t * t) + d * (t * t * t)


def closest_point(a: Node, b: Node, p: P):
    if a.outgoing is None and b.incoming is None:
        ab = b.p - a.p
        t = max(0.0, min(1.0, dot(p - a.p, ab) / max(EPS, dot(ab, ab))))
        q = mix(a.p, b.p, t)
    else:
        args = (
            a.p,
            a.outgoing if a.outgoing is not None else a.p,
            b.incoming if b.incoming is not None else b.p,
            b.p,
        )

        def f(t):
            v = cubic(*args, t) - p
            return dot(v, v)

        best = min(range(21), key=lambda k: f(k / 20)) / 20
        lo, hi = max(0, best - 0.05), min(1, best + 0.05)
        for _ in range(18):
            t1, t2 = (lo * 2 + hi) / 3, (lo + hi * 2) / 3
            if f(t1) > f(t2):
                lo = t1
            else:
                hi = t2
        t = (lo + hi) / 2
        q = cubic(*args, t)
    return norm(q - p), t, q


def nearest(parts, p, tol, edges=None):
    found = None
    if edges is None:
        edges = ((k, i, a, b) for k, part in enumerate(parts) for i, a, b in part.edges())
    for k, i, a, b in edges:
        pts = [a.p, b.p]
        if a.outgoing is not None:
            pts.append(a.outgoing)
        if b.incoming is not None:
            pts.append(b.incoming)
        if (
            max(v.x() for v in pts) < p.x() - tol
            or min(v.x() for v in pts) > p.x() + tol
            or max(v.y() for v in pts) < p.y() - tol
            or min(v.y() for v in pts) > p.y() + tol
        ):
            continue
        dist, t, q = closest_point(a, b, p)
        if dist <= tol:
            tol, found = dist, (k, i, t, q)
    return found


def regular(center: P, tip: P, n=5, star=False):
    path = fresh()
    theta = math.atan2(tip.y() - center.y(), tip.x() - center.x())
    rad = norm(tip - center)
    count = 2 * n if star else n
    for i in range(count):
        phi = theta + 2 * math.pi * i / count
        pt = center + P(math.cos(phi), math.sin(phi)) * rad * (0.45 if star and i % 2 else 1.0)
        (path.lineTo if i else path.moveTo)(pt)
    path.closeSubpath()
    return path


def rdp(pts, eps):
    """Iterative Ramer-Douglas-Peucker polyline simplification."""
    if len(pts) <= 2:
        return pts
    keep = {0, len(pts) - 1}
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = pts[i], pts[j]
        d = b - a
        ll = dot(d, d)
        best, k = eps, None
        for t in range(i + 1, j):
            v = pts[t] - a
            h = norm(v - d * max(0.0, min(1.0, dot(v, d) / ll))) if ll else norm(v)
            if h > best:
                best, k = h, t
        if k is not None:
            keep.add(k)
            stack.extend(((i, k), (k, j)))
    return [pts[i] for i in sorted(keep)]


def from_polyline(pts, eps=1.0, smooth=0.8, closed=False, corner=58.0):
    if not pts:
        return fresh()
    if closed and pts[-1] != pts[0]:
        pts = pts + [pts[0]]
    pts = rdp(pts, eps) if eps > 0 else pts
    if len(pts) < 2:
        return fresh()
    if closed and pts[-1] == pts[0]:
        pts = pts[:-1]
    part = Contour([Node(p) for p in pts], closed)
    n = len(pts)
    if smooth > 0 and n >= 3:
        for i, p in enumerate(pts):
            if not closed and i in (0, n - 1):
                continue
            a, b = p - pts[i - 1], pts[(i + 1) % n] - p
            if dot(unit(a), unit(b)) < math.cos(math.radians(corner)):
                continue
            v = unit(unit(a) + unit(b)) * min(norm(a), norm(b)) * smooth / 3
            part.nodes[i].incoming = p - v
            part.nodes[i].outgoing = p + v
    return part.as_path()


def simplify(path, tolerance, smooth=0.85):
    out = fresh(path.fillRule())
    for sub in contours(path):
        poly = sub.as_path().toSubpathPolygons()
        if not poly:
            continue
        candidate = from_polyline(list(poly[0]), tolerance, smooth, sub.closed)
        if candidate.elementCount() < (4 if sub.closed else 2):
            sub.add_to(out)
        else:
            out.addPath(candidate)
    return out


def nonzero(path):
    """Convert non-intersecting odd-even rings to ASS winding order.

    Keep original Beziers whenever possible. Intersecting rings and very
    complex boolean outputs are resolved through Qt's polygon clipper.
    """
    if path.fillRule() != ODD:
        return path
    from .path_math import winding

    normalized = winding(path)
    if normalized is not None:
        return normalized
    parts = contours(path)
    if not parts:
        return fresh()
    polys = [s.as_path() for s in parts]
    boxes = [s.boundingRect() for s in polys]
    # A nesting depth is meaningful only for disjoint or nested boundaries.
    # Resolve crossings in even-odd space before choosing ASS ring windings.
    enlarge = Matrix.fromScale(6.0, 6.0)
    reduce = Matrix.fromScale(1 / 6, 1 / 6)
    needs_split = len(parts) > 400
    if not needs_split:
        for i, poly in enumerate(polys):
            if len(parts[i].nodes) >= 4:
                projected = enlarge.map(poly)
                projected.setFillRule(ODD)
                flat = projected.simplified()
                if flat.isEmpty() or any(flat.elementAt(j).isMoveTo() for j in range(1, flat.elementCount())):
                    needs_split = True
                    break
            if any(
                boxes[i].intersects(boxes[j])
                and poly.intersects(polys[j])
                and not (poly.contains(polys[j]) or polys[j].contains(poly))
                for j in range(i)
            ):
                needs_split = True
                break
    if needs_split:
        parts = contours(reduce.map(enlarge.map(path).simplified()))
        polys = [s.as_path() for s in parts]
        boxes = [s.boundingRect() for s in polys]
    if len(parts) <= 1:
        return assembled(parts)
    # Index the bounding boxes of large sheets of disconnected shapes.
    buckets = None
    if len(parts) > 128:
        bounds = path.boundingRect()
        step = max(1.0, max(bounds.width(), bounds.height()) / math.sqrt(len(parts)))
        buckets, wide = {}, []
        for i, box in enumerate(boxes):
            left, top, right, bottom = (math.floor(x / step) for x in box.getCoords())
            if (right - left + 1) * (bottom - top + 1) > 128:
                wide.append(i)
                continue
            for x in range(left, right + 1):
                for y in range(top, bottom + 1):
                    buckets.setdefault((x, y), []).append(i)
    for i, part in enumerate(parts):
        if not part.nodes:
            continue
        poly = polys[i].toFillPolygon()
        signed = sum(cross(poly[k - 1], p) for k, p in enumerate(poly))
        if buckets is not None:
            pt = part.nodes[0].p
            candidates = wide + buckets.get((math.floor(pt.x() / step), math.floor(pt.y() / step)), [])
        else:
            candidates = range(len(parts))
        depth = sum(
            1
            for j in candidates
            if j != i and boxes[j].contains(boxes[i]) and polys[j].contains(part.nodes[0].p)
        )
        if (signed < 0) != bool(depth % 2):
            part.reverse()
    return assembled(parts)
