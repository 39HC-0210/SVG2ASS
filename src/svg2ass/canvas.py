"""Interactive vector canvas. World coordinates are always in artboard pixels."""

from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtCore import QEasingCurve, QLineF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from . import sculpt
from .geometry import (
    Contour,
    Matrix,
    Node,
    P,
    Path,
    Rect,
    Shape,
    around,
    assembled,
    contours,
    fresh,
    from_polyline,
    mix,
    nearest,
    norm,
    regular,
    union_rects,
)
from .motion import motion_enabled
from .spatial import Grid
from .storage import draw_shapes

SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier
ALT = Qt.KeyboardModifier.AltModifier
LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton
MID = Qt.MouseButton.MiddleButton
NONE = Qt.BrushStyle.NoBrush
NO_PEN = Qt.PenStyle.NoPen
SELECT = "#167ff4"
HOVER = "#34a4fb"
MARKER = "#ff945e"
DARK = "#171717"
TOOLS = {
    "select": ("选择", "V", "拖动移动或框选，Shift 多选，双击编辑节点"),
    "node": ("节点", "A", "拖动锚点或手柄，双击曲线加点，双击锚点切换平滑"),
    "pull": ("推拉", "W", "拖动调整轮廓，按住 Shift 刷过局部去毛边，方括号调节笔刷大小"),
    "eraser": ("橡皮擦", "D", "擦除局部，Alt 擦除整个对象，方括号调节笔刷大小"),
    "pen": ("钢笔", "P", "单击折线，按住拖出曲线，点起点闭合，回车结束"),
    "cubic": ("贝塞尔", "B", "依次点起点、两个控制点和终点，回车结束"),
    "pencil": ("铅笔", "N", "按住绘制自由曲线，靠近起点松开可闭合"),
    "line": ("直线", "L", "按住 Shift 限制为 45° 的倍数"),
    "rect": ("矩形", "R", "Shift 正方形，Alt 从中心绘制"),
    "ellipse": ("椭圆", "E", "Shift 正圆，Alt 从中心绘制"),
    "polygon": ("多边形", "G", "从中心向外拖动，上下键改变边数"),
    "star": ("星形", "S", "从中心向外拖动，上下键改变角数"),
    "pick": ("吸管", "I", "单击取色，Shift 取矢量色"),
    "region": ("描摹区域", "C", "拖动框选，双击恢复全图"),
    "hand": ("抓手", "H", "拖动画布，滚轮缩放，双击适应窗口"),
}
SHAPES = ("line", "rect", "ellipse", "polygon", "star")


def _pen(color, width=1.0, dash=False):
    pen = QPen(QColor(color), width)
    pen.setCosmetic(True)
    if dash:
        pen.setStyle(Qt.PenStyle.DashLine)
    return pen


def constrained(a, b, deg=45.0):
    angle = math.atan2(b.y() - a.y(), b.x() - a.x())
    step = math.radians(deg)
    theta = round(angle / step) * step
    return a + P(math.cos(theta), math.sin(theta)) * norm(b - a)


def qrect(a, b):
    return Rect(a, b).normalized()


def _corners(r):
    c = r.center()
    return (
        r.topLeft(),
        P(c.x(), r.top()),
        r.topRight(),
        P(r.right(), c.y()),
        r.bottomRight(),
        P(c.x(), r.bottom()),
        r.bottomLeft(),
        P(r.left(), c.y()),
    )


class Canvas(QWidget):
    positionChanged = Signal(object)
    zoomChanged = Signal(float)
    toolChanged = Signal(str)
    modeChanged = Signal(str)
    message = Signal(str)
    sampled = Signal(str, object)
    regionSet = Signal(object)
    context = Signal(object)
    nodeChanged = Signal()
    gestureChanged = Signal()
    traceRequest = Signal()
    styleChanged = Signal()

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setObjectName("canvas")
        self.setAccessibleName("矢量画布")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(280, 205)
        self.doc = doc
        self.show_welcome = False
        self.drop_active = False
        self.zoom = 1.0
        self.pan = P()
        self.fit_mode = True
        self.tool = "select"
        self.space = False
        self.shift = False
        self.hover = -1
        self.hover_node = None
        self.mouse = P()
        self.pointer = P()
        self.press = P()
        self.start = P()
        self.end = P()
        self.drag = ""
        self.saved_drag = ""
        self.dragged = False
        self.temp = {}
        self._moving = None
        self._moving_offset = P()
        self.pen_nodes = []
        self.cubic_controls = []
        self.free_points = []
        self.parts = []
        self.node_shape = None
        self.nodes = set()
        self.node_part = 0
        self.preview = None
        self.preview_mode = "compare"
        self.divider = 0.5
        self.wipe = False
        self.peek = False
        self.trace_context = False
        self.wireframe = False
        self.contrast = False
        self.grid = False
        self.snap = False
        self.guides = True
        self.grid_size = 16
        self.guide_x = self.guide_y = None
        self.style = Shape(fresh(), "#178875", None, 3.0)
        self.sides = 5
        self.radius = 0.0
        self.smoothing = 65
        self.brush_diameters = {"pull": 96.0, "eraser": 22.0}
        self._pull_cache = {}
        self._erase_whole = False
        self.cache = {}
        self._indices = {}
        self._selection_box = None
        self.animations = motion_enabled()
        self._wheel_start = self._wheel_goal = 1.0
        self._wheel_at = P()
        self._zoom_motion = QVariantAnimation(self)
        self._zoom_motion.setDuration(88)
        self._zoom_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_motion.setStartValue(0.0)
        self._zoom_motion.setEndValue(1.0)
        self._zoom_motion.valueChanged.connect(self._zoom_frame)
        self._settle = QTimer(self, singleShot=True, interval=110)
        self._settle.timeout.connect(self.update)
        self._tile = None
        self._dots = None
        self._node_index = None
        self._rotation = 0.0
        self._base_rect = None
        self._handles = []
        doc.changed.connect(self._changed)
        doc.selectionChanged.connect(self._selection)
        self.reset_cursor()

    def _changed(self, label):
        self.cache.clear()
        self._indices.clear()
        self._moving = None
        self._selection_box = None
        self.temp.clear()
        self.hover = -1
        if label == "打开" or self.doc.scene.bitmap is None:
            self.wipe = False
            self.peek = False
        if label == "打开":
            self.clear_gesture()
            self.preview = None
            self.trace_context = False
            self.fit()
        self.update()

    def _selected_box(self):
        if self._selection_box is None:
            ids = self.doc.editable
            if not ids:
                return None
            self._selection_box = union_rects(self.doc.items[i].bounds for i in ids)
        return self._selection_box

    def _selection(self):
        self._node_index = None
        self._selection_box = None
        self.parts = []
        self.nodes.clear()
        self.hover_node = None
        self.node_shape = None
        if self.tool == "node" and len(self.doc.editable) == 1:
            self.node_shape = self.doc.editable[0]
            self.parts = contours(self.doc.items[self.node_shape].path)
        self.nodeChanged.emit()
        self.update()

    def sizeHint(self):
        return QSize(900, 650)

    def transform(self):
        return Matrix().translate(self.pan.x(), self.pan.y()).scale(self.zoom, self.zoom)

    def screen(self, p):
        return self.pan + p * self.zoom

    def world(self, p):
        return (p - self.pan) / self.zoom

    def screen_rect(self, r):
        return Rect(self.screen(r.topLeft()), self.screen(r.bottomRight())).normalized()

    def board(self):
        return self.screen_rect(self.doc.scene.artboard())

    def _stop_zoom(self):
        if self._zoom_motion.state() == QVariantAnimation.State.Running:
            self._zoom_motion.stop()
            self.update()
        if self._settle.isActive():
            self._settle.stop()
            self.update()

    def set_zoom(self, z, at=None):
        self._stop_zoom()
        at = at if at is not None else P(self.width() / 2, self.height() / 2)
        self._zoom_at(z, at)

    def _zoom_at(self, z, at):
        z = min(128.0, max(0.002, z))
        self.pan = at - self.world(at) * z
        self.zoom = z
        self.fit_mode = False
        self.zoomChanged.emit(z)
        self.update()

    def _zoom_frame(self, t):
        self._zoom_at(self._wheel_start + t * (self._wheel_goal - self._wheel_start), self._wheel_at)

    def fit(self, selection=False):
        self._stop_zoom()
        r = self.doc.selection_bounds(True) if selection and self.doc.selection else self.doc.scene.artboard()
        width, height = self.width(), self.height()
        mx = min(84.0, width * 0.10)
        my = min(66.0, height * 0.13)
        z = min((width - mx) / max(1, r.width()), (height - my) / max(1, r.height()), 128.0)
        self.zoom = max(0.002, z)
        self.pan = P(width / 2, height / 2) - r.center() * self.zoom
        self.fit_mode = not selection
        self.zoomChanged.emit(self.zoom)
        self.update()

    def resizeEvent(self, e):
        if self.fit_mode:
            self.fit()
        elif e.oldSize().isValid():
            self.pan += P(
                (e.size().width() - e.oldSize().width()) / 2, (e.size().height() - e.oldSize().height()) / 2
            )
        super().resizeEvent(e)

    def wheelEvent(self, event):
        d = event.angleDelta().y()
        pixels = event.pixelDelta().y()
        if not d:
            d = pixels * 2
        if not d:
            event.ignore()
            return
        at = P(event.position())
        running = self._zoom_motion.state() == QVariantAnimation.State.Running
        base = self._wheel_goal if running else self.zoom
        factor = math.pow(1.18, max(-6, min(6, d / 120)))
        goal = min(128.0, max(0.002, base * factor))
        self._stop_zoom()
        # Touchpads already supply intermediate positions. Geometry gestures
        # also stay immediate so a new point never lands in a moving view.
        if pixels or abs(d) < 120 or self.drag or self.pen_nodes or not self.animations:
            self._zoom_at(goal, at)
        else:
            self._wheel_at = at
            self._wheel_start = self.zoom + (goal - self.zoom) * 0.32
            self._wheel_goal = goal
            self._zoom_at(self._wheel_start, at)
            self._zoom_motion.start()
        if not self.drag:
            self._settle.start()
        event.accept()

    def switch(self, tool):
        if tool not in TOOLS:
            return
        if self.tool != tool:
            if self.pen_nodes and len(self.pen_nodes) >= 2:
                self.finish_path()
            self.clear_gesture()
            self.tool = tool
            self.hover = -1
            self._selection()
        self.reset_cursor()
        self.toolChanged.emit(tool)
        self.setFocus()
        self.update()

    def reset_cursor(self):
        if self.drag == "pan":
            c = Qt.CursorShape.ClosedHandCursor
        elif self.space or self.tool == "hand":
            c = Qt.CursorShape.OpenHandCursor
        elif self.drag == "divider":
            c = Qt.CursorShape.SplitHCursor
        elif self.tool == "select":
            c = Qt.CursorShape.ArrowCursor
        elif self.tool == "node" and self.hover_node:
            c = Qt.CursorShape.PointingHandCursor
        else:
            c = Qt.CursorShape.CrossCursor
        self._cursor_shape(c)

    def _cursor_shape(self, shape):
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def set_preview(self, items):
        self.cache.pop("preview", None)
        self._indices.pop("preview", None)
        self.preview = items
        self.hover = -1
        self.update()

    def set_mode(self, mode):
        self.preview_mode = mode
        self.modeChanged.emit(mode)
        self.update()

    def _divider_x(self):
        board = self.board()
        left = max(0.0, board.left())
        right = min(float(self.width()), board.right())
        return left + self.divider * (right - left)

    def edit_wipe(self):
        return (
            self.wipe
            and self.preview is None
            and not self.trace_context
            and self.doc.scene.bitmap is not None
            and bool(self.doc.items)
        )

    def _can_slide(self):
        active = self.edit_wipe() or self.preview is not None and self.preview_mode == "compare"
        return active and self.tool not in ("region", "pick", "hand")

    def _on_divider(self, point):
        if not self._can_slide():
            return False
        dx = abs(point.x() - self._divider_x())
        if not self.edit_wipe():
            return dx <= 16
        board = self.board()
        mid = (max(0.0, board.top()) + min(self.height(), board.bottom())) / 2
        # Only the centre grip should capture wide drags while editing.
        return dx <= 3 or (dx <= 16 and abs(point.y() - mid) <= 18)

    def _tile_brush(self, checker=False):
        if checker and self._tile:
            return self._tile
        if not checker and self._dots:
            return self._dots
        px = QPixmap(20, 20)
        px.fill(QColor("#e8ebee" if checker else "#141619"))
        painter = QPainter(px)
        if checker:
            painter.fillRect(0, 0, 10, 10, QColor("#cdd2d9"))
            painter.fillRect(10, 10, 10, 10, QColor("#cdd2d9"))
        else:
            painter.setPen(QColor("#23262b"))
            painter.drawPoint(10, 10)
        painter.end()
        if checker:
            self._tile = QBrush(px)
            return self._tile
        self._dots = QBrush(px)
        return self._dots

    def _candidates(self, items, key, rect):
        if len(items) < 128:
            return range(len(items))
        entry = self._indices.get(key)
        if entry is None or entry[0] is not items:
            scene = self.doc.scene
            index = Grid(
                (s.extents() if s.stroke else s.bounds for s in items), len(items), scene.width, scene.height
            )
            self._indices[key] = (items, index)
        else:
            index = entry[1]
        return index.query(rect)

    def _paint_vectors(self, q, items, key, wire=None, exclude=None, shift=None):
        if not items or (exclude and len(exclude) == len(items)):
            return
        camera = self.pan if shift is None else self.pan + shift * self.zoom

        def bounds(start, end):
            return Rect((start - camera) / self.zoom, (end - camera) / self.zoom)

        clip = bounds(P(), P(self.width(), self.height()))
        if len(items) < 88 and not exclude and sum(s.path.elementCount() for s in items) < 2800:
            q.save()
            q.setTransform(Matrix().translate(camera.x(), camera.y()).scale(self.zoom, self.zoom))
            draw_shapes(q, items, clip, wire)
            q.restore()
            return
        dpr = self.devicePixelRatioF()
        w, h = self.width(), self.height()
        stamp = (id(items), w, h, dpr, wire, frozenset(exclude) if exclude else None)
        cached = self.cache.get(key)
        if cached is not None and cached[0] == stamp:
            _, image, origin, scale, pan, coverage = cached
            if scale == self.zoom and camera == pan:
                q.drawImage(origin, image)
                return
            # Reproject the last sharpened frame only while the camera moves.
            # Overscan prevents blank margins. Always draw exact paths at rest.
            if shift is not None or self.drag == "pan" or self._settle.isActive():
                ratio = self.zoom / scale
                if 0.68 <= ratio <= 1.55 and coverage.contains(clip):
                    pos = camera + (origin - pan) * ratio
                    q.save()
                    q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                    q.translate(pos)
                    q.scale(ratio, ratio)
                    q.drawImage(P(), image)
                    q.restore()
                    return
        pad_x, pad_y = min(192, w // 5), min(144, h // 5)
        if w * h * dpr * dpr > 4000000:
            pad_x, pad_y = min(96, pad_x), min(72, pad_y)
        origin = P(-pad_x, -pad_y)
        clip = bounds(origin, P(w + pad_x, h + pad_y))
        image = QImage(
            round((w + pad_x * 2) * dpr),
            round((h + pad_y * 2) * dpr),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        if image.isNull():
            q.save()
            q.setTransform(Matrix().translate(camera.x(), camera.y()).scale(self.zoom, self.zoom))
            draw_shapes(q, items, clip, wire, exclude)
            q.restore()
            return
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            offset = camera - origin
            painter.setTransform(Matrix().translate(offset.x(), offset.y()).scale(self.zoom, self.zoom))
            ids = self._candidates(items, key, clip)
            draw_shapes(painter, items, clip, wire, exclude, indices=ids)
        finally:
            painter.end()
        self.cache[key] = (stamp, image, origin, self.zoom, P(camera), clip)
        q.drawImage(origin, image)

    def _bitmap(self, q, opacity=1.0):
        im = self.doc.scene.bitmap
        if im is None:
            return
        q.save()
        q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.zoom < 2.0)
        q.setTransform(self.transform())
        q.setOpacity(opacity)
        q.drawImage(P(), im)
        q.restore()

    def paintEvent(self, event):
        q = QPainter(self)
        try:
            self._paint(q)
            if self.drop_active:
                q.fillRect(self.rect(), QColor(255, 137, 81, 14))
                q.setBrush(NONE)
                q.setPen(_pen("#ff9864", 2))
                q.drawRoundedRect(Rect(self.rect()).adjusted(7, 7, -7, -7), 6, 6)
        finally:
            q.end()

    def _paint(self, q):
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        scene = self.doc.scene
        board = self.board()
        q.fillRect(self.rect(), self._tile_brush())
        if self.show_welcome:
            return
        for d, alpha in ((12, 10), (7, 17), (3, 36)):
            q.fillRect(board.adjusted(-d / 2, -d / 3, d / 2, d), QColor(0, 0, 0, alpha))
        paper = QColor(scene.paper) if scene.paper else self._tile_brush(True)
        if self.contrast or (
            self.preview
            and scene.paper == "#ffffff"
            and all(
                s.fill in ("#ffffff", "#fafafa", "#fefefe") or s.stroke == "#ffffff" for s in self.preview[:128]
            )
        ):
            paper = QColor("#303944")
        q.fillRect(board, paper)
        if self.peek and scene.bitmap is not None:
            self._bitmap(q)
            return
        # A single image plane for tracing. The live result never contaminates
        # the stored scene, selection, undo stack, or subsequent trace requests.
        if self.preview is not None:
            mode = self.preview_mode
            x = self._divider_x()
            if mode in ("source", "compare", "overlay", "wire"):
                self._bitmap(q, 0.4 if mode in ("overlay", "wire") else 1.0)
            if mode != "source":
                q.save()
                if mode == "compare":
                    q.setClipRect(Rect(x, 0, self.width() - x, self.height()))
                    q.fillRect(board, paper)
                if mode == "overlay":
                    q.setOpacity(0.79)
                self._paint_vectors(q, self.preview, "preview", SELECT if mode == "wire" else None)
                q.restore()
            if mode == "compare":
                self._draw_divider(q, x, board)
        else:
            if (
                not self.edit_wipe()
                and scene.bitmap is not None
                and (scene.show_bitmap or self.trace_context or self.tool == "region")
            ):
                self._bitmap(q, 1.0 if self.trace_context else scene.reference_opacity)
            if not (self.trace_context and scene.bitmap is not None):
                wire = SELECT if self.wireframe else None
                if self._moving is not None:
                    ids, selected, duplicate = self._moving
                    self._paint_vectors(q, scene.shapes, "drawing", wire, None if duplicate else ids)
                    self._paint_vectors(q, selected, "moving", wire, shift=self._moving_offset)
                else:
                    self._paint_vectors(
                        q,
                        scene.shapes,
                        "drawing",
                        wire,
                        self.temp if self.temp and self.drag != "duplicate" else None,
                    )
        if self.temp:
            q.save()
            q.setTransform(self.transform())
            draw_shapes(q, self.temp.values(), wire=SELECT if self.wireframe else None)
            q.restore()
        if self.edit_wipe():
            # A view-only wipe. Editable outlines and handles stay visible
            # above both halves for registering a path to the original.
            x = self._divider_x()
            q.save()
            q.setClipRect(Rect(0, 0, max(0.0, x), self.height()))
            q.fillRect(board, paper)
            self._bitmap(q)
            q.restore()
            self._draw_divider(q, x, board)
        if self.grid:
            self._draw_grid(q, board)
        if self.preview is None and not self.trace_context:
            self._draw_selection(q)
        if self.tool == "region" or (self.trace_context and scene.region):
            self._draw_region(q, board)
        if self.pen_nodes or self.drag in ("shape", "free"):
            self._draw_draft(q)
        if self.drag in ("marquee", "marquee_nodes"):
            r = qrect(self.press, self.mouse)
            q.setPen(_pen(SELECT))
            q.setBrush(QColor(18, 126, 245, 34))
            q.drawRect(r)
        if self.guide_x is not None:
            x = self.screen(P(self.guide_x, 0)).x()
            q.setPen(_pen("#ef4fa3", 1, True))
            q.drawLine(QLineF(x, 0, x, self.height()))
        if self.guide_y is not None:
            y = self.screen(P(0, self.guide_y)).y()
            q.setPen(_pen("#ef4fa3", 1, True))
            q.drawLine(QLineF(0, y, self.width(), y))
        if self.tool == "pick" and self.underMouse():
            self._draw_picker(q)
        if self.tool in self.brush_diameters and (
            self.underMouse() or self.drag in ("pull", "erase", "deburr")
        ):
            self._brush_indicator(q)
        if self.drag in ("shape", "region", "resize", "rotate", "move", "duplicate"):
            self._draw_info(q)

    def _brush_indicator(self, q):
        radius = self.brush_diameters[self.tool] * self.zoom / 2
        p = self.mouse
        color = "#ffa090" if self.tool == "eraser" else MARKER
        q.save()
        q.setBrush(NONE)
        if self.drag in ("erase", "deburr") and self.free_points:
            path = Path(self.screen(self.free_points[0]))
            for pt in self.free_points[1:]:
                path.lineTo(self.screen(pt))
            tint = "#634cc8c3" if self.drag == "deburr" else ("#88eb5344" if self._erase_whole else "#90ffb39e")
            pen = _pen(tint, radius * 2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            q.strokePath(path, pen)
        if self.drag == "pull":
            q.setPen(_pen("#aa008675", 1, True))
            q.drawEllipse(self.press, radius, radius)
            q.drawLine(QLineF(self.press, p))
        q.setPen(_pen("#aa10151c", 3))
        q.drawEllipse(p, radius, radius)
        q.setPen(_pen(color, 1.6))
        q.drawEllipse(p, radius, radius)
        q.restore()

    def _draw_divider(self, q, x, board):
        top, bottom = max(0.0, board.top()), min(self.height(), board.bottom())
        if bottom < top or x < 0 or x > self.width():
            return
        y = (top + bottom) / 2
        q.setPen(_pen("#121212", 3))
        q.drawLine(QLineF(x, top, x, bottom))
        q.setPen(_pen("#fff6eb", 1))
        q.drawLine(QLineF(x, top, x, bottom))
        q.setBrush(QColor("#1d1d1d"))
        q.setPen(_pen(MARKER, 1.6))
        q.drawRoundedRect(Rect(x - 14, y - 16, 28, 32), 3, 3)
        q.setPen(_pen(MARKER, 1.7))
        for sign in (-1.0, 1.0):
            q.drawPolyline(QPolygonF([P(x + sign * 4, y - 4), P(x + sign * 8, y), P(x + sign * 4, y + 4)]))
        for text, edge, side in (("原图", board.left(), 1), ("矢量", board.right(), -1)):
            xx = max(8.0, edge + 12) if side > 0 else min(self.width() - 60.0, edge - 64)
            if (side > 0 and xx + 54 > x) or (side < 0 and xx < x):
                continue
            rect = Rect(xx, top + 12, 52, 24)
            q.setPen(NO_PEN)
            q.setBrush(QColor(20, 20, 20, 222))
            q.drawRoundedRect(rect, 2, 2)
            q.setPen(QColor("#f2f5fa" if side > 0 else MARKER))
            q.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_grid(self, q, board):
        q.save()
        q.setClipRect(board)
        unit = self.grid_size * self.zoom
        while unit < 9:
            unit *= 2
        q.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        q.setPen(_pen("#3350697a"))
        x = board.left() % unit
        while x < self.width():
            q.drawLine(QLineF(x, 0, x, self.height()))
            x += unit
        y = board.top() % unit
        while y < self.height():
            q.drawLine(QLineF(0, y, self.width(), y))
            y += unit
        q.restore()

    def _draw_region(self, q, board):
        if self.drag == "region":
            r = qrect(self.press, self.mouse).intersected(board)
        elif self.doc.scene.region:
            r = self.screen_rect(Rect(*self.doc.scene.region))
        else:
            return
        p = Path()
        p.addRect(board)
        p.addRect(r)
        q.fillPath(p, QColor(15, 19, 24, 145))
        q.setPen(_pen("#121212", 2))
        q.setBrush(NONE)
        q.drawRect(r)
        q.setPen(_pen(MARKER, 1.5, True))
        q.drawRect(r)
        q.setPen(_pen("#402313", 1))
        q.setBrush(QColor(MARKER))
        for pos in _corners(r)[::2]:
            q.drawRect(Rect(pos.x() - 3, pos.y() - 3, 6, 6))

    def _draw_picker(self, q):
        col = self.sample(self.pointer)
        if col:
            origin = P(
                min(self.width() - 119, self.mouse.x() + 16), min(self.height() - 42, self.mouse.y() + 16)
            )
            q.setPen(_pen("#65717d"))
            q.setBrush(QColor("#242424"))
            q.drawRoundedRect(Rect(origin.x(), origin.y(), 106, 33), 7, 7)
            q.setPen(_pen("#f4f4f4"))
            q.setBrush(QColor(col))
            q.drawRoundedRect(Rect(origin.x() + 8, origin.y() + 7, 19, 19), 3, 3)
            q.drawText(Rect(origin.x() + 32, origin.y(), 72, 33), Qt.AlignmentFlag.AlignCenter, col.upper())

    def _draw_info(self, q):
        if self.drag == "rotate":
            text = f"{self._rotation:.1f}°"
        elif self.drag in ("move", "duplicate"):
            delta = self.end - self.start
            text = f"Δ {delta.x():.1f}   {delta.y():.1f}"
        else:
            if self.drag == "resize" and self.temp:
                r = union_rects(s.bounds for s in self.temp.values())
            elif self.drag == "shape":
                r = self.shape_path().boundingRect()
            else:
                r = qrect(self.start, self.end)
            text = f"{r.width():.1f} × {r.height():.1f}"
        w = q.fontMetrics().horizontalAdvance(text) + 20
        x, y = min(self.width() - w - 5, self.mouse.x() + 13), min(self.height() - 32, self.mouse.y() + 16)
        q.setPen(NO_PEN)
        q.setBrush(QColor(25, 35, 45, 225))
        q.drawRoundedRect(Rect(x, y, w, 27), 5, 5)
        q.setPen(QColor("#f2fbff"))
        q.drawText(Rect(x, y, w, 27), Qt.AlignmentFlag.AlignCenter, text)

    def _draw_selection(self, q):
        selected = self.doc.selection
        tf = self.transform()
        if (
            0 <= self.hover < len(self.doc.items)
            and self.hover not in selected
            and self.tool in ("select", "node")
            and not self.drag
        ):
            q.strokePath(tf.map(self.doc.items[self.hover].path), _pen(HOVER, 1.4))
        if not selected:
            return
        if self.tool not in ("select", "node", "hand", "pick"):
            return
        if self.tool == "node" and self.parts:
            path = self.temp.get(self.node_shape, self.doc.items[self.node_shape]).path
            q.strokePath(tf.map(path), _pen(SELECT, 1.25))
            for k, sub in enumerate(self.parts):
                self._draw_nodes(q, sub.nodes, k)
            if self.hover_node and self.hover_node[0] == "edge":
                pt = self.hover_node[4]
                q.setPen(_pen(SELECT, 1.4))
                q.setBrush(QColor("#f1ffff"))
                q.drawEllipse(self.screen(pt), 3.5, 3.5)
            return
        if len(selected) <= 32:
            for i in selected:
                s = self.temp.get(i, self.doc.items[i])
                if s.visible:
                    q.strokePath(tf.map(s.path), _pen(SELECT, 1.1))
        if self.tool != "select" or self._selected_box() is None:
            return
        box = (
            union_rects(self.temp.get(i, self.doc.items[i]).bounds for i in self.doc.editable)
            if self.temp
            else self._selected_box()
        )
        if self._moving is not None:
            box = box.translated(self._moving_offset)
        r = self.screen_rect(box)
        q.setPen(_pen(SELECT, 1.1))
        q.setBrush(NONE)
        q.drawRect(r)
        if self.drag in ("move", "duplicate", "rotate", "resize"):
            return
        pts = _corners(r)
        q.drawLine(QLineF(pts[1], pts[1] - P(0, 23)))
        q.setBrush(QColor("#ffffff"))
        q.drawEllipse(pts[1] - P(0, 23), 4.3, 4.3)
        for i, pt in enumerate(pts):
            if i in (1, 5) and r.width() < 22 or i in (3, 7) and r.height() < 22:
                continue
            q.drawRect(Rect(pt.x() - 3.5, pt.y() - 3.5, 7, 7))

    def _draw_nodes(self, q, nodes, k, active=False):
        viewport = Rect(self.rect()).adjusted(-100, -100, 100, 100)
        one = len(nodes) < 12
        normal, selected = [], []
        first = None
        for i, node in enumerate(nodes):
            c = self.screen(node.p)
            if not viewport.contains(c):
                continue
            sel = (k, i) in self.nodes or (active and i == len(nodes) - 1)
            if sel or one:
                for pt in (node.incoming, node.outgoing):
                    if pt is None or pt == node.p:
                        continue
                    h = self.screen(pt)
                    q.setPen(_pen(SELECT, 1.1))
                    q.drawLine(QLineF(c, h))
                    q.setBrush(QColor("#ffffff"))
                    q.drawEllipse(h, 3.7, 3.7)
            if active and i == 0:
                first = (c, sel)
                continue
            d = 3.8 if sel else 3.0
            (selected if sel else normal).append(Rect(c.x() - d, c.y() - d, d * 2, d * 2))

        # Submit batches of rectangles in one Qt call. Keep selected nodes
        # visible when the projection of a dense contour overlaps itself.
        for sel, boxes in ((False, normal), (True, selected)):
            if boxes or first and first[1] == sel:
                q.setPen(_pen("#ffffff" if sel else SELECT, 1.35))
                q.setBrush(QColor(SELECT if sel else "#ffffff"))
                if boxes:
                    q.drawRects(boxes)
                if first and first[1] == sel:
                    q.drawEllipse(first[0], 4.5, 4.5)

    def _draw_draft(self, q):
        if self.pen_nodes:
            path = Contour(self.pen_nodes, False).as_path()
            node = self.pen_nodes[-1]
            draft = fresh()
            draft.moveTo(node.p)
            if self.drag != "pen":
                if self.tool == "pen":
                    if node.outgoing is not None:
                        draft.cubicTo(node.outgoing, self.pointer, self.pointer)
                    else:
                        draft.lineTo(self.pointer)
                else:
                    controls = self.cubic_controls
                    if len(controls) == 2:
                        draft.cubicTo(*controls, self.pointer)
                    else:
                        for pt in controls:
                            draft.lineTo(pt)
                        draft.lineTo(self.pointer)
                    ctl = fresh()
                    ctl.moveTo(node.p)
                    for pt in controls:
                        ctl.lineTo(pt)
                    ctl.lineTo(self.pointer)
                    q.strokePath(self.transform().map(ctl), _pen("#ea9240", 1, True))
                    for pt in controls:
                        q.setPen(_pen("#b95a0b", 1.2))
                        q.setBrush(QColor("#fff0c6"))
                        q.drawEllipse(self.screen(pt), 3.6, 3.6)
            q.strokePath(self.transform().map(path), _pen(SELECT, 1.6))
            q.strokePath(self.transform().map(draft), _pen(SELECT, 1.3, True))
            self._draw_nodes(q, self.pen_nodes, 0, True)
            return
        if self.drag == "free":
            path = fresh()
            if self.free_points:
                path.moveTo(self.free_points[0])
                for p in self.free_points[1:]:
                    path.lineTo(p)
        else:
            path = self.shape_path()
        q.save()
        q.setTransform(self.transform())
        q.setOpacity(0.8)
        draw_shapes(q, [self.style_for(path, "草稿", self.tool in ("line", "pencil"))])
        q.restore()
        q.strokePath(self.transform().map(path), _pen(SELECT, 1.0, True))

    def hit(self, point, cycle=False):
        # Filled interiors take priority over near misses at the edge.
        hits = []
        tol = 4.0 / self.zoom
        box = Rect(point.x() - tol, point.y() - tol, 2 * tol, 2 * tol)
        ids = self._candidates(self.doc.items, "drawing", box)
        for i in reversed(ids):
            item = self.doc.items[i]
            if item.visible and not item.locked and item.hit(point, 0.0):
                if not cycle:
                    return i
                hits.append(i)
        if hits:
            for j, i in enumerate(hits):
                if i in self.doc.selection:
                    return hits[(j + 1) % len(hits)]
            return hits[0]
        for i in reversed(ids):
            s = self.doc.items[i]
            if s.visible and not s.locked and s.hit(point, 4.0 / self.zoom):
                return i
        return -1

    def _node_records(self):
        for k, part in enumerate(self.parts):
            count = len(part.nodes)
            for i, a in enumerate(part.nodes):
                b = part.nodes[(i + 1) % count] if part.closed or i + 1 < count else None
                yield k, i, a, b

    @staticmethod
    def _node_extent(node, following):
        # A cubic remains inside the hull of its endpoints and control points.
        points = [node.p, node.incoming, node.outgoing]
        if following is not None:
            points.extend((following.p, following.incoming))
        x, y = zip(*((p.x(), p.y()) for p in points if p is not None))
        return Rect(P(min(x), min(y)), P(max(x), max(y)))

    def _near_nodes(self, pt, radius):
        if self._node_index is None:
            if sum(len(part.nodes) for part in self.parts) < 180:
                self._node_index = False
            else:
                entries = list(self._node_records())
                boxes = (self._node_extent(a, b) for _, _, a, b in entries)
                scene = self.doc.scene
                self._node_index = (entries, Grid(boxes, len(entries), scene.width, scene.height))
        if not self._node_index:
            return None
        entries, grid = self._node_index
        box = Rect(pt.x() - radius, pt.y() - radius, radius * 2, radius * 2)
        return [entries[i] for i in grid.query(box)]

    def node_hit(self, pt, find_edge=True):
        if not self.parts:
            return None
        r = 6.5 / self.zoom
        nearby = self._near_nodes(pt, r)
        best = None
        for k, i, node, _ in self._node_records() if nearby is None else nearby:
            if (k, i) in self.nodes or len(self.parts[k].nodes) < 12:
                for attr in ("incoming", "outgoing"):
                    h = getattr(node, attr)
                    if h is not None:
                        distance = norm(h - pt)
                        if distance <= r:
                            r = distance
                            best = (attr, k, i)
            distance = norm(node.p - pt)
            if distance <= r:
                r = distance
                best = ("anchor", k, i)
        if best is None and find_edge:
            edges = None if nearby is None else (row for row in nearby if row[3] is not None)
            edge = nearest(self.parts, pt, 6 / self.zoom, edges)
            if edge:
                return ("edge", *edge)
        return best

    def handle_hit(self, pt):
        if not self.doc.selection or self.tool != "select" or self._selected_box() is None:
            return None
        rect = self.screen_rect(self._selected_box())
        pts = _corners(rect)
        if norm(pt - (pts[1] - P(0, 23))) <= 8.0:
            return 8
        for i, p in enumerate(pts):
            if i in (1, 5) and rect.width() < 22 or i in (3, 7) and rect.height() < 22:
                continue
            if norm(p - pt) <= 6.7:
                return i
        return None

    def sample(self, pt, vector=False):
        im = self.doc.scene.bitmap
        if not vector and im is not None and (self.trace_context or self.doc.scene.show_bitmap):
            x, y = math.floor(pt.x()), math.floor(pt.y())
            if 0 <= x < im.width() and 0 <= y < im.height():
                return im.pixelColor(x, y).name()
        i = self.hit(pt)
        if i >= 0:
            item = self.doc.items[i]
            return item.fill or item.stroke
        return None

    def snapped(self, p, mods=Qt.KeyboardModifier.NoModifier, allow_guides=True):
        self.guide_x = self.guide_y = None
        if mods & CTRL:
            return p
        if self.snap:
            v = self.grid_size
            return P(round(p.x() / v) * v, round(p.y() / v) * v)
        if not self.guides or not allow_guides:
            return p
        scene = self.doc.scene
        xs = [0.0, scene.width / 2, scene.width]
        ys = [0.0, scene.height / 2, scene.height]
        if len(scene.shapes) < 350 and self.tool != "node":
            for i, s in enumerate(scene.shapes):
                if s.visible and i not in self.doc.selection:
                    r = s.bounds
                    xs.extend((r.left(), r.right(), r.center().x()))
                    ys.extend((r.top(), r.bottom(), r.center().y()))
        x = min(xs, key=lambda v: abs(p.x() - v))
        y = min(ys, key=lambda v: abs(p.y() - v))
        point = P(p)
        if abs(x - p.x()) * self.zoom < 3.5:
            self.guide_x = x
            point.setX(x)
        if abs(y - p.y()) * self.zoom < 3.5:
            self.guide_y = y
            point.setY(y)
        return point

    def shape_path(self):
        a, b = self.start, self.end
        if self.tool in ("polygon", "star"):
            return regular(a, b, self.sides, self.tool == "star")
        path = fresh()
        if self.tool == "line":
            path.moveTo(a)
            path.lineTo(b)
        else:
            r = qrect(a, b)
            if self.tool == "ellipse":
                path.addEllipse(r)
            elif self.radius > 0:
                path.addRoundedRect(r, self.radius, self.radius)
            else:
                path.addRect(r)
        return path

    def style_for(self, path, name, line=False):
        s = self.style
        fill = None if line else s.fill
        stroke = (s.stroke or s.fill or "#151a22") if line else s.stroke
        if not fill and not stroke:
            fill = "#178875"
        return Shape(path, fill, stroke, max(0.05, s.width), s.opacity, name, outside=s.outside)

    def clear_gesture(self):
        self.drag = ""
        self.saved_drag = ""
        self.temp.clear()
        self._stop_moving()
        self.pen_nodes.clear()
        self.cubic_controls.clear()
        self.free_points.clear()
        self._pull_cache.clear()
        self.guide_x = self.guide_y = None
        self.hover_node = None
        self._selection()
        self.gestureChanged.emit()
        self.reset_cursor()
        self.update()

    def finish_path(self, closed=False):
        if len(self.pen_nodes) < 2:
            self.clear_gesture()
            return
        if self.tool == "cubic" and self.cubic_controls and not closed:
            self.message.emit("未完成的控制点已忽略")
        path = Contour(self.pen_nodes, closed).as_path()
        item = self.style_for(path, "贝塞尔曲线" if self.tool == "cubic" else "钢笔路径", not closed)
        self.clear_gesture()
        if not path.isEmpty():
            self.doc.add([item], "绘制路径")

    def undo_point(self):
        if self.cubic_controls:
            self.cubic_controls.pop()
        elif self.pen_nodes:
            self.pen_nodes.pop()
            if self.tool == "cubic" and self.pen_nodes:
                self.pen_nodes[-1].outgoing = None
        else:
            return False
        self.gestureChanged.emit()
        self.update()
        return True

    def _press_pen(self, p, mods):
        if self.pen_nodes:
            first = self.pen_nodes[0].p
            if len(self.pen_nodes) >= 2 and norm(first - p) * self.zoom < 8:
                if self.tool == "cubic" and len(self.cubic_controls) == 2:
                    self.pen_nodes[-1].outgoing, self.pen_nodes[0].incoming = self.cubic_controls
                self.finish_path(True)
                return
            if mods & SHIFT:
                p = constrained(self.pen_nodes[-1].p, p)
        if self.tool == "cubic" and self.pen_nodes:
            if len(self.cubic_controls) < 2:
                self.cubic_controls.append(p)
            else:
                self.pen_nodes[-1].outgoing = self.cubic_controls[0]
                self.pen_nodes.append(Node(p, self.cubic_controls[1]))
                self.cubic_controls = []
        else:
            if not self.pen_nodes:
                self.doc.select()
            self.pen_nodes.append(Node(p))
            if self.tool == "pen":
                self.drag = "pen"
        self.gestureChanged.emit()

    def commit_nodes(self, label="编辑节点", merge="", reselect=None):
        idx = self.node_shape
        if idx is None:
            return
        selected = set(self.nodes if reselect is None else reselect)
        item = self.doc.items[idx]
        path = assembled(self.parts, item.path.fillRule())
        self.temp.clear()
        if path.isEmpty():
            self.doc.delete()
            return
        self.doc.patch({idx: replace(item, path=path)}, label, merge)
        self.nodes = {(k, i) for k, i in selected if k < len(self.parts) and i < len(self.parts[k].nodes)}
        self.nodeChanged.emit()
        self.update()

    def node_action(self, action):
        if not self.parts:
            return
        chosen = set(self.nodes)
        if not chosen and action in ("reverse", "close"):
            chosen = {(k, 0) for k, part in enumerate(self.parts) if part.nodes}
        if not chosen:
            self.message.emit("请先点选一个锚点")
            return
        subs = sorted(set(k for k, _ in chosen))
        if action == "delete":
            for k, i in sorted(chosen, reverse=True):
                del self.parts[k].nodes[i]
            self.parts = [part for part in self.parts if len(part.nodes) >= 2]
            self.nodes.clear()
        elif action in ("reverse", "close"):
            for k in subs:
                part = self.parts[k]
                if action == "reverse":
                    part.reverse()
                else:
                    part.closed = not part.closed
            self.nodes.clear()
        else:
            for k, i in chosen:
                sub = self.parts[k]
                node = sub.nodes[i]
                if action == "smooth":
                    sub.smooth(i)
                elif action == "corner":
                    node.incoming = node.outgoing = None
                elif action in ("line", "curve"):
                    if i < len(sub.nodes) - 1 or sub.closed:
                        sub.curve(i, action == "curve")
        self.commit_nodes(
            {
                "reverse": "反转方向",
                "close": "切换闭合",
                "delete": "删除节点",
                "smooth": "平滑节点",
                "corner": "转为角点",
                "line": "转为直线",
                "curve": "转为曲线",
            }[action]
        )

    def nudge_nodes(self, delta):
        if self.tool != "node" or not self.nodes:
            return False
        for k, i in self.nodes:
            self.parts[k].nodes[i].move(delta)
        self.commit_nodes("微移节点", "node_shift")
        return True

    def _press_node(self, p, mods):
        hit = self.node_hit(p)
        if hit and hit[0] != "edge":
            which, k, i = hit
            if mods & SHIFT and (k, i) in self.nodes and which == "anchor":
                self.nodes.discard((k, i))
                self.nodeChanged.emit()
                return
            if not mods & SHIFT and (k, i) not in self.nodes:
                self.nodes.clear()
            self.nodes.add((k, i))
            self.node_part = k
            self._focus_node = (which, k, i)
            self._node_origin = self.parts[k].nodes[i].p
            self._node_last = P()
            self.drag = "anchor" if which == "anchor" else "handle"
            self.nodeChanged.emit()
        elif hit and hit[0] == "edge":
            self._edge = hit
            self.drag = "edge"
            self.nodes.clear()
            self.nodeChanged.emit()
        else:
            target = self.hit(p)
            if target >= 0 and target != self.node_shape:
                self.doc.select([target])
            elif self.parts:
                self.drag = "marquee_nodes"
                self._old_nodes = set(self.nodes) if mods & SHIFT else set()
                self.nodes = set(self._old_nodes)
                self.nodeChanged.emit()
            else:
                self.doc.select()

    def _press_select(self, p, mods):
        handle = self.handle_hit(self.press)
        if handle is not None:
            self._base_rect = self._selected_box()
            self._handles = _corners(self._base_rect)
            self._handle = handle
            self._rotation = 0.0
            self.drag = "rotate" if handle == 8 else "resize"
            return
        target = self.hit(p, bool(mods & CTRL))
        if target >= 0:
            if mods & SHIFT:
                self.doc.select(self.doc.selection ^ {target})
                if target not in self.doc.selection:
                    return
            elif target not in self.doc.selection:
                self.doc.select([target])
            self.drag = "duplicate" if mods & ALT else "move"
            self._hit_id = target
            self._base_rect = self._selected_box()
        else:
            self._old_selection = self.doc.selection if mods & SHIFT else frozenset()
            self.doc.select(self._old_selection)
            self.drag = "marquee"

    def mousePressEvent(self, e):
        self._stop_zoom()
        self.setFocus()
        self.mouse = e.position()
        self.pointer = self.world(self.mouse)
        mods = e.modifiers()
        if e.button() == MID or (e.button() == LEFT and (self.space or self.tool == "hand")):
            self.saved_drag = self.drag
            self._pan_start = self.mouse
            self._pan_base = P(self.pan)
            self.drag = "pan"
            self.reset_cursor()
            return
        if self.peek:
            return
        if e.button() == RIGHT:
            if self.pen_nodes or self.drag:
                if self.pen_nodes:
                    self.finish_path()
                else:
                    self.clear_gesture()
            elif self.preview is None and not self.trace_context:
                if self.tool == "select":
                    hit = self.hit(self.pointer)
                    if hit >= 0 and hit not in self.doc.selection:
                        self.doc.select([hit])
                elif self.tool == "node":
                    pt = self.node_hit(self.pointer, False)
                    if pt and (pt[1], pt[2]) not in self.nodes:
                        self.nodes = {(pt[1], pt[2])}
                        self.nodeChanged.emit()
                self.context.emit(e.globalPosition().toPoint())
            self.update()
            return
        if e.button() != LEFT or self.drag:
            return
        self.press = self.mouse
        self.start = self.end = self.pointer
        self.dragged = False
        if self._on_divider(self.mouse):
            self.drag = "divider"
            self.reset_cursor()
            return
        if self.tool == "pick":
            color = self.sample(self.pointer, bool(mods & SHIFT))
            if color:
                self.sampled.emit(color, self.pointer)
        elif self.tool == "region":
            if self.doc.scene.bitmap is not None:
                self.drag = "region"
            else:
                self.traceRequest.emit()
        elif self.preview is not None or self.trace_context:
            self.message.emit("预览可直接复制，微调请点右侧「编辑路径」")
        elif self.tool == "select":
            self._press_select(self.pointer, mods)
        elif self.tool == "node":
            self._press_node(self.pointer, mods)
        elif self.tool in ("pen", "cubic"):
            self._press_pen(self.snapped(self.pointer, mods), mods)
        elif self.tool in SHAPES:
            self.drag = "shape"
            self._fixed_start = self.snapped(self.pointer, mods)
            self.start = self.end = self._fixed_start
        elif self.tool == "eraser":
            self.drag = "erase"
            self._erase_whole = bool(mods & ALT)
            self.free_points = [self.pointer]
        elif self.tool == "pull" and mods & SHIFT:
            self.drag = "deburr"
            self.free_points = [self.pointer]
            self._deburr_size = self.brush_diameters["pull"]
        elif self.tool == "pull":
            self._pull_radius = self.brush_diameters["pull"] * 0.5
            try:
                self._pull_cache = sculpt.prepare(self.doc, self.pointer, self._pull_radius)
                if self._pull_cache:
                    self.drag = "pull"
                else:
                    self.message.emit("请将笔刷移到可编辑的轮廓附近")
            except ValueError as error:
                self.message.emit(str(error))
        elif self.tool == "pencil":
            self.drag = "free"
            self.free_points = [self.pointer]
        self.update()

    def _stop_moving(self):
        self._moving = None
        self.cache.pop("moving", None)
        self._indices.pop("moving", None)

    def _update_transform(self, p, mods):
        r = self._base_rect
        if self.drag in ("move", "duplicate"):
            end = p
            delta = end - self.start
            if mods & SHIFT:
                delta = P(delta.x(), 0) if abs(delta.x()) >= abs(delta.y()) else P(0, delta.y())
            if self.snap and not mods & CTRL:
                delta = self.snapped(r.topLeft() + delta, mods) - r.topLeft()
            elif self.guides and not mods & CTRL:
                # Nearest match for either edge or the object's centre.
                dx, dy = None, None
                gx = gy = None
                for src in (r.topLeft(), r.center(), r.bottomRight()):
                    snapped = self.snapped(src + delta, mods)
                    diff = snapped - src - delta
                    if self.guide_x is not None and (dx is None or abs(diff.x()) < abs(dx)):
                        gx, dx = self.guide_x, diff.x()
                    if self.guide_y is not None and (dy is None or abs(diff.y()) < abs(dy)):
                        gy, dy = self.guide_y, diff.y()
                if mods & SHIFT:
                    if delta.x() == 0:
                        dx = gx = None
                    else:
                        dy = gy = None
                self.guide_x, self.guide_y = gx, gy
                delta += P(dx or 0, dy or 0)
            self.end = self.start + delta
            if len(self.doc.selection) >= 96:
                # Translation is exact for the entire selection. Move the
                # composite while dragging and write all geometry on release.
                if self._moving is None:
                    ids = self.doc.editable
                    self._moving = (
                        frozenset(ids),
                        tuple(self.doc.items[i] for i in ids),
                        self.drag == "duplicate",
                    )
                self._moving_offset = delta
                return
            m = Matrix.fromTranslate(delta.x(), delta.y())
        elif self.drag == "rotate":
            a, b = self.start - r.center(), p - r.center()
            angle = math.degrees(math.atan2(b.y(), b.x()) - math.atan2(a.y(), a.x()))
            if mods & SHIFT:
                angle = round(angle / 15) * 15
            self._rotation = (angle + 180) % 360 - 180
            m = around(r.center(), rotation=angle)
        else:
            idx = self._handle
            anchor = r.center() if mods & ALT else self._handles[(idx + 4) % 8]
            d = self._handles[idx] - anchor
            b = self.snapped(p, mods) - anchor
            sx = b.x() / d.x() if abs(d.x()) > 1e-7 else 1.0
            sy = b.y() / d.y() if abs(d.y()) > 1e-7 else 1.0
            if mods & SHIFT:
                k = abs(sy) if idx in (1, 5) else abs(sx) if idx in (3, 7) else max(abs(sx), abs(sy))
                sx, sy = math.copysign(k, sx), math.copysign(k, sy)
            if min(abs(sx), abs(sy)) < 0.0001:
                return
            m = around(anchor, sx, sy)
        self.temp = {i: self.doc.items[i].transform(m) for i in self.doc.editable}

    def _move_node(self, p, mods):
        self._node_index = None
        if self.drag == "edge":
            _, k, i, t, _ = self._edge
            part = self.parts[k]
            # Bend a straight segment without adding an unnecessary vertex.
            a, b = part.nodes[i], part.nodes[(i + 1) % len(part.nodes)]
            if not hasattr(self, "_bend_controls") or self._bend_controls is None:
                self._bend_controls = (
                    a.outgoing if a.outgoing is not None else mix(a.p, b.p, 1 / 3),
                    b.incoming if b.incoming is not None else mix(a.p, b.p, 2 / 3),
                )
            delta = (p - self.start) / max(0.32, 3 * t * (1 - t))
            a.outgoing, b.incoming = (ctrl + delta for ctrl in self._bend_controls)
            self.nodes = {(k, i), (k, (i + 1) % len(part.nodes))}
        else:
            which, k, i = self._focus_node
            node = self.parts[k].nodes[i]
            if self.drag == "anchor":
                pos = self._node_origin + p - self.start
                target = self.snapped(pos, mods) if self.snap else pos
                if mods & SHIFT:
                    target = constrained(self._node_origin, target)
                delta = target - self._node_origin
                for a, b in self.nodes:
                    self.parts[a].nodes[b].move(delta - self._node_last)
                self._node_last = delta
            else:
                target = constrained(node.p, p) if mods & SHIFT else p
                node.set_handle(which, target, not bool(mods & ALT), bool(mods & CTRL))
        idx = self.node_shape
        s = self.doc.items[idx]
        self.temp = {idx: replace(s, path=assembled(self.parts, s.path.fillRule()))}

    def _hover(self):
        self.hover, self.hover_node = -1, None
        if self.space:
            self.reset_cursor()
            return
        if self._on_divider(self.mouse):
            self._cursor_shape(Qt.CursorShape.SplitHCursor)
            return
        if not self.trace_context:
            if self.tool == "node":
                self.hover_node = self.node_hit(self.pointer)
                if not self.hover_node:
                    self.hover = self.hit(self.pointer)
            if self.tool == "select":
                handle = self.handle_hit(self.mouse)
                if handle is not None:
                    cursors = [
                        Qt.CursorShape.SizeFDiagCursor,
                        Qt.CursorShape.SizeVerCursor,
                        Qt.CursorShape.SizeBDiagCursor,
                        Qt.CursorShape.SizeHorCursor,
                    ]
                    self._cursor_shape(cursors[handle % 4] if handle != 8 else Qt.CursorShape.CrossCursor)
                    return
                self.hover = self.hit(self.pointer)
                if self.hover >= 0 and self.hover in self.doc.selection:
                    self._cursor_shape(Qt.CursorShape.SizeAllCursor)
                    return
        self.reset_cursor()

    def _paint_hover_change(self, previous, previous_node):
        if self.hover_node != previous_node:
            self.update()
        elif self.hover != previous:
            for i in (previous, self.hover):
                if 0 <= i < len(self.doc.items) and i not in self.doc.selection:
                    box = self.screen_rect(self.doc.items[i].bounds).adjusted(-4, -4, 4, 4)
                    if box.intersects(Rect(self.rect())):
                        self.update(box.intersected(Rect(self.rect())).toAlignedRect())

    def _move(self, pos, mods):
        self.mouse = pos
        p = self.world(pos)
        self.pointer = p
        self.positionChanged.emit(p)
        if norm(self.press - pos) >= 2.25:
            self.dragged = True
        if self.drag == "pan":
            self.pan = self._pan_base + self.mouse - self._pan_start
            self.fit_mode = False
        elif self.drag == "divider":
            b = self.board()
            left, right = max(0.0, b.left()), min(float(self.width()), b.right())
            self.divider = min(0.98, max(0.02, (pos.x() - left) / max(1, right - left)))
        elif self.drag == "shape":
            start = self._fixed_start
            end = self.snapped(p, mods)
            if mods & SHIFT:
                if self.tool in ("line", "polygon", "star"):
                    end = constrained(start, end)
                else:
                    d = end - start
                    length = max(abs(d.x()), abs(d.y()))
                    end = start + P(math.copysign(length, d.x()), math.copysign(length, d.y()))
            self.start = start * 2 - end if (mods & ALT and self.tool not in ("polygon", "star")) else start
            self.end = end
        elif self.drag == "pull" and self.dragged:
            self.temp = sculpt.pull(self._pull_cache, self.start, self._pull_radius, p - self.start)
        elif self.drag in ("free", "erase", "deburr"):
            if norm(self.free_points[-1] - p) * self.zoom >= 1.35:
                self.free_points.append(p)
        elif self.drag == "pen" and self.pen_nodes and self.dragged:
            node = self.pen_nodes[-1]
            target = constrained(node.p, p) if mods & SHIFT else p
            node.outgoing = target
            if not mods & ALT:
                node.incoming = node.p * 2 - target
        elif self.drag in ("anchor", "handle", "edge") and self.dragged and self.node_shape is not None:
            self._move_node(p, mods)
        elif self.drag in ("move", "duplicate", "rotate", "resize") and self.dragged:
            self._update_transform(p, mods)
        elif self.drag == "region":
            self.end = p
        elif not self.drag:
            old, previous_node = self.hover, self.hover_node
            self._hover()
            if not self.pen_nodes and self.tool not in ("pick", "pull", "eraser"):
                self._paint_hover_change(old, previous_node)
                return
            if self.pen_nodes:
                self.pointer = self.snapped(p, mods)
                if mods & SHIFT:
                    self.pointer = constrained(self.pen_nodes[-1].p, self.pointer)
        self.update()

    def mouseMoveEvent(self, e):
        self._move(e.position(), e.modifiers())

    def mouseReleaseEvent(self, e):
        if e.button() not in (LEFT, MID):
            return
        if self.drag == "pan":
            self.drag = self.saved_drag
            self.saved_drag = ""
            self.reset_cursor()
            self.update()
            return
        if e.button() != LEFT or not self.drag:
            return
        self._move(e.position(), e.modifiers())
        drag, self.drag = self.drag, ""
        self.guide_x = self.guide_y = None
        if drag in ("move", "duplicate", "resize", "rotate"):
            changed, self.temp = self.temp, {}
            if self._moving is not None:
                changed = {i: self.doc.items[i].moved(self._moving_offset) for i in sorted(self._moving[0])}
                self._stop_moving()
            if changed and self.dragged:
                if drag == "duplicate":
                    self.doc.add([replace(s, group="", before_solo=None) for s in changed.values()], "拖动复制")
                else:
                    self.doc.patch(changed, {"move": "移动", "resize": "缩放", "rotate": "旋转"}[drag])
            elif drag == "move" and not e.modifiers() & SHIFT:
                self.doc.select([self._hit_id])
        elif drag == "marquee":
            box = qrect(self.start, self.pointer)
            chosen = set(self._old_selection)
            if self.dragged:
                for i in self._candidates(self.doc.items, "drawing", box):
                    s = self.doc.items[i]
                    if (
                        s.visible
                        and not s.locked
                        and box.intersects(s.extents())
                        and (box.contains(s.bounds) or s.path.intersects(box))
                    ):
                        chosen.add(i)
            self.doc.select(chosen)
        elif drag == "marquee_nodes":
            box = qrect(self.start, self.pointer)
            if self.dragged:
                self.nodes = self._old_nodes | {
                    (k, i)
                    for k, part in enumerate(self.parts)
                    for i, node in enumerate(part.nodes)
                    if box.contains(node.p)
                }
            self.nodeChanged.emit()
        elif drag in ("anchor", "handle", "edge"):
            self._bend_controls = None
            if self.dragged and self.temp:
                self.commit_nodes()
        elif drag == "shape":
            path = self.shape_path()
            if (
                self.dragged
                and not path.isEmpty()
                and (self.tool == "line" or not path.boundingRect().isEmpty())
            ):
                name = TOOLS[self.tool][0]
                self.doc.add([self.style_for(path, name, self.tool == "line")], "绘制" + name)
        elif drag == "pull":
            updates, self.temp = self.temp, {}
            self._pull_cache.clear()
            if self.dragged and updates:
                self.doc.patch(updates, "推拉轮廓")
        elif drag == "deburr":
            try:
                count = sculpt.deburr(self.doc, self.free_points, self._deburr_size)
                if not count:
                    self.message.emit("请刷过至少三个连续锚点，或用 ] 加大笔刷。")
                else:
                    self.message.emit(f"已为 {count} 个对象局部去毛边，可用 Ctrl+Z 撤销")
            except (ValueError, OverflowError) as error:
                self.message.emit(str(error))
            finally:
                self.free_points = []
        elif drag == "erase":
            try:
                count = sculpt.erase(
                    self.doc, self.free_points, self.brush_diameters["eraser"], self._erase_whole
                )
                if not count:
                    self.message.emit("笔刷内没有可擦除对象。选中时只影响选区。")
            except (ValueError, OverflowError) as error:
                self.message.emit(str(error))
            finally:
                self.free_points = []
        elif drag == "free":
            if len(self.free_points) >= 2:
                closed = (
                    len(self.free_points) > 5
                    and norm(self.free_points[-1] - self.free_points[0]) * self.zoom < 8.0
                )
                pts = self.free_points
                if closed:
                    pts[-1] = pts[0]
                path = from_polyline(
                    pts, (0.25 + self.smoothing * 0.022) / self.zoom, self.smoothing * 0.014, closed, 76.0
                )
                if not path.isEmpty():
                    self.doc.add([self.style_for(path, "铅笔", not closed)], "铅笔绘制")
            self.free_points = []
        elif drag == "region" and self.dragged:
            im = self.doc.scene.bitmap
            if im is not None:
                rect = qrect(self.start, self.end).toAlignedRect().intersected(im.rect())
                if rect.width() >= 2 and rect.height() >= 2:
                    self.regionSet.emit((rect.x(), rect.y(), rect.width(), rect.height()))
        self.reset_cursor()
        self.update()

    def mouseDoubleClickEvent(self, e):
        if e.button() != LEFT or self.peek:
            return
        if self._on_divider(e.position()):
            self.divider = 0.5
            self.update()
            return
        p = self.world(e.position())
        if self.tool == "hand":
            self.fit()
        elif self.tool == "region":
            self.regionSet.emit(None)
        elif self.preview is not None or self.trace_context:
            if self._can_slide():
                self.divider = 0.5
                self.update()
        elif self.tool in ("pen", "cubic"):
            self.finish_path()
        elif self.tool == "select":
            hit = self.hit(p)
            if hit >= 0:
                self.doc.select([hit])
                self.switch("node")
        elif self.tool == "node":
            hit = self.node_hit(p)
            if not hit:
                return
            kind, k, i, *rest = hit
            if kind == "edge":
                index = self.parts[k].split(i, rest[0])
                self.commit_nodes("插入锚点", reselect={(k, index)})
            elif kind == "anchor":
                node = self.parts[k].nodes[i]
                self.nodes = {(k, i)}
                self.node_action(
                    "corner" if node.incoming is not None or node.outgoing is not None else "smooth"
                )

    def keyPressEvent(self, e):
        code = e.key()
        if code == Qt.Key.Key_Q and not e.modifiers() and self.doc.scene.bitmap is not None:
            if not e.isAutoRepeat() and not self.drag:
                self.peek = True
                self.update()
                self.gestureChanged.emit()
        elif (
            self.tool in self.brush_diameters
            and not e.modifiers()
            and code in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight)
        ):
            value = self.brush_diameters[self.tool] * (1.25 if code == Qt.Key.Key_BracketRight else 0.8)
            self.brush_diameters[self.tool] = round(max(0.5, min(5000.0, value)), 1)
            self.styleChanged.emit()
            self.update()
        elif code == Qt.Key.Key_Space:
            self.space = True
            self.reset_cursor()
        elif code == Qt.Key.Key_Escape:
            self.escape()
        elif code in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and self.pen_nodes:
            self.finish_path(bool(e.modifiers() & SHIFT))
        elif code in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_active()
        elif code in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            if self.tool in ("polygon", "star") and code in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self.sides = max(3, min(64, self.sides + (1 if code == Qt.Key.Key_Up else -1)))
                self.styleChanged.emit()
                self.update()
                return
            if self.trace_context:
                return
            step = 10 if e.modifiers() & SHIFT else 0.1 if e.modifiers() & ALT else 1
            dx = int(code == Qt.Key.Key_Right) - int(code == Qt.Key.Key_Left)
            dy = int(code == Qt.Key.Key_Down) - int(code == Qt.Key.Key_Up)
            if not self.nudge_nodes(P(dx * step, dy * step)):
                self.doc.nudge(dx * step, dy * step)
        else:
            super().keyPressEvent(e)
            return
        e.accept()

    def delete_active(self):
        if self.trace_context:
            if self.tool == "region":
                self.regionSet.emit(None)
            return
        if self.pen_nodes:
            self.undo_point()
        elif self.tool == "node" and self.nodes:
            self.node_action("delete")
        else:
            self.doc.delete()

    def escape(self):
        if self.drag or self.pen_nodes:
            self.clear_gesture()
        elif self.nodes:
            self.nodes.clear()
            self.nodeChanged.emit()
        elif self.tool != "select":
            self.switch("select")
        else:
            self.doc.select()
        self.update()

    def _end_peek(self):
        if self.peek:
            self.peek = False
            self.update()
            self.gestureChanged.emit()

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Q and not e.isAutoRepeat():
            self._end_peek()
        elif e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self.space = False
            self.reset_cursor()
        else:
            super().keyReleaseEvent(e)

    def focusOutEvent(self, e):
        self._end_peek()
        self.space = False
        self.reset_cursor()
        super().focusOutEvent(e)

    def leaveEvent(self, e):
        self.hover = -1
        self.hover_node = None
        self.update()
        super().leaveEvent(e)
