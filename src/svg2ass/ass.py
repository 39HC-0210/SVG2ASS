"""ASSDraw-style path editing plus Aegisub clipboard/file interop."""

from __future__ import annotations

import re

from .geometry import Matrix, P, Shape, fresh, nonzero, num, outline
from .svg import finite, validate_path

PAIR = r"[-+]?(?:\d+\.?\d*|\.\d+)"
TOK = re.compile("[mnlbspc]|" + PAIR, re.I)
TIME = re.compile(r"^(\d{1,2}):([0-5]\d):([0-5]\d)[.](\d\d)$")
MAX_INPUT = 20_000_000


def scale(p):
    if int(p) not in range(1, 9):
        raise ValueError("绘图精度须在 1 到 8 之间")
    return 1 << (int(p) - 1)


def spline(path, points, closed):
    # Uniform cubic B-spline basis converted to Bezier spans.
    if len(points) < 4:
        raise ValueError("s 指令至少需要三组控制点")
    if closed:
        points += points[:3]
    for i in range(len(points) - 3):
        a, b, c, d = points[i : i + 4]
        start = (a + 4 * b + c) / 6
        if i == 0:
            if path.elementCount() and path.elementAt(path.elementCount() - 1).isMoveTo():
                path.moveTo(start)
            elif path.currentPosition() != start:
                path.lineTo(start)
        path.cubicTo((2 * b + c) / 3, (b + 2 * c) / 3, (b + 4 * c + d) / 6)
    if closed:
        path.closeSubpath()


def parse_path(text, p=1):
    if len(text) > MAX_INPUT:
        raise ValueError("绘图指令过长")
    m = scale(p)
    text = text.lower().strip()
    bad = TOK.sub("", text).strip(" ,\n\r\t")
    if bad:
        raise ValueError(f"含无法识别的指令或字符「{bad[:12]}」")
    tokens = TOK.findall(text)
    if not tokens or tokens[0] not in ("m", "n"):
        raise ValueError("绘图须以 m 和起点坐标开头")
    result = fresh()
    i = 0
    while i < len(tokens):
        cmd = tokens[i]
        if cmd not in ("m", "n", "l", "b", "s"):
            raise ValueError("指令顺序有误，p 和 c 只能跟在 s 后")
        i += 1
        values = []
        while i < len(tokens):
            if cmd == "s" and tokens[i] == "p":
                i += 1
                continue
            if tokens[i].isalpha():
                break
            values.append(finite(tokens[i]) / m)
            i += 1
        if len(values) < 2 or len(values) % 2:
            raise ValueError(f"{cmd} 后需要成对的 X、Y 坐标")
        points = [P(x, y) for x, y in zip(values[::2], values[1::2])]
        if cmd in ("m", "n"):
            if cmd == "m" and not result.isEmpty():
                result.closeSubpath()
            result.moveTo(points[0])
            for pt in points[1:]:
                result.lineTo(pt)
        elif cmd == "l":
            for pt in points:
                result.lineTo(pt)
        elif cmd == "b":
            if len(points) % 3:
                raise ValueError("每段 b 需要 2 个控制点和 1 个终点")
            for j in range(0, len(points), 3):
                result.cubicTo(*points[j : j + 3])
        elif cmd == "s":
            closed = i < len(tokens) and tokens[i] == "c"
            spline(result, [result.currentPosition()] + points, closed)
            i += int(closed)
    if result.isEmpty():
        raise ValueError("至少需要一条线段")
    result.closeSubpath()
    validate_path(result)
    return result


def bgr(hexcolor):
    s = hexcolor.lstrip("#").upper()
    if not re.fullmatch(r"[A-F0-9]{6}", s):
        raise ValueError("颜色应为六位十六进制值")
    return s[4:6] + s[2:4] + s[:2]


def _style_table(text):
    """Extract named V4+ styles without interpreting dialogue as executable code."""
    table = {}
    fields = []
    for line in text.splitlines():
        head, sep, data = line.partition(":")
        key = head.lower().strip()
        if sep and key == "format" and "primarycolour" in data.lower():
            fields = [v.strip().lower() for v in data.split(",")]
        elif sep and key == "style" and fields:
            attrs = dict(zip(fields, (v.strip() for v in data.split(","))))
            if "name" in attrs:
                table[attrs["name"].casefold()] = attrs
    return table


def _style_ink(value, default):
    if not value:
        return default, 1.0
    try:
        n = int(value[2:].rstrip("&"), 16) if value[:2].upper() == "&H" else int(value)
        return "#" + bgr(f"{n & 0xFFFFFF:06x}").lower(), 1.0 - ((n >> 24) & 255) / 255.0
    except ValueError:
        return default, 1.0


def _static_tags(text):
    # Discard animated overrides as a whole, including nested clip parameters.
    result = []
    start = 0
    while True:
        found = re.search(r"\\t\s*\(", text[start:], re.I)
        if not found:
            result.append(text[start:])
            return "".join(result)
        result.append(text[start : start + found.start()])
        j = start + found.end()
        depth = 1
        while depth and j < len(text):
            depth += int(text[j] == "(") - int(text[j] == ")")
            j += 1
        start = j


def _paint_ass(raw, level, tags, style, default, playres=None, margins=None):
    path = parse_path(raw, level)

    def last(pattern, initial):
        matches = re.findall(pattern, tags, re.I)
        return matches[-1] if matches else initial

    def number(tag, field, initial):
        return finite(last(r"\\" + tag + "(" + PAIR + ")", style.get(field, initial)), 100000)

    def color(key, alpha_key, field, default):
        initial, opacity = _style_ink(style.get(field), default)
        code = last(r"\\" + key + r"&H([0-9A-F]{1,8})&?", None)
        alpha = last(r"\\(?:" + alpha_key + r"|alpha)&H([0-9A-F]{1,2})&?", None)
        return (
            "#" + bgr(code[-6:].zfill(6)).lower() if code else initial,
            1.0 - int(alpha, 16) / 255 if alpha else opacity,
        )

    f, opacity = color("1?c", "1a", "primarycolour", default)
    edge, outer_opacity = color("3c", "3a", "outlinecolour", "#000000")
    width = max(0.0, number("bord", "outline", 0))
    sx = number("fscx", "scalex", 100.0) * 0.01
    sy = number("fscy", "scaley", 100.0) * 0.01
    rz = number("frz?", "angle", 0.0)
    align = int(last(r"\\an([1-9])", style.get("alignment", 7)))
    align = align if 1 <= align <= 9 else 7
    ax = ((align - 1) % 3) / 2
    ay = (2 - (align - 1) // 3) / 2
    coords = r"\(\s*(" + PAIR + r")\s*,\s*(" + PAIR + r")\s*"
    pos = last(r"\\pos" + coords + r"\)", None) or last(r"\\move" + coords + r",", None)
    if pos:
        x, y = map(finite, pos)
    elif playres and style:
        margin = [
            finite(n or 0) or finite(style.get(k, "0"))
            for n, k in zip(margins or ["0"] * 3, ("marginl", "marginr", "marginv"))
        ]
        x = (
            margin[0]
            if ax == 0
            else playres[0] - margin[1]
            if ax == 1
            else (playres[0] + margin[0] - margin[1]) / 2
        )
        y = margin[2] if ay == 0 else playres[1] - margin[2] if ay == 1 else playres[1] / 2
    else:
        x, y = 0.0, 0.0
    org = last(r"\\org" + coords + r"\)", None)
    cx, cy = map(finite, org) if org else (x, y)
    bounds = path.controlPointRect()
    m = Matrix().translate(cx, cy).rotate(-rz).translate(x - cx, y - cy)
    m.scale(sx, sy).translate(-ax * bounds.width(), -ay * bounds.height())
    if not m.isIdentity():
        path = m.map(path)
    validate_path(path)
    if width and outer_opacity > 0 and abs(opacity - outer_opacity) > 1e-6:
        # ASS outline opacity can be independent of the fill. Preserve both.
        from .path_math import combine

        edge_path = combine(outline(path, width * 2), path, "minus")
        if not edge_path.isEmpty():
            yield Shape(edge_path, edge, opacity=outer_opacity, name="ASS 描边")
        if opacity > 0:
            yield Shape(path, f, opacity=opacity, name="ASS 绘图")
    else:
        edge_on = width > 0 and outer_opacity > 0
        yield Shape(path, f, edge if edge_on else None, width or 1.0, opacity, "ASS 绘图", outside=edge_on)


def _tagged_line(line, fill, style=None, playres=None, margins=None):
    style = style or {}
    groups = []
    level = 0
    for match in re.finditer(r"\{([^{}]*)\}|([^{}]+)", line):
        code, raw = match.groups()
        if raw is None:
            code = _static_tags(code)
            if re.search(r"\\r(?:[^\\]*)", code, re.I):
                groups = []
            levels = re.findall(r"\\p([0-8])\b", code, re.I)
            if levels:
                level = int(levels[-1])
            groups.append(code)
            if len(groups) > 512:
                raise ValueError("单行 ASS 标签过多，请拆分事件")
        elif level and raw.strip():
            yield from _paint_ass(raw, level, "".join(groups), style, fill, playres, margins)


def _clips(text, fill):
    for args in re.findall(r"\\i?clip\(([^)]*)\)", text, re.I):
        bits = args.strip().split(",")
        if len(bits) == 4:
            a, b, c, d = map(finite, bits)
            path = fresh()
            path.addRect(a, b, c - a, d - b)
        elif len(bits) == 2:
            path = parse_path(bits[1], int(bits[0]))
        else:
            path = parse_path(args, 1)
        if not path.isEmpty():
            yield Shape(path, fill, name="ASS 裁剪")


def read_ass(text: str, p=1, fill="#141c26"):
    text = text.strip("\ufeff \r\t\n")
    if len(text) > MAX_INPUT:
        raise ValueError("ASS 数据过长")
    if not text:
        raise ValueError("请先填入绘图指令")
    items = []
    drawing = re.compile(r"\\p[1-8]\b", re.I)
    if re.search(r"^Dialogue\s*:", text, re.M | re.I):
        styles = _style_table(text)
        res = []
        for key in ("X", "Y"):
            m = re.search(r"(?im)^PlayRes" + key + r"\s*:\s*(\d+)", text)
            if m:
                res.append(finite(m[1], 100000))
        rows = []
        for row in text.splitlines():
            if re.match(r"^Dialogue\s*:", row, re.I):
                fields = row.split(",", 9)
                if len(fields) == 10 and drawing.search(fields[-1]):
                    try:
                        layer = int(fields[0].split(":", 1)[1])
                    except ValueError:
                        layer = 0
                    rows.append((layer, fields))
        for _, fields in sorted(rows, key=lambda v: v[0]):
            style = styles.get(fields[3].strip().casefold(), {})
            items.extend(_tagged_line(fields[-1], fill, style, res if len(res) == 2 else None, fields[5:8]))
        if not rows:
            items.extend(_clips(text, fill))
    elif drawing.search(text):
        # A single drawing may wrap over several physical lines.
        for line in re.split(r"\r?\n(?=\s*\{[^{}]*\\p[1-8]\b)", text):
            items.extend(_tagged_line(line, fill))
    elif re.search(r"\\i?clip\(", text, re.I):
        items.extend(_clips(text, fill))
    else:
        items.append(Shape(parse_path(text, p), fill, name="ASS 路径"))
    if not items:
        raise ValueError("没有识别到 ASS 绘图指令")
    if len(items) > 80000 or sum(s.path.elementCount() for s in items) > 3_000_000:
        raise ValueError("ASS 绘图对象过多，请拆分到多个文件")
    return items


def path_text(path, p=1, origin=P()):
    path = nonzero(path)
    factor = scale(p)
    ox, oy = origin.x(), origin.y()
    out = []
    last = ""
    i = 0
    n = path.elementCount()

    def coord(e):
        a, b = round((e.x - ox) * factor), round((e.y - oy) * factor)
        if abs(a) > 33_000_000 or abs(b) > 33_000_000:
            raise ValueError("ASS 坐标过大，请降低绘图精度")
        return f"{a} {b}"

    while i < n:
        e = path.elementAt(i)
        if e.isMoveTo():
            last = "m"
            out.append("m " + coord(e))
        elif e.isCurveTo():
            if last != "b":
                out.append("b")
            last = "b"
            out.extend(coord(path.elementAt(j)) for j in range(i, i + 3))
            i += 2
        else:
            if last != "l":
                out.append("l")
            out.append(coord(e))
            last = "l"
        i += 1
    return " ".join(out)


def visible(items):
    return [s for s in items if s.visible and s.opacity > 0 and (s.fill or s.stroke) and not s.path.isEmpty()]


def to_path(items, p=1, origin=P(), placement=None):
    if placement:
        items, origin = placement.transform(items, origin), P()
    out = []
    for shape in visible(items):
        out.append(path_text(shape.path if shape.fill else shape.painted(), p, origin))
    return " ".join(out)


def as_clip(items, p=1, inverse=False, origin=P(), placement=None):
    key = "iclip" if inverse else "clip"
    drawing = to_path(items, p, origin, placement)
    if not drawing:
        return ""
    return "\\" + key + "(" + (str(p) + "," if p != 1 else "") + drawing + ")"


def time_string(cs):
    if not 0 <= cs < 3600000:
        raise ValueError("时间超出 ASS 范围")
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def parse_time(text):
    match = TIME.fullmatch(text.strip())
    if not match:
        raise ValueError("时间格式示例 0:01:23.45")
    h, m, s, c = map(int, match.groups())
    return ((h * 60 + m) * 60 + s) * 100 + c


def painted_layers(items):
    for item in visible(items):
        if item.fill:
            yield (
                item.path,
                item.fill,
                item.opacity,
                (item.stroke, item.width) if item.stroke and item.outside else None,
            )
        if item.stroke and item.width > 0 and not (item.fill and item.outside):
            yield outline(item.path, item.width), item.stroke, item.opacity, None


def _batches(items, p, origin, compact):
    payload, regions = [], []
    previous = None
    size = 0
    for path, color, opacity, edge in painted_layers(items):
        raw = path_text(path, p, origin)
        style = (color, opacity, edge)
        eligible = (
            compact and style == previous and opacity == 1 and size + len(raw) < 7200 and len(regions) < 96
        )
        if payload and (not eligible or any(r.intersects(path) for r in regions)):
            yield " ".join(payload), *previous
            payload, regions, size = [], [], 0
        payload.append(raw)
        regions.append(path)
        previous = style
        size += len(raw) + 1
    if payload:
        yield " ".join(payload), *previous


def tags(items, p=4, origin=P(), compact=True, placement=None):
    pos = "0,0"
    if placement:
        pos = num(placement.x) + "," + num(placement.y)
        items, origin = placement.transform(items, origin, position=False), P()
    for raw, color, opacity, edge in _batches(items, p, origin, compact):
        if not raw:
            continue
        alpha = round(255 * (1 - opacity))
        edge_tag = (
            (r"\bord" + num(edge[1]) + r"\3c&H" + bgr(edge[0]) + r"&\3a&H" + f"{alpha:02X}&")
            if edge
            else r"\bord0"
        )
        yield (
            r"{\an7\pos("
            + pos
            + r")\fscx100\fscy100\frz0"
            + edge_tag
            + r"\shad0\blur0\1c&H"
            + bgr(color)
            + r"&\1a&H"
            + f"{alpha:02X}"
            + r"&\p"
            + str(p)
            + "}"
            + raw
            + r"{\p0}"
        )


def events(items, p=4, start=0, end=500, style="SVG2ASS", layer=0, origin=P(), compact=False, placement=None):
    if end <= start:
        raise ValueError("结束时间应晚于开始时间")
    if not 0 <= int(layer) <= 9999:
        raise ValueError("事件层级须在 0 到 9999 之间")
    if not style.strip() or len(style) > 128 or any(k in style for k in ",\r\n\x00"):
        raise ValueError("样式名不能为空或含逗号")
    head = f"Dialogue: {int(layer)},{time_string(start)},{time_string(end)},{style.strip()},,0,0,0,,"
    return "\r\n".join(head + body for body in tags(items, p, origin, compact, placement))


def write_ass(
    items,
    w,
    h,
    p=4,
    start=0,
    end=500,
    style="SVG2ASS",
    layer=0,
    origin=P(),
    compact=False,
    placement=None,
    matrix="None",
):
    if matrix not in ("None", "TV.601", "TV.709", "PC.601", "PC.709"):
        raise ValueError("不支持的 ASS 颜色矩阵")
    if placement:
        w, h = placement.width, placement.height
    lines = events(items, p, start, end, style, layer, origin, compact, placement)
    if not lines:
        raise ValueError("没有可导出的可见矢量")
    head = f"""[Script Info]
; Created with SVG2ASS
ScriptType: v4.00+
PlayResX: {round(w)}
PlayResY: {round(h)}
ScaledBorderAndShadow: yes
WrapStyle: 2
YCbCr Matrix: {matrix}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: {style.strip()},Arial,40,&H00FFFFFF,&H00000000,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return "\ufeff" + head.replace("\n", "\r\n") + lines + "\r\n"
