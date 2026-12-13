"""Live, draggable ASS placement preview. No permanent edits to artwork."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QSizePolicy, QWidget

from .geometry import P, Rect, union_rects
from .placement import Placement
from .storage import MAX_PIXELS, RASTER, rasterize, read_image
from .widgets import Combo, Slider, btn, check, label, row, separator, spin, tool, vbox


class OutputFrame(QWidget):
    moved = Signal(float, float)
    wheel = Signal(float, float, float)

    def __init__(self, items, bounds):
        super().__init__()
        self.setMinimumSize(390, 174)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName("字幕画面预览，拖动定位，滚轮缩放")
        self.setToolTip("拖动图形定位，滚轮缩放。单击后可按方向键微调，按住空格查看底图。")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.backdrop = None
        self.strength = 0.85
        self.peek = False
        self.bounds = bounds
        self.start = None
        self.layout_data = None
        self.surface = Rect()
        self.ratio = 1.0
        self.origin = P()
        self.thumb = QImage()
        if items and not bounds.isEmpty():
            scale = min(1350 / max(0.01, bounds.width()), 820 / max(0.01, bounds.height()))
            self.thumb = rasterize(items, bounds.width(), bounds.height(), bounds.topLeft(), scale)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#161616"))
        spec = self.layout_data
        if not spec:
            painter.end()
            return
        ratio = min((self.width() - 18) / spec.width, (self.height() - 16) / spec.height)
        self.ratio = max(0.000001, ratio)
        w, h = spec.width * ratio, spec.height * ratio
        frame = Rect((self.width() - w) * 0.5, (self.height() - h) * 0.5, w, h)
        self.surface = frame
        painter.fillRect(frame, QColor("#303844"))
        if self.backdrop is not None:
            painter.setOpacity(1.0 if self.peek else self.strength)
            painter.drawImage(frame, self.backdrop[0])
            painter.setOpacity(1.0)
        if not self.peek:
            guide = "#60d6f3ff" if self.backdrop is not None else "#4e4e4e"
            painter.setPen(QPen(QColor(guide), 1, Qt.PenStyle.DashLine))
            for x in (0.33333, 0.66667):
                painter.drawLine(frame.topLeft() + P(w * x, 0), frame.bottomLeft() + P(w * x, 0))
                painter.drawLine(frame.topLeft() + P(0, h * x), frame.topRight() + P(0, h * x))
        painter.setClipRect(frame)
        r = spec.matrix(self.origin).mapRect(self.bounds)
        target = Rect(
            frame.x() + r.x() * ratio, frame.y() + r.y() * ratio, r.width() * ratio, r.height() * ratio
        )
        if self.peek:
            pass
        elif not self.thumb.isNull():
            painter.drawImage(target, self.thumb)
            painter.setPen(QPen(QColor("#bc6fe4c6"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(target)
        else:
            painter.setPen(QColor("#bababa"))
            painter.drawText(frame, Qt.AlignmentFlag.AlignCenter, "当前没有可预览的图形")
        painter.setClipping(False)
        painter.setPen(QPen(QColor("#707070"), 1))
        painter.drawRect(frame)
        painter.end()

    def keyPressEvent(self, event):
        keys = Qt.Key
        vectors = {keys.Key_Left: (-1, 0), keys.Key_Right: (1, 0), keys.Key_Up: (0, -1), keys.Key_Down: (0, 1)}
        if event.key() == keys.Key_Space:
            self.peek = True
            self.update()
            event.accept()
        elif event.key() in vectors and self.layout_data:
            dx, dy = vectors[event.key()]
            distance = (
                10.0
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                else (0.1 if event.modifiers() & Qt.KeyboardModifier.AltModifier else 1.0)
            )
            self.moved.emit(self.layout_data.x + distance * dx, self.layout_data.y + distance * dy)
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self.peek = False
                self.update()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.peek = False
        self.update()
        super().focusOutEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.layout_data is not None:
            self.start = event.position()
            self.initial = self.layout_data.point
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.start is not None:
            offset = self.initial + (event.position() - self.start) / self.ratio
            self.moved.emit(round(offset.x(), 1), round(offset.y(), 1))

    def mouseReleaseEvent(self, event):
        if self.start is not None:
            self.mouseMoveEvent(event)
            self.start = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, event):
        if event.angleDelta().y():
            p = (event.position() - self.surface.topLeft()) / self.ratio
            self.wheel.emit(p.x(), p.y(), 1.12 if event.angleDelta().y() > 0 else 1 / 1.12)
            event.accept()


class PlacementDialog(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.setWindowTitle("字幕定位  ·  SVG2ASS")
        self.setMinimumWidth(550)
        self.setAcceptDrops(True)
        self.resize(668, 676)
        self.panel = panel
        self.items = panel.current_items()
        self.bounds = union_rects(i.extents() for i in self.items)
        board = panel.doc.scene.artboard()
        self.default = Placement(round(board.width()), round(board.height()))
        data = panel.placement or self.default
        self.result_data = panel.placement
        self.origin = panel.origin.isChecked()
        self.loading = True
        lay = vbox(self, 10, 18)
        self.info = label("", "tiny")
        lay.addWidget(row(label("字幕定位", "title"), None, self.info))
        self.preview = OutputFrame(self.items, self.bounds)
        lay.addWidget(self.preview, 1)
        self.detail = label("", "tiny", True)
        lay.addWidget(self.detail)
        self.strength = Slider(Qt.Orientation.Horizontal)
        self.strength.setRange(0, 100)
        self.strength.setValue(85)
        self.strength.setAccessibleName("定位底图不透明度")
        self.strength.setToolTip("调节定位底图的不透明度，不影响导出")
        self.strength.setMaximumWidth(112)
        self.strength.valueChanged.connect(self.set_strength)
        self.original = btn("参考图", self.use_original, h=28, tip="使用当前工程的参考位图")
        self.original.setVisible(panel.doc.scene.bitmap is not None)
        self.match = btn("截图尺寸", self.match_image, role="flat", h=28)
        self.clear = tool("close", "清除定位底图", self.clear_background, 26)
        lay.addWidget(
            row(
                label("底图", "muted"),
                btn("打开截图", self.open_image, "image", h=28),
                btn("粘贴", self.paste_image, h=28),
                self.original,
                None,
                self.match,
                self.strength,
                self.clear,
                gap=5,
            )
        )
        self.preview.backdrop = getattr(panel, "reference_frame", None)
        self.strength.setValue(getattr(panel, "reference_strength", 85))
        self.set_strength(self.strength.value())
        self.show_controls()
        self.sizes = Combo(
            [
                ("画板", (self.default.width, self.default.height)),
                ("1080p", (1920, 1080)),
                ("720p", (1280, 720)),
                ("2160p", (3840, 2160)),
                ("1440p", (2560, 1440)),
                ("竖屏", (1080, 1920)),
                ("自定义", None),
            ]
        )
        self.sizes.setFixedWidth(98)
        self.w = spin(1, 100000, data.width, prefix="W  ")
        self.h = spin(1, 100000, data.height, prefix="H  ")
        self.x = spin(-100000, 100000, data.x, 2, prefix="X  ")
        self.y = spin(-100000, 100000, data.y, 2, prefix="Y  ")
        self.scale = spin(0.01, 10000, data.percent, 2, suffix=" %", width=108)
        self.relative = check("以内容左上角为原点", value=self.origin)
        self.tip = label(
            "拖动定位，滚轮缩放，单击预览后按住空格对比。底图仅供定位，不写入工程或导出文件。", "tiny", True
        )
        lay.addWidget(row(label("PlayRes", "muted"), (self.w, 1), (self.h, 1), self.sizes))
        lay.addWidget(row(label("位　置", "muted"), (self.x, 1), (self.y, 1), self.scale))
        lay.addWidget(
            row(
                self.relative,
                None,
                btn("原位", self.reset, h=28),
                btn("居中", self.center, h=28),
                btn("适配", self.fit, h=28),
            )
        )
        lay.addWidget(self.tip)
        lay.addWidget(separator())
        self.confirm = btn("应用定位", self.accept, role="primary", h=33)
        self.confirm.setDefault(True)
        lay.addWidget(
            row(
                btn("取消定位", self.remove, role="flat"),
                None,
                btn("返回", self.reject, role="flat"),
                self.confirm,
            )
        )
        for s in (self.w, self.h, self.x, self.y, self.scale):
            s.valueChanged.connect(self.refresh)
        self.relative.toggled.connect(self.refresh)
        self.sizes.activated.connect(self.change_size)
        self.preview.moved.connect(self.shift)
        self.preview.wheel.connect(self.zoom)
        self.loading = False
        self.refresh()

    def show_controls(self):
        data = self.preview.backdrop
        for control in (self.clear, self.strength, self.match):
            control.setVisible(data is not None)
        if data is not None:
            _, w, h = data
            self.match.setText(f"{w} × {h}")
            self.match.setToolTip("使用截图像素尺寸设置 PlayRes。底图始终铺满当前画面。")
        self.preview.update()
        if hasattr(self, "relative"):
            self.refresh()

    def set_strength(self, value):
        self.preview.strength = value / 100.0
        self.preview.update()

    def set_image(self, im):
        if im is None or im.isNull():
            QMessageBox.information(self, "定位底图", "请先复制一张视频截图。")
            return
        w, h = im.width(), im.height()
        if w * h > MAX_PIXELS or max(w, h) > 100000:
            QMessageBox.warning(self, "无法使用截图", "截图过大，请先缩小。")
            return
        bg = QImage(im)
        bg.setDevicePixelRatio(1.0)
        if max(w, h) > 2048:
            bg = bg.scaled(
                2048, 2048, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        self.preview.backdrop = (bg, w, h)
        self.show_controls()
        self.preview.setFocus()

    def use_original(self):
        self.set_image(self.panel.doc.scene.bitmap)

    def match_image(self):
        if self.preview.backdrop is not None:
            _, w, h = self.preview.backdrop
            self.w.setValue(w)
            self.h.setValue(h)

    def clear_background(self):
        self.preview.backdrop = None
        self.show_controls()

    def open_image(self, path=None):
        if path is None:
            pattern = "位图 (" + " ".join("*" + ext for ext in RASTER) + ")"
            path = QFileDialog.getOpenFileName(self, "选择定位截图", "", pattern)[0]
        if path:
            try:
                self.set_image(read_image(path))
            except (OSError, ValueError, MemoryError) as exc:
                QMessageBox.warning(self, "无法打开截图", str(exc))

    def paste_image(self):
        self.set_image(QApplication.clipboard().image())

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).suffix.lower() in RASTER:
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.open_image(urls[0].toLocalFile())
            event.acceptProposedAction()

    def origin_point(self):
        return self.bounds.topLeft() if self.relative.isChecked() else P()

    def current(self):
        return Placement(self.w.value(), self.h.value(), self.x.value(), self.y.value(), self.scale.value())

    def refresh(self, *_):
        if self.loading:
            return
        data = self.current()
        index = next(
            (i for i in range(self.sizes.count()) if self.sizes.itemData(i) == (data.width, data.height)),
            self.sizes.count() - 1,
        )
        with QSignalBlocker(self.sizes):
            self.sizes.setCurrentIndex(index)
        origin = self.origin_point()
        self.preview.origin = origin
        self.preview.layout_data = data
        self.preview.update()
        r = data.matrix(origin).mapRect(self.bounds)
        frame = Rect(0, 0, data.width, data.height)
        self.info.setText(f"{data.width} × {data.height}   /   {len(self.items):,} 面")
        note = f"图形  {r.width():.1f} × {r.height():.1f} px"
        issue = bool(self.items and not frame.contains(r))
        if issue:
            note += "   ·   部分超出画面" if frame.intersects(r) else "   ·   位于画面外"
        else:
            note += "   ·   左上角  " + f"{r.x():.1f}, {r.y():.1f}"
        if self.preview.backdrop:
            _, bw, bh = self.preview.backdrop
            if abs(bw * data.height / (bh * data.width) - 1) > 0.012:
                note += "   ·   底图已拉伸至画面比例"
                issue = True
        self.detail.setText(note)
        self.detail.setStyleSheet("color:#ffc58b;" if issue else "")

    def shift(self, x, y):
        self.loading = True
        self.x.setValue(x)
        self.y.setValue(y)
        self.loading = False
        self.refresh()

    def zoom(self, x, y, z):
        p = P(x, y)
        before = self.current()
        self.scale.setValue(before.percent * z)
        after = self.current()
        pos = p - (p - before.point) * (after.factor / before.factor)
        self.shift(pos.x(), pos.y())

    def change_size(self, *args):
        value = self.sizes.currentData()
        if value:
            self.w.setValue(value[0])
            self.h.setValue(value[1])
        else:
            self.w.setFocus()
            self.w.selectAll()

    def reset(self):
        self.scale.setValue(100)
        self.shift(0.0, 0.0)

    def center(self):
        data = self.current()
        delta = P(data.width / 2, data.height / 2) - (self.bounds.center() - self.origin_point()) * data.factor
        self.shift(delta.x(), delta.y())

    def fit(self):
        if not self.bounds.isEmpty():
            data = self.current()
            self.scale.setValue(
                int(min(data.width / self.bounds.width(), data.height / self.bounds.height()) * 10000) / 100
            )
            self.center()

    def remove(self):
        self.panel.reference_frame = None
        self.result_data = None
        self.origin = False
        super().accept()

    def accept(self):
        self.panel.reference_frame = self.preview.backdrop
        self.panel.reference_strength = self.strength.value()
        self.result_data = self.current()
        self.origin = self.relative.isChecked()
        super().accept()
