"""Expand SVG paint servers into editable solid vector layers for ASS."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainterPathStroker

from .geometry import Matrix, P, Rect, Shape, fresh, norm, outline
from .path_math import combine

_REF = re.compile(r"""url\(\s*["']?#([^"'\s)]+)["']?\s*\)""")


def local_ref(value):
    match = _REF.match(value.strip()) if value else None
    return match[1] if match else None


def cropped(path, clip):
    """Boolean clipping at enlarged scale preserves subpixel boundary accuracy."""
    if path.isEmpty() or clip.isEmpty() or not path.boundingRect().intersects(clip.boundingRect()):
        return fresh()
    if clip.contains(path.boundingRect()) or clip.contains(path):
        return path
    if path.contains(clip):
        return clip
    return combine(path, clip, "intersect")


def clip_layers(layers, clip):
    output = []
    for item in layers:
        if clip.contains(item.extents()):
            output.append(item)
            continue
        if not item.extents().intersects(clip.boundingRect()):
            continue
        paints = [(item.path, item.fill)] if item.fill else []
        if item.stroke:
            behind = item.fill and item.outside
            stroke = outline(item.path, item.width * (2 if behind else 1))
            paints.insert(0 if behind else len(paints), (stroke, item.stroke))
        for path, color in paints:
            remainder = cropped(path, clip)
            if not remainder.isEmpty():
                output.append(replace(item, path=remainder, fill=color, stroke=None, outside=False))
    return output


def stroke_outline(path, width, style):
    from .svg import NUMBER, dimension, finite

    if width <= 0:
        return fresh()
    stroke = QPainterPathStroker()
    stroke.setWidth(width)
    stroke.setCapStyle(
        {"square": Qt.PenCapStyle.SquareCap, "round": Qt.PenCapStyle.RoundCap}.get(
            style.get("stroke-linecap"), Qt.PenCapStyle.FlatCap
        )
    )
    stroke.setJoinStyle(
        {"round": Qt.PenJoinStyle.RoundJoin, "bevel": Qt.PenJoinStyle.BevelJoin}.get(
            style.get("stroke-linejoin"), Qt.PenJoinStyle.SvgMiterJoin
        )
    )
    stroke.setMiterLimit(min(100.0, max(1.0, finite(style.get("stroke-miterlimit", "4")))))
    pattern = style.get("stroke-dasharray", "none")
    if pattern != "none":
        sizes = [max(0.0, finite(v)) for v in re.findall(NUMBER, pattern)]
        if len(sizes) % 2:
            sizes *= 2
        if len(sizes) > 128:
            raise ValueError("虚线间隔数量过多")
        if sum(sizes) > 0:
            if path.length() * len(sizes) / sum(sizes) > 60000:
                raise ValueError("虚线过密，请增加虚线间隔")
            stroke.setDashPattern([max(0.0001, k / width) for k in sizes])
            stroke.setDashOffset(dimension(style.get("stroke-dashoffset", "0")) / width)
    return stroke.createStroke(path)


def clip_geometry(node, ids, base, box, depth=0, seen=(), allow=0, viewport=None):
    from .geometry import ODD
    from .svg import dimension, primitive, styles, transform, validate_path

    if depth > 18:
        raise ValueError("裁剪路径嵌套过深")
    out = fresh()
    attrs = node.attrib
    tag = node.tag.split("}")[-1]
    if tag == "clipPath" and attrs.get("clipPathUnits") == "objectBoundingBox":
        base = Matrix().translate(box.x(), box.y()).scale(box.width(), box.height()) * base
        viewport = (1.0, 1.0)
    if attrs.get("transform"):
        base = transform(attrs["transform"]) * base
    if tag == "use":
        ref = attrs.get("href", attrs.get("{http://www.w3.org/1999/xlink}href", "")).lstrip("#")
        if ref in ids and ref not in seen:
            tr = Matrix.fromTranslate(dimension(attrs.get("x")), dimension(attrs.get("y")))
            return clip_geometry(ids[ref], ids, tr * base, box, depth + 1, seen + (ref,), allow, viewport)
        return out
    if tag in ("g", "clipPath", "symbol"):
        for child in node:
            part = clip_geometry(child, ids, base, box, depth + 1, seen, allow + out.elementCount(), viewport)
            if not part.isEmpty():
                if out.isEmpty():
                    out = part
                elif out.boundingRect().intersects(part.boundingRect()):
                    out = combine(out, part, "unite")
                else:
                    out.addPath(part)
            if allow + out.elementCount() > 60000:
                raise ValueError("裁剪路径过于复杂")
    elif tag in ("path", "rect", "polygon", "circle", "ellipse", "polyline"):
        out = base.map(primitive(tag, attrs, viewport=viewport))
        if styles(attrs.get("style", "")).get("clip-rule", attrs.get("clip-rule")) == "evenodd":
            out.setFillRule(ODD)
    validate_path(out)
    return out


def gradient_data(node, ids, classes, seen=()):
    from .svg import css_color, fraction, styles

    attrs = {}
    stops = []
    ref = node.get("href", node.get("{http://www.w3.org/1999/xlink}href", "")).lstrip("#")
    if ref in ids and ref not in seen and len(seen) < 16:
        attrs, stops = gradient_data(ids[ref], ids, classes, seen + (ref,))
    attrs.update(node.attrib)
    local = []
    for child in node:
        if child.tag.split("}")[-1] != "stop":
            continue
        tags = dict(child.attrib)
        for k in child.get("class", "").split():
            tags.update(classes.get(k, {}))
        tags.update(styles(tags.get("style", "")))
        col, alpha = css_color(tags.get("stop-color", "#000000"))
        if not col:
            col, alpha = "#000000", 0.0
        value = max(local[-1][0] if local else 0.0, fraction(tags.get("offset", "0")))
        local.append((value, QColor(col).getRgb()[:3], alpha * fraction(tags.get("stop-opacity", "1"))))
        if len(local) > 1024:
            raise ValueError("渐变色标过多")
    return attrs, local or stops


def sample(stops, t):
    index = bisect_right([q[0] for q in stops], t)
    left = stops[max(0, index - 1)]
    right = stops[min(len(stops) - 1, index)]
    d = right[0] - left[0]
    u = min(1.0, max(0.0, (t - left[0]) / d)) if d else 0.0
    color = QColor(*(round(a + (b - a) * u) for a, b in zip(left[1], right[1]))).name()
    return color, left[2] + (right[2] - left[2]) * u


def bands(path, stops, gradient_to_scene, radial=False, focus=P(), count=24, opacity=1.0, name="渐变"):
    """A unit x-axis or unit circle in gradient space maps into scene space."""
    from .svg import validate_path

    if not stops or not opacity or path.isEmpty():
        return []
    count = max(2, min(96, int(count)))
    if path.elementCount() * count > 1_200_000:
        raise ValueError("渐变的路径过于复杂，请减少色阶或先简化")
    if len(stops) == 1 or not gradient_to_scene.isInvertible():
        color, alpha = sample(stops, 1.0)
        return [Shape(path, color, opacity=opacity * alpha, name=name)] if alpha > 0 else []
    inv = gradient_to_scene.inverted()[0]
    bounds = inv.mapRect(path.boundingRect()).adjusted(-1.0, -1.0, 1.0, 1.0)
    solid = opacity == 1 and all(c[2] == 1 for c in stops)
    # Preserve hard transitions between adjacent stops with the same offset.
    edges = sorted({i / count for i in range(count + 1)} | {x[0] for x in stops if 0.0 < x[0] < 1.0})
    if len(edges) > 145:
        raise ValueError("渐变的色标过于密集，请先精简")
    zones = list(zip(edges, edges[1:]))
    if radial:
        zones.reverse()
    output = []
    for order, (lo, hi) in enumerate(zones):
        color, alpha = sample(stops, 0.0 if lo == 0 else 1.0 if hi == 1 else (lo + hi) * 0.5)
        if alpha * opacity < 0.0001:
            continue
        if order == 0 and solid:
            shape = path
        else:
            clip = fresh()
            if radial:
                if hi == 1:
                    clip.addRect(bounds)
                else:
                    clip.addEllipse(focus * (1.0 - hi), hi, hi)
                if lo > 0 and not solid:
                    inside = fresh()
                    inside.addEllipse(focus * (1.0 - lo), lo, lo)
                    clip.addPath(inside.toReversed())
            else:
                left = bounds.left() if lo == 0 else max(lo, bounds.left())
                right = bounds.right() if solid or hi == 1 else min(hi, bounds.right())
                if right <= left:
                    continue
                clip.addRect(Rect(left, bounds.top(), right - left, bounds.height()))
            clip = gradient_to_scene.map(clip)
            shape = cropped(path, clip)
        if not shape.isEmpty():
            validate_path(shape)
            if output and output[-1].path == shape:
                output.pop()
            output.append(Shape(shape, color, opacity=opacity * alpha, name=f"{name} {order + 1:02d}"))
    return output


def gradient_layers(node, ids, classes, local, path, matrix, viewport, opacity, count, name, warnings):
    from .svg import dimension, finite, transform

    attrs, stops = gradient_data(node, ids, classes)
    if not stops:
        warnings.add("渐变缺少可用色标")
        return []
    if attrs.get("spreadMethod", "pad") != "pad":
        warnings.add("重复渐变已按两端延伸近似")
    if attrs.get("gradientUnits", "objectBoundingBox") == "userSpaceOnUse":
        gradient = matrix
        basis = viewport
    else:
        box = local.boundingRect()
        if box.width() <= 0 or box.height() <= 0:
            return []
        gradient = Matrix().translate(box.x(), box.y()).scale(box.width(), box.height()) * matrix
        basis = (1.0, 1.0)
    if attrs.get("gradientTransform"):
        gradient = transform(attrs["gradientTransform"]) * gradient

    def coord(k, default):
        data = attrs.get(k, default).strip()
        if data.endswith("%"):
            value = finite(data[:-1]) / 100
            return value * (
                math.hypot(*basis) / math.sqrt(2.0) if k == "r" else basis[int(k[-1] == "y" or k[0] == "y")]
            )
        return dimension(data)

    radial = node.tag.split("}")[-1] == "radialGradient"
    focus = P()
    if radial:
        cx, cy, r = coord("cx", "50%"), coord("cy", "50%"), max(0.0, coord("r", "50%"))
        fx, fy = coord("fx", str(cx)), coord("fy", str(cy))
        if r:
            focus = P(fx - cx, fy - cy) / r
            if norm(focus) > 0.999:
                focus = focus * (0.999 / norm(focus))
        tr = Matrix().translate(cx, cy).scale(r, r)
        if attrs.get("fr", "0") != "0":
            warnings.add("径向渐变的焦点半径已忽略")
    else:
        a = P(coord("x1", "0%"), coord("y1", "0%"))
        b = P(coord("x2", "100%"), coord("y2", "0%"))
        d = b - a
        tr = Matrix(d.x(), d.y(), -d.y(), d.x(), a.x(), a.y())
    warnings.add(f"渐变已转换为可编辑的 {count} 级近似色带")
    return bands(path, stops, tr * gradient, radial, focus, count, opacity, name)
