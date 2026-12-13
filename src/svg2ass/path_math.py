"""Curve-preserving vector booleans backed by the Skia PathOps library."""

from __future__ import annotations

from .geometry import ODD, Matrix, fresh

try:
    import pathops as sk
except (ImportError, OSError):
    sk = None


def _read(path):
    result = sk.Path()
    result.fillType = sk.FillType.EVEN_ODD if path.fillRule() == ODD else sk.FillType.WINDING
    i = 0
    while i < path.elementCount():
        e = path.elementAt(i)
        if e.isMoveTo():
            if i:
                result.close()
            result.moveTo(e.x, e.y)
        elif e.isLineTo():
            result.lineTo(e.x, e.y)
        elif e.isCurveTo():
            h, p = path.elementAt(i + 1), path.elementAt(i + 2)
            result.cubicTo(e.x, e.y, h.x, h.y, p.x, p.y)
            i += 2
        i += 1
    if i:
        result.close()
    return result


def _write(path):
    result = fresh()
    V = sk.PathVerb
    for kind, pts in path:
        if kind == V.MOVE:
            result.moveTo(*pts[0])
        elif kind == V.LINE:
            result.lineTo(*pts[0])
        elif kind == V.QUAD:
            result.quadTo(*pts[0], *pts[1])
        elif kind == V.CUBIC:
            result.cubicTo(*pts[0], *pts[1], *pts[2])
        elif kind == V.CLOSE:
            result.closeSubpath()
        else:
            raise ValueError("该曲线类型暂时需要多边形近似")
    if path.fillType == sk.FillType.EVEN_ODD:
        result.setFillRule(ODD)
    return result


def winding(path):
    if sk is None or path.elementCount() > 40000:
        return None
    try:
        result = _write(sk.simplify(_read(path), fix_winding=True))
        if result.fillRule() != ODD:
            return result
    except (sk.PathOpsError, ValueError, RuntimeError, OverflowError):
        pass
    return None


def combine(one, two, operation):
    if sk is not None and one.elementCount() + two.elementCount() < 40000:
        op = {
            "minus": sk.PathOp.DIFFERENCE,
            "unite": sk.PathOp.UNION,
            "intersect": sk.PathOp.INTERSECTION,
            "xor": sk.PathOp.XOR,
        }[operation]
        try:
            return _write(sk.op(_read(one), _read(two), op, fix_winding=True))
        except (sk.PathOpsError, ValueError, RuntimeError, OverflowError):
            pass
    # Handle unusually dense, degenerate or unsupported curves with Qt.
    large = Matrix.fromScale(6.0, 6.0)
    small = Matrix.fromScale(1 / 6, 1 / 6)
    a, b = large.map(one), large.map(two)
    if operation == "minus":
        result = a.subtracted(b)
    elif operation == "unite":
        result = a.united(b)
    elif operation == "intersect":
        result = a.intersected(b)
    elif operation == "xor":
        result = a.subtracted(b).united(b.subtracted(a))
    else:
        raise ValueError("未知布尔运算")
    return small.map(result)
