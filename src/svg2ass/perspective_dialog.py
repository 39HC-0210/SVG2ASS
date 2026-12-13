"""A compact, direct-manipulation projection tool for screen graphics."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QDialog, QSizePolicy, QWidget

from .budget import counts
from .geometry import Matrix, P, Rect, mix, norm, union_rects
from .icons import ACCENT
from .perspective import corners, project_objects, projection
from .storage import draw_shapes, rasterize
from .widgets import Combo, Slider, btn, check, label, row, separator, spin, vbox


class Plane(QWidget):
    changed = Signal()
    activeChanged = Signal()

    def __init__(self, scene, objects, bounds):
        super().__init__()
        self.setMinimumSize(515, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("四角透视预览")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.scene = scene
        self.bounds = bounds
        self.objects = objects
        self.base = corners(bounds)
        self.points = [P(p) for p in self.base]
        self.focus_point = 0
        self.grid = True
        self.show_reference = scene.bitmap is not None
        self.opacity = 0.9
        self.show_context = True
        self.compare = False
        self.scale = 1.0
        self.offset = P()
        self.drag = None
        self.output = None
        self.initial = True
        self.transform = Matrix()
        ratio = min(1840 / max(0.001, bounds.width()), 1250 / max(0.001, bounds.height()))
        self.composite = rasterize(objects.values(), bounds.width(), bounds.height(), bounds.topLeft(), ratio)

    def box(self):
        return QPolygonF(self.points).boundingRect()

    def fit(self, board=False):
        box = self.scene.artboard().united(self.box()) if board else self.box()
        self.scale = max(
            0.0001,
            min(
                (self.width() - 91) / max(0.001, box.width()),
                (self.height() - 82) / max(0.001, box.height()),
                256.0,
            ),
        )
        self.offset = P(self.width() / 2, self.height() / 2) - box.center() * self.scale
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.initial:
            self.fit()
            self.initial = False

    def resizeEvent(self, event):
        if not self.initial and event.oldSize().isValid():
            self.offset += P(
                (self.width() - event.oldSize().width()) / 2, (self.height() - event.oldSize().height()) / 2
            )
        super().resizeEvent(event)

    def map_point(self, p):
        return self.offset + p * self.scale

    def paintEvent(self, event):
        q = QPainter(self)
        try:
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 2)
            q.fillRect(self.rect(), QColor("#151515"))
            q.save()
            q.translate(self.offset)
            q.scale(self.scale, self.scale)
            scene = self.scene
            q.fillRect(scene.artboard(), QColor(scene.paper or "#303944"))
            if self.show_reference and scene.bitmap is not None:
                q.setOpacity(self.opacity)
                q.drawImage(P(), scene.bitmap)
                q.setOpacity(1.0)
            if self.compare:
                draw_shapes(q, scene.shapes if self.show_context else self.objects.values())
            elif self.output is not None:
                art = []
                for i, s in enumerate(scene.shapes):
                    if i in self.output:
                        art.extend(self.output[i])
                    elif self.show_context:
                        art.append(s)
                draw_shapes(q, art)
            else:
                if self.show_context:
                    draw_shapes(q, scene.shapes, exclude=set(self.objects))
                q.setTransform(self.transform * q.transform())
                q.drawImage(self.bounds, self.composite)
            q.restore()
            if self.compare:
                return
            screen = [self.map_point(p) for p in self.points]
            if self.grid:
                q.setPen(QPen(QColor("#8f50d5bd"), 1.0, Qt.PenStyle.DashLine))

                def point(i, j, t):
                    return self.map_point(self.transform.map(mix(self.base[i], self.base[j], t)))

                for t in (1 / 3, 2 / 3):
                    q.drawLine(point(0, 1, t), point(3, 2, t))
                    q.drawLine(point(0, 3, t), point(1, 2, t))
            q.setPen(QPen(QColor("#bb11222a"), 3.0))
            q.drawPolygon(QPolygonF(screen))
            q.setPen(QPen(QColor(ACCENT), 1.4))
            q.drawPolygon(QPolygonF(screen))
            for i, p in enumerate(screen):
                active = i == self.focus_point
                q.setPen(QPen(QColor("#262626" if active else ACCENT), 1.8))
                q.setBrush(QColor(ACCENT if active else "#252525"))
                q.drawEllipse(p, 10.0, 10.0)
                q.setPen(QColor("#272727" if active else "#ffba94"))
                q.drawText(Rect(p.x() - 10, p.y() - 10, 20, 20), Qt.AlignmentFlag.AlignCenter, "ABCD"[i])
        finally:
            q.end()

    def change(self, points):
        m = projection(self.bounds, points)
        self.transform = m
        self.points = points
        self.output = None
        self.changed.emit()
        self.update()

    def choose(self, index):
        self.focus_point = index
        self.activeChanged.emit()
        self.update()

    def handle(self, pos):
        distance = [norm(self.map_point(p) - pos) for p in self.points]
        return distance.index(min(distance)) if min(distance) <= 16 else -1

    def inside(self, pos):
        return QPolygonF(self.points).containsPoint((pos - self.offset) / self.scale, Qt.FillRule.WindingFill)

    def mousePressEvent(self, event):
        self.setFocus()
        pos = event.position()
        if event.button() == Qt.MouseButton.MiddleButton:
            self.drag = "pan"
        elif event.button() == Qt.MouseButton.LeftButton:
            index = self.handle(pos)
            if index >= 0:
                self.choose(index)
                self.drag = "corner"
            else:
                self.drag = "all" if self.inside(pos) else "pan"
        else:
            return
        self.begin = pos
        self.anchor = self.offset
        self.start = self.points[:]
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self.drag:
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if self.handle(pos) >= 0
                else Qt.CursorShape.SizeAllCursor
                if self.inside(pos)
                else Qt.CursorShape.OpenHandCursor
            )
            return
        delta = pos - self.begin
        if self.drag == "pan":
            self.offset = self.anchor + delta
            self.update()
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            delta = P(delta.x(), 0) if abs(delta.x()) >= abs(delta.y()) else P(0, delta.y())
        try:
            self.change(
                [
                    p + delta / self.scale if self.drag == "all" or self.focus_point == i else p
                    for i, p in enumerate(self.start)
                ]
            )
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        except ValueError:
            self.setCursor(Qt.CursorShape.ForbiddenCursor)

    def mouseReleaseEvent(self, event):
        if self.drag:
            self.mouseMoveEvent(event)
            self.drag = None
            self.unsetCursor()

    def wheelEvent(self, event):
        pos = event.position()
        before = self.scale
        self.scale = max(0.0001, min(256.0, before * (1.17 ** (event.angleDelta().y() / 120.0))))
        self.offset = pos - (pos - self.offset) * (self.scale / before)
        self.update()
        event.accept()

    def keyPressEvent(self, event):
        k = Qt.Key
        key = event.key()
        directions = {k.Key_Left: P(-1, 0), k.Key_Right: P(1, 0), k.Key_Up: P(0, -1), k.Key_Down: P(0, 1)}
        if key == k.Key_Space:
            self.compare = True
            self.update()
        elif key in directions:
            step = (
                10.0
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                else (0.1 if event.modifiers() & Qt.KeyboardModifier.AltModifier else 1.0)
            )
            new = self.points[:]
            new[self.focus_point] = self.points[self.focus_point] + directions[key] * step
            try:
                self.change(new)
            except ValueError:
                pass
        elif key in (k.Key_A, k.Key_B, k.Key_C, k.Key_D):
            self.choose(key - k.Key_A)
        else:
            return super().keyPressEvent(event)
        event.accept()

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.compare = False
            self.update()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.compare = False
        self.update()
        super().focusOutEvent(event)


class PerspectiveDialog(QDialog):
    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setWindowTitle("四角透视  ·  SVG2ASS")
        self.resize(880, 660)
        self.scene = doc.scene
        self.objects = {i: doc.items[i] for i in doc.editable}
        self.bounds = union_rects(s.extents() for s in self.objects.values())
        if self.bounds.width() < 1e-5 or self.bounds.height() < 1e-5 or not self.objects:
            raise ValueError("请先选择有宽度和高度的矢量图形")
        self.output = None
        lay = vbox(self, 11, 18)
        self.info = label("", "tiny")
        self.view = Plane(self.scene, self.objects, self.bounds)
        lay.addWidget(
            row(
                label("四角透视", "title"),
                None,
                self.info,
                10,
                btn("适应选区", self.view.fit, h=28),
                btn("整张画板", lambda: self.view.fit(True), h=28),
            )
        )
        lay.addWidget(self.view, 1)
        self.corner = Combo([("A　左上", 0), ("B　右上", 1), ("C　右下", 2), ("D　左下", 3)], h=30)
        self.corner.setFixedWidth(105)
        self.x = spin(-10000000, 10000000, 0, 2, prefix="X   ")
        self.y = spin(-10000000, 10000000, 0, 2, prefix="Y   ")
        self.corner.activated.connect(self.view.choose)
        for field in (self.x, self.y):
            field.setKeyboardTracking(False)
            field.valueChanged.connect(self.set_position)
        self.view.changed.connect(self.schedule)
        self.view.activeChanged.connect(self.refresh_corner)
        lay.addWidget(row(self.corner, (self.x, 1), (self.y, 1), btn("重置四角", self.reset, h=30)))
        self.grid = check("参考线", self.toggle, True)
        self.context = check("显示其他对象", self.toggle, True)
        self.reference = check("参考图", self.toggle, self.scene.bitmap is not None)
        self.strength = Slider(Qt.Orientation.Horizontal)
        self.strength.setRange(0, 100)
        self.strength.setValue(90)
        self.strength.setFixedWidth(76)
        self.strength.valueChanged.connect(self.toggle)
        for w in (self.reference, self.strength):
            w.setVisible(self.scene.bitmap is not None)
        self.stroke = check("描边随透视变形", self.schedule, False)
        self.stroke.setToolTip("开启后把描边转为可编辑的轮廓。关闭可保留原线宽和 ASS 外描边。")
        self.stroke.setVisible(any(s.stroke for s in self.objects.values()))
        lay.addWidget(row(self.grid, self.context, self.reference, self.strength, None, self.stroke))
        lay.addWidget(
            label(
                "拖动角点或内部图形，Shift 约束方向。滚轮缩放，中键平移，方向键微调，按住空格查看变形前。",
                "tiny",
                True,
            )
        )
        lay.addWidget(separator())
        self.confirm = btn("应用透视", self.accept, role="primary", h=34)
        self.confirm.setDefault(True)
        self.note = label("", "tiny", True)
        lay.addWidget(row((self.note, 1), btn("取消", self.reject, role="flat"), self.confirm))
        self.delay = QTimer(self, interval=100, singleShot=True)
        self.delay.timeout.connect(self.rebuild)
        self.refresh_corner()
        self.rebuild()
        self.view.setFocus()

    def refresh_corner(self):
        index = self.view.focus_point
        p = self.view.points[index]
        self.corner.choose(index)
        with QSignalBlocker(self.x), QSignalBlocker(self.y):
            self.x.setValue(p.x())
            self.y.setValue(p.y())

    def set_position(self, *args):
        points = self.view.points[:]
        i = self.view.focus_point
        previous = points[i]
        points[i] = P(
            self.x.value() if self.sender() is self.x else previous.x(),
            self.y.value() if self.sender() is self.y else previous.y(),
        )
        try:
            self.view.change(points)
        except ValueError as e:
            self.refresh_corner()
            self.note.setText(str(e))

    def toggle(self, *args):
        self.view.grid = self.grid.isChecked()
        self.view.show_context = self.context.isChecked()
        self.view.show_reference = self.reference.isChecked()
        self.view.opacity = self.strength.value() / 100
        self.strength.setEnabled(self.view.show_reference)
        self.view.update()

    def reset(self):
        self.stroke.setChecked(False)
        self.view.change([P(p) for p in self.view.base])
        self.view.fit()
        self.view.setFocus()

    def schedule(self, *args):
        self.refresh_corner()
        self.note.setText("正在更新矢量路径…")
        self.confirm.setEnabled(True)
        self.delay.start()

    def rebuild(self):
        self.delay.stop()
        try:
            self.output = project_objects(self.objects, self.bounds, self.view.points, self.stroke.isChecked())
            objects = [v for group in self.output.values() for v in group]
            n, m, _ = counts(objects)
            if n + len(self.scene.shapes) - len(self.objects) > 80000:
                raise ValueError("转换后的对象过多，请缩小选区")
            self.view.output = self.output
            self.view.update()
            self.info.setText(f"{n:,} 面  /  {m:,} 锚点")
            self.note.setText("应用后仍可编辑锚点。选中图形将在原图层位置更新。")
            self.confirm.setEnabled(self.view.points != self.view.base or self.stroke.isChecked())
        except (ValueError, RuntimeError, OverflowError) as e:
            self.output = None
            self.confirm.setEnabled(False)
            self.note.setText(str(e))

    def accept(self):
        if self.delay.isActive():
            self.rebuild()
        if self.output and self.confirm.isEnabled():
            super().accept()
