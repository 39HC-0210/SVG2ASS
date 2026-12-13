"""Editable SVG subset. No fetching of files, fonts, images or remote resources."""

from __future__ import annotations

import html
import math
import re
import xml.etree.ElementTree as ET

from PySide6.QtGui import QColor

from .geometry import LIMIT, ODD, WIND, Matrix, P, Path, Rect, Shape, around, fresh, num, union_rects

NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?"
NUM = re.compile(NUMBER)
TOK = re.compile("[A-Za-z]|" + NUMBER)
NARGS = dict(M=2, L=2, H=1, V=1, S=4, Q=4, C=6, T=2, A=7)
MAX_TEXT = 48 * 1024 * 1024
MAX_ELEMENTS = 2_000_000


def finite(v, maxval=LIMIT):
    v = float(v)
    if not math.isfinite(v) or abs(v) > maxval:
        raise ValueError("数值超出范围")
    return v


def dimension(s, default=0.0):
    if not s or str(s).endswith("%"):
        return default
    match = NUM.match(str(s).strip())
    if not match:
        return default
    value = finite(match[0])
    suffix = str(s).strip()[len(match[0]) :].lower()
    return value * {"cm": 96 / 2.54, "mm": 96 / 25.4, "in": 96, "pt": 96 / 72, "pc": 16}.get(suffix, 1.0)


def relative_length(raw, key, viewport, default=0.0):
    if not raw or not raw.strip().endswith("%") or viewport is None:
        return dimension(raw, default)
    x, y = viewport
    span = (
        x
        if key in ("x", "cx", "x1", "x2", "width", "rx")
        else (y if key in ("y", "cy", "y1", "y2", "height", "ry") else math.hypot(x, y) / math.sqrt(2.0))
    )
    return finite(finite(raw.strip()[:-1]) * span / 100.0)


def viewbox_matrix(box, w, h, align):
    if len(box) != 4 or min(box[2:]) <= 0:
        return Matrix(), (w, h)
    sx, sy = w / box[2], h / box[3]
    ox = oy = 0.0
    if "none" not in align:
        sx = sy = (max if "slice" in align else min)(sx, sy)
        ox = (w - box[2] * sx) * (0 if "xMin" in align else 1 if "xMax" in align else 0.5)
        oy = (h - box[3] * sy) * (0 if "YMin" in align else 1 if "YMax" in align else 0.5)
    return Matrix().translate(ox, oy).scale(sx, sy).translate(-box[0], -box[1]), (w / sx, h / sy)


def arc(path, a, rx, ry, phi, large, sweep, b):
    """SVG endpoint arc to cubic Beziers, subdividing at 90 degrees."""
    rx, ry = abs(rx), abs(ry)
    if a == b:
        return
    if rx < 1e-8 or ry < 1e-8:
        path.lineTo(b)
        return
    c, s = math.cos(math.radians(phi)), math.sin(math.radians(phi))
    dx, dy = (a.x() - b.x()) / 2, (a.y() - b.y()) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    scale = max(1.0, math.hypot(x / rx, y / ry))
    rx, ry = rx * scale, ry * scale
    d = (x / rx) ** 2 + (y / ry) ** 2
    factor = (-1 if bool(large) == bool(sweep) else 1) * math.sqrt(max(0, 1 / max(1e-30, d) - 1))
    h, k = factor * rx * y / ry, -factor * ry * x / rx
    center = (a + b) / 2 + P(c * h - s * k, s * h + c * k)
    start = math.atan2((y - k) / ry, (x - h) / rx)
    end = math.atan2((-y - k) / ry, (-x - h) / rx)
    delta = (end - start) % (2 * math.pi)
    if not sweep:
        delta -= 2 * math.pi
    n = max(1, math.ceil(abs(delta) / (math.pi / 2)))
    dt = delta / n
    f = (4 / 3) * math.tan(dt / 4)
    u, v = P(c * rx, s * rx), P(-s * ry, c * ry)

    def pos(t):
        return center + u * math.cos(t) + v * math.sin(t)

    def tan(t):
        return v * math.cos(t) - u * math.sin(t)

    for i in range(n):
        t = start + i * dt
        path.cubicTo(pos(t) + tan(t) * f, pos(t + dt) - tan(t + dt) * f, b if i == n - 1 else pos(t + dt))


def parse_d(d: str, rule=WIND, trusted=False):
    if len(d) > MAX_TEXT:
        raise ValueError("路径数据过大")
    if not trusted and TOK.sub("", d).strip(" ,\n\r\t"):
        raise ValueError("路径中含有无效字符")
    tokens = TOK.findall(d)
    path = fresh(rule)
    last = command = ""
    cur = start = handle = P()
    i = 0
    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
        if not command:
            raise ValueError("缺少 SVG 路径指令")
        key = command.upper()
        rel = command.islower()
        if key == "Z":
            path.closeSubpath()
            cur = start
            command = ""
            last = key
            continue
        count = NARGS.get(key)
        if not count:
            raise ValueError(f"未知 SVG 指令 {key}")
        if key == "A":
            # Arc flags are single digits even when followed by another flag or X.
            for j in (i + 3, i + 4):
                if j >= len(tokens) or tokens[j][0] not in "01":
                    raise ValueError("圆弧标志应为 0 或 1")
                if len(tokens[j]) > 1:
                    tokens[j : j + 1] = [tokens[j][0], tokens[j][1:]]
        if i + count > len(tokens):
            raise ValueError(f"指令 {key} 坐标不完整")
        args = list(map(float if trusted else finite, tokens[i : i + count]))
        i += count
        ox, oy = (cur.x(), cur.y()) if rel else (0.0, 0.0)
        if key == "H":
            point = P(args[0] + ox, cur.y())
        elif key == "V":
            point = P(cur.x(), args[0] + oy)
        else:
            point = P(args[-2] + ox, args[-1] + oy)
        if key == "M":
            path.moveTo(point)
            start = point
            command = "l" if rel else "L"
        elif key in "LHV":
            path.lineTo(point)
        elif key in "CS":
            if key == "C":
                ctrl = P(args[0] + ox, args[1] + oy)
            else:
                ctrl = cur * 2 - handle if last in ("C", "S") else cur
            handle = P(args[-4] + ox, args[-3] + oy)
            # Straight cubic runs are common in traced artwork. Reduce only
            # identical collinear segments, never turn a loop into a line.
            if trusted and (
                (
                    ctrl.x() == handle.x() == cur.x() == point.x()
                    and min(cur.y(), point.y()) <= ctrl.y() <= max(cur.y(), point.y())
                    and min(cur.y(), point.y()) <= handle.y() <= max(cur.y(), point.y())
                )
                or (
                    ctrl.y() == handle.y() == cur.y() == point.y()
                    and min(cur.x(), point.x()) <= ctrl.x() <= max(cur.x(), point.x())
                    and min(cur.x(), point.x()) <= handle.x() <= max(cur.x(), point.x())
                )
            ):
                path.lineTo(point)
            else:
                path.cubicTo(ctrl, handle, point)
        elif key in "QT":
            if key == "Q":
                handle = P(args[0] + ox, args[1] + oy)
            else:
                handle = cur * 2 - handle if last in ("Q", "T") else cur
            path.quadTo(handle, point)
        elif key == "A":
            arc(path, cur, *args[:5], point)
        last, cur = key, point
    validate_path(path)
    return path


def validate_path(path):
    if path.elementCount() > MAX_ELEMENTS:
        raise ValueError("节点过多，请分区域导入")
    for n in path.controlPointRect().getCoords():
        finite(n)


def to_d(path: Path, precision=4):
    out = []
    i, n = 0, path.elementCount()

    def pair(e):
        return f"{num(e.x, precision)} {num(e.y, precision)}"

    start = None
    while i < n:
        e = path.elementAt(i)
        if e.isMoveTo():
            start = (e.x, e.y)
            out.append("M" + pair(e))
        else:
            curve = e.isCurveTo()
            if curve:
                b, c = path.elementAt(i + 1), path.elementAt(i + 2)
                out.append(f"C{pair(e)} {pair(b)} {pair(c)}")
                i += 2
                e = c
            closed = (i == n - 1 or path.elementAt(i + 1).isMoveTo()) and start == (e.x, e.y)
            if closed:
                out.append("Z")
            elif not curve:
                out.append("L" + pair(e))
        i += 1
    return "".join(out)


def transform(text=""):
    result = Matrix()
    for tag, raw in re.findall(r"([a-zA-Z]+)\s*\(([^)]*)\)", text):
        a = [finite(v) for v in NUM.findall(raw)]
        if tag == "matrix" and len(a) == 6:
            m = Matrix(*a)
        elif tag == "scale" and len(a) in (1, 2):
            m = Matrix.fromScale(a[0], a[-1])
        elif tag == "translate" and len(a) in (1, 2):
            m = Matrix.fromTranslate(a[0], a[1] if len(a) == 2 else 0)
        elif tag == "rotate" and len(a) in (1, 3):
            m = around(P(*a[1:]), rotation=a[0])
        elif tag in ("skewX", "skewY") and len(a) == 1:
            v = math.tan(math.radians(a[0]))
            m = Matrix().shear(v, 0) if tag == "skewX" else Matrix().shear(0, v)
        else:
            raise ValueError("不支持的 SVG 变换 " + tag)
        result = m * result
    return result


def css_color(text):
    text = text.strip().lower()
    if text in ("none", "transparent", ""):
        return None, 1.0
    if text.startswith("hsl"):
        values = re.findall(NUMBER + "(?:%|deg|grad|rad|turn)?", text)
        if len(values) not in (3, 4):
            raise ValueError("HSL 颜色无效")
        hue = NUM.match(values[0])[0]
        deg = finite(hue) * {"grad": 0.9, "turn": 360.0, "rad": 180.0 / math.pi}.get(values[0][len(hue) :], 1.0)
        color = QColor.fromHslF(deg % 360.0 / 360.0, fraction(values[1]), fraction(values[2]))
        return color.name(), fraction(values[3]) if len(values) == 4 else 1.0
    if text.startswith("rgb"):
        values = re.findall(NUMBER + "%?", text)
        if len(values) not in (3, 4):
            raise ValueError("RGB 颜色无效")
        rgb = [
            max(0, min(255, round(finite(x[:-1]) * 255 / 100 if x.endswith("%") else finite(x))))
            for x in values[:3]
        ]
        return QColor(*rgb).name(), fraction(values[3]) if len(values) == 4 else 1.0
    if text.startswith("#") and len(text) in (5, 9):
        if not re.fullmatch(r"#[a-f0-9]+", text):
            raise ValueError("十六进制颜色无效")
        val = "".join(v + v for v in text[1:]) if len(text) == 5 else text[1:]
        return QColor("#" + val[:6]).name(), int(val[6:], 16) / 255
    color = QColor(text)
    if not color.isValid():
        raise ValueError("无法识别颜色 " + text[:32])
    return color.name(), color.alphaF()


def fraction(s):
    return max(0.0, min(1.0, finite(s[:-1]) / 100.0 if s.endswith("%") else finite(s)))


def primitive(tag, a, trusted=False, viewport=None):
    def f(key):
        return relative_length(a.get(key), key, viewport)

    p = fresh()
    if tag == "path":
        return parse_d(a.get("d", ""), trusted=trusted)
    if tag == "rect":
        rect = Rect(f("x"), f("y"), f("width"), f("height"))
        if rect.isEmpty():
            return p
        rx, ry = max(0.0, f("rx")), max(0.0, f("ry"))
        if "rx" not in a:
            rx = ry
        if "ry" not in a:
            ry = rx
        if rx and ry:
            p.addRoundedRect(rect, min(rx, rect.width() / 2), min(ry, rect.height() / 2))
        else:
            p.addRect(rect)
    elif tag in ("ellipse", "circle"):
        rx, ry = (f("r"),) * 2 if tag == "circle" else (f("rx"), f("ry"))
        if min(rx, ry) > 0:
            p.addEllipse(P(f("cx"), f("cy")), rx, ry)
    elif tag == "line":
        p.moveTo(f("x1"), f("y1"))
        p.lineTo(f("x2"), f("y2"))
    elif tag in ("polygon", "polyline"):
        points = [finite(v) for v in NUM.findall(a.get("points", ""))]
        if len(points) % 2:
            raise ValueError("多边形缺少坐标")
        for i in range(0, len(points), 2):
            (p.lineTo if i else p.moveTo)(*points[i : i + 2])
        if tag == "polygon":
            p.closeSubpath()
    return p


def styles(raw):
    return {
        k.strip(): v.strip()
        for k, _, v in (s.partition(":") for s in raw.split(";"))
        if k.strip() and v.strip()
    }


def read_svg(text, trusted=False, gradient_steps=24):
    from .paint import clip_geometry, clip_layers, gradient_layers, local_ref, stroke_outline

    if len(text) > MAX_TEXT:
        raise ValueError("SVG 大于 48 MB，请先简化")
    if re.search(r"<!ENTITY", text, re.I):
        raise ValueError("不支持含外部实体的 SVG")
    root = ET.fromstring(text)
    if root.tag.split("}")[-1] != "svg":
        raise ValueError("未找到 SVG 根元素")
    a = root.attrib
    vb = [finite(z) for z in NUM.findall(a.get("viewBox", ""))]
    has_box = len(vb) == 4 and min(vb[2:]) > 0
    w = dimension(a.get("width"), vb[2] if has_box else 1024)
    h = dimension(a.get("height"), vb[3] if has_box else 768)
    if min(w, h) <= 0 or max(w, h) > 100000:
        raise ValueError("画板尺寸须在 0 到 100000 之间")
    base, outer = viewbox_matrix(vb, w, h, a.get("preserveAspectRatio", "xMidYMid meet"))
    items, warnings = [], set()
    ids = {}
    classes = {}
    for node in root.iter():
        if node.get("id"):
            ids[node.get("id")] = node
        if node.tag.split("}")[-1] == "style" and node.text:
            for key, css in re.findall(r"\.([\w-]+)\s*\{([^}]+)\}", node.text):
                classes[key] = styles(css)
    total = visits = 0

    def walk(node, m, parent, opacity, depth=0, uses=(), viewport=outer, ref_size=None):
        nonlocal total, visits
        visits += 1
        if depth > 64 or visits > 120000 or total > MAX_ELEMENTS or len(items) > 80000:
            raise ValueError("SVG 图形过多或嵌套过深")
        tag = node.tag.split("}")[-1]
        if tag in (
            "defs",
            "title",
            "desc",
            "metadata",
            "style",
            "script",
            "linearGradient",
            "radialGradient",
            "pattern",
            "clipPath",
            "mask",
            "filter",
        ):
            return
        attrs = node.attrib
        style = parent.copy()
        for k in (
            "fill",
            "fill-rule",
            "stroke",
            "stroke-width",
            "fill-opacity",
            "stroke-opacity",
            "color",
            "visibility",
            "paint-order",
            "stroke-dasharray",
            "stroke-dashoffset",
            "stroke-linecap",
            "stroke-linejoin",
            "stroke-miterlimit",
            "clip-path",
            "mask",
            "filter",
            "vector-effect",
        ):
            if k in attrs:
                style[k] = attrs[k]
        for key in attrs.get("class", "").split():
            style.update(classes.get(key, {}))
        style.update(styles(attrs.get("style", "")))
        opacity *= fraction(style.pop("opacity", attrs.get("opacity", "1")))
        keep_width = style.pop("vector-effect", "none") == "non-scaling-stroke"
        if (
            opacity == 0
            or style.get("display", attrs.get("display")) == "none"
            or style.get("visibility") in ("hidden", "collapse")
        ):
            return
        for key in ("mask", "filter"):
            if style.pop(key, "none") != "none":
                warnings.add("蒙版或滤镜已略过")
        clip_ref = style.pop("clip-path", "none")
        begin = len(items)
        if attrs.get("transform"):
            m = transform(attrs["transform"]) * m

        def apply_clip(local_bounds=None):
            nonlocal total
            if clip_ref == "none" or len(items) == begin:
                return
            ref = local_ref(clip_ref)
            if ref not in ids or ids[ref].tag.split("}")[-1] != "clipPath":
                warnings.add("无法解析的裁剪路径已略过")
                return
            if local_bounds is None:
                bounds = union_rects(item.bounds for item in items[begin:])
                local_bounds = m.inverted()[0].mapRect(bounds)
            mask = clip_geometry(ids[ref], ids, m, local_bounds, viewport=viewport)
            old = items[begin:]
            new = clip_layers(old, mask)
            total += sum(s.path.elementCount() for s in new) - sum(s.path.elementCount() for s in old)
            items[begin:] = new

        if tag in ("svg", "g", "a", "symbol", "switch"):
            if tag == "symbol" and not uses:
                return
            viewport_mask = None
            if tag in ("svg", "symbol") and node is not root:
                x = relative_length(attrs.get("x"), "x", viewport)
                y = relative_length(attrs.get("y"), "y", viewport)
                ax, ay = ref_size or (None, None)
                tw = relative_length(ax or attrs.get("width"), "width", viewport, viewport[0])
                th = relative_length(ay or attrs.get("height"), "height", viewport, viewport[1])
                if min(tw, th) <= 0:
                    return
                box = [finite(z) for z in NUM.findall(attrs.get("viewBox", ""))]
                fit, viewport = viewbox_matrix(box, tw, th, attrs.get("preserveAspectRatio", "xMidYMid meet"))
                if style.get("overflow", attrs.get("overflow", "hidden")) != "visible":
                    rect = fresh()
                    rect.addRect(Rect(x, y, tw, th))
                    viewport_mask = m.map(rect)
                m = fit * Matrix.fromTranslate(x, y) * m
            for child in node:
                walk(child, m, style, opacity, depth + 1, uses, viewport)
            if viewport_mask is not None and len(items) > begin:
                old = items[begin:]
                new = clip_layers(old, viewport_mask)
                total += sum(s.path.elementCount() for s in new) - sum(s.path.elementCount() for s in old)
                items[begin:] = new
            apply_clip()
            return
        if tag == "use":
            target = attrs.get("href", attrs.get("{http://www.w3.org/1999/xlink}href", ""))
            if target.startswith("#") and target[1:] in ids and target not in uses:
                m = (
                    Matrix.fromTranslate(
                        relative_length(attrs.get("x"), "x", viewport),
                        relative_length(attrs.get("y"), "y", viewport),
                    )
                    * m
                )
                walk(
                    ids[target[1:]],
                    m,
                    style,
                    opacity,
                    depth + 1,
                    uses + (target,),
                    viewport,
                    (attrs.get("width"), attrs.get("height")),
                )
                apply_clip()
            else:
                warnings.add("无法解析的引用已略过")
            return
        if tag not in ("path", "rect", "ellipse", "circle", "line", "polygon", "polyline"):
            if tag in ("text", "image", "foreignObject"):
                warnings.add("位图及未转曲的文字已略过")
            return
        local = primitive(tag, attrs, trusted, viewport)
        path = local if m.isIdentity() else m.map(local)
        if path.isEmpty():
            return
        path.setFillRule(ODD if style.get("fill-rule") == "evenodd" else WIND)
        validate_path(path)
        paint_nodes = {}

        def paint(key, default):
            val = style.get(key, default)
            if val.lower() == "currentcolor":
                val = style.get("color", "#000000")
            if val.startswith("url("):
                ref = local_ref(val)
                if ref in ids and ids[ref].tag.split("}")[-1] in ("linearGradient", "radialGradient"):
                    paint_nodes[key] = ids[ref]
                else:
                    warnings.add("无法解析的图案已替换为单色")
                val = "#808080"
            color, alpha = css_color(val)
            return color, alpha * fraction(style.get(key + "-opacity", "1")) * opacity

        f, fa = paint("fill", "#000000")
        s, sa = paint("stroke", "none")
        local_width = relative_length(style.get("stroke-width", "1"), "stroke-width", viewport)
        width = local_width * (1.0 if keep_width else math.sqrt(abs(m.determinant())))
        if fa == 0 or tag == "line":
            f = None
        if sa == 0 or width <= 0:
            s = None
        name = attrs.get("data-name") or attrs.get("id") or ("色块" if trusted else "路径")
        outside = bool(f and s and style.get("paint-order", "").startswith("stroke"))
        skewed = (
            abs(m.m11() ** 2 + m.m12() ** 2 - m.m21() ** 2 - m.m22() ** 2) > 1e-6
            or abs(m.m11() * m.m21() + m.m12() * m.m22()) > 1e-6
        )
        expand = s and (
            style.get("stroke-dasharray", "none") != "none"
            or (not keep_width and skewed)
            or style.get("stroke-linecap", "butt") != "round"
            or style.get("stroke-linejoin", "miter") != "round"
            or "stroke" in paint_nodes
        )
        if f or s:
            if not expand and not paint_nodes and (not (f and s) or abs(fa - sa) <= 0.001):
                items.append(
                    Shape(
                        path,
                        f,
                        s,
                        max(0.01, min(100000.0, width / (2 if outside else 1))),
                        fa if f else sa,
                        name[:120],
                        outside=outside,
                    )
                )
            else:

                def layers(key, color, alpha):
                    if not color:
                        return []
                    fill_path = path
                    if key == "stroke":
                        if not expand:
                            return [Shape(path, None, color, width, alpha, name=name[:100] + " 描边")]
                        raw = stroke_outline(path if keep_width else local, local_width, style)
                        fill_path = raw if keep_width else m.map(raw)
                        validate_path(fill_path)
                        warnings.add("特殊描边已展开为轮廓")
                    if key in paint_nodes:
                        return gradient_layers(
                            paint_nodes[key],
                            ids,
                            classes,
                            local,
                            fill_path,
                            m,
                            viewport,
                            alpha,
                            gradient_steps,
                            name[:100],
                            warnings,
                        )
                    return [Shape(fill_path, color, opacity=alpha, name=name[:120])]

                fills = layers("fill", f, fa)
                strokes = layers("stroke", s, sa)
                items.extend(strokes + fills if outside else fills + strokes)
        total += sum(s.path.elementCount() for s in items[begin:])
        apply_clip(local.boundingRect())

    walk(root, base, {}, 1.0)
    if total > MAX_ELEMENTS or len(items) > 80000:
        raise ValueError("SVG 生成的图形过多，请分区域导入")
    if not items and not trusted:
        raise ValueError("没有可编辑的路径。请先将文字转曲或导入位图。")
    return max(1, round(w)), max(1, round(h)), items, sorted(warnings)


def write_svg(shapes, w, h, origin=P()):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{num(w)}" height="{num(h)}" viewBox="0 0 {num(w)} {num(h)}">',
    ]
    for s in shapes:
        if not s.visible or s.opacity <= 0:
            continue
        attrs = [f'data-name="{html.escape(s.name, quote=True)}"', f'fill="{s.fill or "none"}"']
        if s.stroke:
            if s.outside and s.fill:
                attrs.append('paint-order="stroke fill"')
            attrs.extend(
                [
                    f'stroke="{s.stroke}"',
                    f'stroke-width="{num(s.width * (2 if s.outside and s.fill else 1))}"',
                    'stroke-linejoin="round" stroke-linecap="round"',
                ]
            )
        if s.opacity != 1.0:
            attrs.append(f'opacity="{num(s.opacity, 5)}"')
        if s.path.fillRule() == ODD:
            attrs.append('fill-rule="evenodd"')
        d = to_d(s.path.translated(-origin))
        lines.append("  <path " + " ".join(attrs) + f' d="{d}"/>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"
