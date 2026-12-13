"""Portable project files, guarded import and atomic export."""

from __future__ import annotations

import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path as File
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSizeF, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen

from . import VERSION, ass, svg
from .document import Scene
from .geometry import ODD, WIND, P, Rect, Shape
from .trace_options import Options

RASTER = (
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".webp",
    ".tif",
    ".tiff",
    ".gif",
    ".ico",
    ".tga",
    ".ppm",
    ".pgm",
    ".pbm",
)
PROJECT = ".s2a"
MAX_PIXELS = 55_000_000
MAX_ZIP = 300 * 1024 * 1024
MAX_JSON = 96 * 1024 * 1024


@contextmanager
def atomic(path):
    path = File(path).absolute()
    fd, temp = tempfile.mkstemp(prefix=".svg2ass-", suffix=".part", dir=path.parent)
    os.close(fd)
    try:
        yield File(temp)
        os.replace(temp, path)
    finally:
        if os.path.isfile(temp):
            os.unlink(temp)


def save_text(path, content):
    with atomic(path) as tmp:
        tmp.write_bytes(content.encode("utf-8"))


def read_text(path, max_length=svg.MAX_TEXT):
    f = File(path)
    if f.stat().st_size > max_length:
        raise ValueError("文件过大，请先拆分")
    data = f.read_bytes()
    return data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")


def png_data(image):
    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(data, "PNG"):
        raise OSError("图片编码失败")
    return bytes(data.data())


def read_image(source):
    if isinstance(source, bytes):
        buf = QBuffer()
        buf.setData(source)
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buf)
    else:
        reader = QImageReader(str(source))
    reader.setAutoTransform(True)
    reader.setDecideFormatFromContent(True)
    size = reader.size()
    if size.width() * size.height() > MAX_PIXELS:
        raise ValueError("位图超过 5500 万像素，请裁剪后导入")
    image = reader.read()
    if image.isNull():
        raise ValueError("无法读取位图。" + reader.errorString())
    if image.width() * image.height() > MAX_PIXELS:
        raise ValueError("位图超过 5500 万像素")
    image.setDevicePixelRatio(1.0)
    return image


def shape_data(shape):
    return {
        "d": svg.to_d(shape.path, 6),
        "fill": shape.fill,
        "stroke": shape.stroke,
        "width": shape.width,
        "opacity": shape.opacity,
        "name": shape.name,
        "visible": shape.visible,
        **({"before_solo": shape.before_solo} if shape.before_solo is not None else {}),
        "locked": shape.locked,
        "group": shape.group,
        "outside": shape.outside,
        "evenodd": shape.path.fillRule() == ODD,
    }


def _color(v):
    if v is None:
        return None
    if not isinstance(v, str) or not re.fullmatch("#[0-9a-fA-F]{6}", v):
        raise ValueError("无效颜色")
    return v.lower()


def _text(v, size=240):
    if not isinstance(v, str):
        raise ValueError("无效文本")
    return "".join(ch for ch in v if ch.isprintable())[:size]


def decode_shapes(rows):
    if not isinstance(rows, list) or len(rows) > 80000:
        raise ValueError("图形数量过多或数据不完整")
    shapes = []
    elements = 0
    for r in rows:
        path = svg.parse_d(r["d"], ODD if r.get("evenodd", False) else WIND)
        elements += path.elementCount()
        if elements > 3_000_000:
            raise ValueError("文件的节点总数过多")
        fill, stroke = _color(r.get("fill")), _color(r.get("stroke"))
        shape = Shape(
            path,
            fill,
            stroke,
            max(0.001, svg.finite(r.get("width", 1), 100000)),
            max(0.0, min(1.0, svg.finite(r.get("opacity", 1)))),
            _text(r.get("name", "路径")),
            bool(r.get("visible", True)),
            bool(r.get("locked", False)),
            _text(r.get("group", "")),
            bool(r.get("outside", False)),
            r.get("before_solo") if type(r.get("before_solo")) is bool else None,
        )
        shapes.append(shape)
    return shapes


def save_project(path, scene, options, extra=None):
    doc = {
        "type": "svg2ass",
        "format": 1,
        "version": VERSION,
        "width": scene.width,
        "height": scene.height,
        "paper": scene.paper,
        "reference": scene.bitmap is not None,
        "reference_opacity": scene.reference_opacity,
        "show_bitmap": scene.show_bitmap,
        "source": scene.source,
        "region": scene.region,
        "last_trace": scene.last_trace,
        "options": options.save(),
        "objects": [shape_data(s) for s in scene.shapes],
        "extras": extra or {},
    }
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if (
        len(raw) > MAX_JSON
        or len(scene.shapes) > 80000
        or sum(i.path.elementCount() for i in scene.shapes) > 3_000_000
    ):
        raise ValueError("工程超出单文件容量，请拆分后保存")
    with atomic(path) as tmp:
        with ZipFile(tmp, "w", compression=ZIP_DEFLATED, compresslevel=4) as archive:
            archive.writestr("drawing.json", raw)
            if scene.bitmap is not None:
                image = png_data(scene.bitmap)
                if len(image) + len(raw) > MAX_ZIP:
                    raise ValueError("工程与参考图合计超过 300 MiB，请缩小参考图或拆分工程")
                archive.writestr("source.png", image, compress_type=ZIP_STORED)


def open_project(path):
    try:
        with ZipFile(path, "r") as archive:
            if len(archive.infolist()) > 16 or sum(x.file_size for x in archive.infolist()) > MAX_ZIP:
                raise ValueError("工程数据过大")
            if archive.getinfo("drawing.json").file_size > MAX_JSON:
                raise ValueError("工程绘图数据过大")
            doc = json.loads(archive.read("drawing.json"))
            if doc.get("format") != 1 or doc.get("type") != "svg2ass":
                raise ValueError("该文件版本无法读取")
            w, h = int(doc["width"]), int(doc["height"])
            if min(w, h) < 1 or max(w, h) > 100000:
                raise ValueError("画板尺寸无效")
            bitmap = read_image(archive.read("source.png")) if doc.get("reference") else None
        items = decode_shapes(doc["objects"])
        region = doc.get("region")
        if region is not None:
            x, y, rw, rh = [int(n) for n in region]
            region = (
                (x, y, rw, rh)
                if bitmap
                and min(x, y) >= 0
                and min(rw, rh) > 0
                and x + rw <= bitmap.width()
                and y + rh <= bitmap.height()
                else None
            )
        s = Scene(
            w,
            h,
            tuple(items),
            bitmap,
            _text(doc.get("source", "")),
            bool(doc.get("show_bitmap", True)),
            min(1.0, max(0.0, svg.finite(doc.get("reference_opacity", 0.55)))),
            region,
            _color(doc.get("paper")),
            _text(doc.get("last_trace", "")),
        )
        return s, Options.load(doc.get("options", {})), doc.get("extras", {})
    except (
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
        BadZipFile,
        json.JSONDecodeError,
    ) as e:
        raise ValueError("工程损坏或缺少必要数据") from e


def imported_scene(path, gradient_steps=24):
    path = File(path)
    suffix = path.suffix.lower()
    if suffix == PROJECT:
        s, cfg, extras = open_project(path)
        return s, cfg, extras, []
    if suffix == ".svg":
        w, h, items, warnings = svg.read_svg(read_text(path), gradient_steps=gradient_steps)
        return Scene(w, h, tuple(items)), None, {}, warnings
    if suffix in (".ass", ".ssa", ".txt"):
        text = read_text(path, ass.MAX_INPUT)
        items = ass.read_ass(text)

        def res(key, default):
            m = re.search(r"(?im)^PlayRes" + key + r"\s*:\s*(\d+)", text)
            return min(100000, max(1, int(m[1]))) if m else default

        return (
            Scene(res("X", 1920), res("Y", 1080), tuple(items)),
            None,
            {},
            ["仅导入绘图的几何、主色和位置，忽略对白、时轴与动态样式"],
        )
    if suffix not in RASTER:
        raise ValueError("当前格式无法打开")
    image = read_image(path)
    return (
        Scene(image.width(), image.height(), bitmap=image, source=path.name, reference_opacity=1.0),
        None,
        {},
        [],
    )


def draw_shapes(painter, shapes, clip=None, wire=None, exclude=None, *, indices=None):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if wire:
        pen = QPen(QColor(wire), 1)
        pen.setCosmetic(True)
    base_alpha = painter.opacity()
    last_alpha = 1.0
    pairs = enumerate(shapes) if indices is None else ((i, shapes[i]) for i in indices)
    for i, s in pairs:
        if not s.visible or s.opacity <= 0 or (exclude and i in exclude):
            continue
        if clip is not None and not clip.intersects(s.extents() if s.stroke else s.bounds):
            continue
        if wire:
            painter.strokePath(s.path, pen)
            continue
        if s.opacity != last_alpha:
            painter.setOpacity(base_alpha * s.opacity)
            last_alpha = s.opacity
        behind = s.outside and bool(s.fill)
        if s.fill and not behind:
            painter.fillPath(s.path, QColor(s.fill))
        if s.stroke and s.width > 0:
            stroke = QPen(QColor(s.stroke), s.width * (2 if behind else 1))
            stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.strokePath(s.path, stroke)
        if behind:
            painter.fillPath(s.path, QColor(s.fill))
    painter.restore()


def rasterize(shapes, w, h, origin=P(), zoom=1.0, background=None):
    iw, ih = max(1, round(w * zoom)), max(1, round(h * zoom))
    if iw * ih > 90_000_000 or max(iw, ih) > 32000:
        raise ValueError("导出尺寸过大，请降低倍率或缩小范围")
    image = QImage(iw, ih, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise MemoryError("无法创建导出图片")
    image.fill(QColor(background) if background else Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.scale(zoom, zoom)
        painter.translate(-origin)
        draw_shapes(painter, shapes)
    finally:
        painter.end()
    return image


def save_png(path, shapes, w, h, origin=P(), zoom=1.0, background=None):
    image = rasterize(shapes, w, h, origin, zoom, background)
    with atomic(path) as tmp:
        if not image.save(str(tmp), "PNG"):
            raise OSError("无法写入 PNG 文件")


def save_pdf(path, shapes, w, h, origin=P(), background=None):
    with atomic(path) as tmp:
        pdf = QPdfWriter(str(tmp))
        pdf.setCreator("SVG2ASS " + VERSION)
        pdf.setTitle(File(path).stem)
        pdf.setResolution(96)
        unit = QPageSize.Unit.Point
        size = QPageSize(QSizeF(w * 0.75, h * 0.75), unit, "SVG2ASS", QPageSize.SizeMatchPolicy.ExactMatch)
        pdf.setPageSize(size)
        pdf.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Point)
        q = QPainter(pdf)
        if not q.isActive():
            raise OSError("无法创建 PDF")
        try:
            if background:
                q.fillRect(Rect(0, 0, w, h), QColor(background))
            q.translate(-origin)
            draw_shapes(q, shapes)
        finally:
            q.end()
            del q
            del pdf
