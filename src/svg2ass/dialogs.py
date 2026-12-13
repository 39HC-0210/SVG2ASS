"""Document, export and path utility dialogs."""

from __future__ import annotations

from pathlib import Path as File

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QWidget,
)

from . import ass, svg
from .budget import constrain, counts
from .document import Scene
from .geometry import P, Rect, Shape, fresh, union_rects
from .icons import pix
from .storage import rasterize, save_pdf, save_png, save_text
from .widgets import Combo, Segments, btn, check, label, row, separator, spin, tool, vbox


def field(title, widget):
    name = label(title, "muted")
    name.setFixedWidth(76)
    widget.setAccessibleName(title)
    return row(name, (widget, 1))


def end_buttons(dialog, action="确定"):
    confirm = btn(action, dialog.accept, role="primary", h=34)
    confirm.setDefault(True)
    confirm.setMinimumWidth(88)
    return row(None, btn("取消", dialog.reject, role="flat", h=34), confirm)


class NewDialog(QDialog):
    def __init__(self, initial, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建画板")
        self.setMinimumWidth(407)
        lay = vbox(self, 14, 22)
        lay.addWidget(label("新建画板", "title"))
        self.sizes = Combo(
            [
                ("自定义", None),
                ("1920 × 1080    ·    Full HD", (1920, 1080)),
                ("1280 × 720    ·    HD", (1280, 720)),
                ("3840 × 2160    ·    4K", (3840, 2160)),
                ("1080 × 1920    ·    竖屏", (1080, 1920)),
                ("640 × 480    ·    4∶3", (640, 480)),
                ("512 × 512    ·    图标", (512, 512)),
                ("384 × 288    ·    传统 ASS", (384, 288)),
            ]
        )
        self.w, self.h = spin(1, 100000, initial[0], suffix=" px"), spin(1, 100000, initial[1], suffix=" px")
        for i in range(self.sizes.count()):
            if self.sizes.itemData(i) == tuple(initial):
                self.sizes.setCurrentIndex(i)
        self.sizes.currentIndexChanged.connect(self._preset)
        self.w.editingFinished.connect(self._changed)
        self.h.editingFinished.connect(self._changed)
        self.bg = Combo([("白色", "#ffffff"), ("透明", None), ("深色", "#161616"), ("米白", "#f9f6ed")])
        lay.addWidget(field("尺寸预设", self.sizes))
        lay.addWidget(
            field("宽度 / 高度", row((self.w, 1), tool("swap", "交换宽高", self.swap, 28), (self.h, 1)))
        )
        lay.addWidget(field("画板背景", self.bg))
        lay.addWidget(label("ASS 将以此尺寸设置 PlayRes。画板底色仅用于预览。", "tiny", True))
        lay.addSpacing(4)
        lay.addWidget(end_buttons(self, "创建画板"))

    def swap(self):
        x = self.h.value()
        self.h.setValue(self.w.value())
        self.w.setValue(x)
        self._changed()

    def _preset(self):
        pair = self.sizes.currentData()
        if pair:
            self.w.setValue(pair[0])
            self.h.setValue(pair[1])

    def _changed(self):
        if (self.w.value(), self.h.value()) != self.sizes.currentData():
            self.sizes.setCurrentIndex(0)

    def scene(self):
        return Scene(self.w.value(), self.h.value(), paper=self.bg.currentData())


class BudgetPreview(QWidget):
    """Display the same artwork bounds before and after simplification."""

    def __init__(self, items):
        super().__init__()
        self.setMinimumSize(420, 178)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("精简预览")
        self.origin = union_rects(s.extents() for s in items)
        self.scale = min(1216 / max(0.01, self.origin.width()), 644 / max(0.01, self.origin.height()))
        self.before = self.image(items)
        self.after = self.before
        self.delta = None
        self.mode = "split"
        self.dark = False
        self.x = 0.5
        self.set_mode("split")

    def image(self, items):
        return rasterize(
            items,
            max(0.01, self.origin.width()),
            max(0.01, self.origin.height()),
            self.origin.topLeft(),
            self.scale,
        )

    def set_objects(self, items):
        self.after = self.image(items)
        self.delta = None
        self.update()

    def set_mode(self, key):
        self.mode = key
        self.setCursor(Qt.CursorShape.SplitHCursor if key == "split" else Qt.CursorShape.ArrowCursor)
        self.setToolTip(
            {
                "split": "拖动分隔线对比左侧原图与右侧精简结果",
                "diff": "橙色标出颜色、透明度或轮廓发生变化的位置",
                "after": "仅显示调整后的图形",
            }[key]
        )
        self.update()

    def difference(self):
        if self.delta is None:
            import numpy as np

            # Compare premultiplied colours and alpha for transparent regions.
            h, w = self.before.height(), self.before.width()

            def arr(im):
                return np.frombuffer(im.constBits(), np.uint8).reshape(h, w, 4).astype(np.int16)

            d = np.abs(arr(self.after) - arr(self.before)).max(axis=2)
            data = np.empty((h, w, 4), np.uint8)
            data[:, :, :3] = np.array([255, 133, 75], np.uint8)
            data[:, :, 3] = np.minimum(255, np.sqrt(d.astype(np.float32)) * 22).astype(np.uint8)
            self.delta = QImage(data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        return self.delta

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.fillRect(
                self.rect(), QColor("#161616" if self.mode == "diff" else "#3d3d3d" if self.dark else "#eff1f3")
            )
            w, h = self.before.width(), self.before.height()
            scale = min((self.width() - 18) / w, (self.height() - 20) / h)
            box = Rect(
                (self.width() - w * scale) * 0.5, (self.height() - h * scale) * 0.5, w * scale, h * scale
            )
            x = round(self.x * self.width())
            if self.mode == "diff":
                p.drawImage(box, self.difference())
            else:
                if self.mode == "split":
                    p.setClipRect(0, 0, x, self.height())
                    p.drawImage(box, self.before)
                    p.setClipRect(x, 0, self.width() - x, self.height())
                p.drawImage(box, self.after)
            if self.mode == "split":
                p.setClipping(False)
                p.setPen(QColor("#252525"))
                p.drawLine(x - 1, 0, x - 1, self.height())
                p.setPen(QColor("#ffad81"))
                p.drawLine(x, 0, x, self.height())
                for xx, title in ((9, "原图"), (self.width() - 62, "精简后")):
                    rect = Rect(xx, 8, 53, 24)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor("#d6182127"))
                    p.drawRoundedRect(rect, 4, 4)
                    p.setPen(QColor("#ffe4d3"))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, title)
                grip = Rect(x - 14, self.height() * 0.5 - 13, 28, 26)
                p.setPen(QColor("#ff9361"))
                p.setBrush(QColor("#262626"))
                p.drawRoundedRect(grip, 7, 7)
                p.drawText(grip, Qt.AlignmentFlag.AlignCenter, "‹  ›")
        finally:
            p.end()

    def mouseMoveEvent(self, event):
        if self.mode == "split" and event.buttons() & Qt.MouseButton.LeftButton:
            self.x = max(0.0, min(1.0, event.position().x() / self.width()))
            self.update()

    def mousePressEvent(self, event):
        self.mouseMoveEvent(event)


class BudgetDialog(QDialog):
    def __init__(self, items, parent=None, trace_settings=None):
        super().__init__(parent)
        from .widgets import Slider

        self.setWindowTitle("约束复杂度  ·  SVG2ASS")
        self.resize(640, 626)
        lay = vbox(self, 11, 18)
        self.items = items
        self.trace_settings = trace_settings
        self.output = list(items)
        self.retained = []
        self.original = counts(items)
        self.details = label(f"原有 {self.original[0]:,} 面  /  {self.original[1]:,} 锚点", "muted")
        lay.addWidget(row(label("约束复杂度", "title"), None, self.details))
        self.thumb = BudgetPreview(items)
        lay.addWidget(self.thumb, 1)
        self.mode = Segments([("after", "精简后"), ("split", "对比"), ("diff", "差异")], h=23)
        self.mode.setFixedWidth(224)
        self.mode.set("split")
        self.mode.changed.connect(self.thumb.set_mode)
        self.dark = check("深色背景", self.dark_bg)
        self.dark.setChecked(all(s.fill == "#ffffff" or s.stroke == "#ffffff" for s in items))
        self.smooth = check("重新拟合曲线", value=True)
        self.smooth.setVisible(trace_settings is None)
        self.smooth.toggled.connect(self.schedule)
        lay.addWidget(row(self.mode, None, self.dark, self.smooth))
        self.face_cap = spin(0, 30000 if trace_settings else 80000, width=105)
        self.node_cap = spin(0, 1500000 if trace_settings else 3000000, width=105)
        for cap, title, count, m in (
            (self.face_cap, "面数上限", self.original[0], 1),
            (self.node_cap, "锚点上限", self.original[1], 3),
        ):
            cap.setSpecialValueText("不限")
            cap.setAccessibleName(title)
            slider = Slider(Qt.Orientation.Horizontal)
            slider.setAccessibleName(title)
            slider.setRange(m, max(m, count))
            slider.setValue(count)
            slider.setEnabled(count > m)
            slider.setToolTip("滑到最右恢复不限，也可以直接输入上限")
            slider.valueChanged.connect(lambda value, c=cap, n=count: c.setValue(0 if value >= n else value))
            cap.valueChanged.connect(lambda value, s=slider, n=count: self.sync(s, value or n))
            lay.addWidget(row(label(title, "muted"), (slider, 1), cap, gap=12))
        self.status = label("", "accent", True)
        self.cost = label("", "tiny", True)
        shortcuts = [
            btn(title, lambda ratio=r: self.scale(ratio), role="flat", h=25)
            for r, title in ((0.2, "20%"), (0.5, "50%"), (0.8, "80%"), (1, "重置"))
        ]
        lay.addWidget(row((self.status, 1), *shortcuts, gap=5))
        lay.addWidget(self.cost)
        tip = (
            "这里只预估当前预览的精简效果。应用后会按上限重新描摹原始位图。"
            if trace_settings
            else "面按可独立编辑的对象计算，锚点不含控制柄。两项填 0 表示不限。低上限可能省略小块和孔洞。"
        )
        lay.addWidget(label(tip, "tiny", True))
        lay.addWidget(end_buttons(self, "应用上限" if trace_settings else "应用精简"))
        self.delay = QTimer(self, singleShot=True, interval=190)
        self.delay.timeout.connect(self.preview)
        if trace_settings:
            self.face_cap.setValue(trace_settings.face_limit)
            self.node_cap.setValue(trace_settings.node_limit)
        self.preview()

    def dark_bg(self, on):
        self.thumb.dark = on
        self.thumb.update()

    def sync(self, slider, value):
        with QSignalBlocker(slider):
            slider.setValue(value)
        self.schedule()

    def scale(self, ratio):
        self.face_cap.setValue(max(1, round(self.original[0] * ratio)) if ratio < 1 else 0)
        self.node_cap.setValue(max(3, round(self.original[1] * ratio)) if ratio < 1 else 0)

    def schedule(self, *args):
        self.delay.start()

    def preview(self):
        self.delay.stop()
        try:
            self.output, stats = constrain(
                self.items,
                self.face_cap.value(),
                self.node_cap.value(),
                self.smooth.isChecked(),
                source_indices=self.retained,
            )
        except ValueError as e:
            self.status.setText(str(e))
            self.output = []
            self.cost.setText("请调整限制后重试")
            return
        self.status.setText(f"结果  {stats['faces']:,} 面  /  {stats['nodes']:,} 锚点")
        self.thumb.set_objects(self.output)
        notes = []
        if stats["dropped"]:
            notes.append(f"舍弃 {stats['dropped']:,} 个对象")
        if stats["removed_holes"]:
            notes.append(f"省略 {stats['removed_holes']:,} 个子路径")
        if sum(s.path.elementCount() for s in self.output) < 18000:
            try:
                text = ass.events(self.output, 4, compact=True)
                notes.append(f"按 \\p4 合并输出约 {len(text.splitlines()):,} 行 / {len(text):,} 字符")
            except (ValueError, RuntimeError, OverflowError):
                pass
        self.cost.setText("    ·    ".join(notes) or "拖动分隔线比较原图和精简结果")

    def accept(self):
        if self.delay.isActive():
            self.preview()
        if self.output:
            super().accept()


def graphemes(text):
    """Follow Qt's grapheme boundaries, expressed as UTF-16 code units."""
    from PySide6.QtCore import QTextBoundaryFinder

    utf16 = text.encode("utf-16-le")
    scanner = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    previous = 0
    while (end := scanner.toNextBoundary()) >= 0:
        yield utf16[2 * previous : 2 * end].decode("utf-16-le")
        previous = end


class FontSelector(QFontComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        paint = QPainter(self)
        paint.drawPixmap(self.width() - 22, (self.height() - 14) // 2, pix("collapse", 14, "#b5b5b5"))
        paint.end()


class TextPathDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("文字转曲")
        self.setMinimumWidth(480)
        lay = vbox(self, 11, 19)
        self.font_notice = label("", "tiny")
        self.font_notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        lay.addWidget(
            row(
                label("文字转曲", "title"),
                (self.font_notice, 1),
                btn(
                    "载入字体",
                    self.import_fonts,
                    "folder",
                    "flat",
                    28,
                    "临时载入 TTF、OTF 或字体集合，只在本次运行中可用",
                ),
            )
        )
        self.input = QPlainTextEdit()
        self.input.setFixedHeight(87)
        self.input.setPlaceholderText("输入文字，可按回车分行")
        lay.addWidget(self.input)
        self.fonts = FontSelector()
        self.fonts.setCurrentFont(QFont("Microsoft YaHei"))
        self.fonts.setFixedHeight(32)
        self.fonts.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        lay.addWidget(field("字体", self.fonts))
        self.px = spin(2, 4000, 72, suffix=" px")
        self.spacing = spin(-200, 200, 0, 1, suffix=" px")
        self.leading = spin(-1000, 4000, 0, 1, suffix=" px")
        for widget, title in ((self.px, "字号"), (self.spacing, "字距"), (self.leading, "行距增量")):
            widget.setAccessibleName(title)
        self.bold = check("粗体")
        self.italics = check("斜体")
        self.vertical = check("竖排")
        self.separate = check("按行拆分为对象")
        self.alignment = Segments([("start", "左对齐"), ("center", "居中"), ("end", "右对齐")], h=23)
        lay.addWidget(
            row(
                label("字号", "muted"),
                (self.px, 1),
                label("字距", "muted"),
                (self.spacing, 1),
                label("行距", "muted"),
                (self.leading, 1),
            )
        )
        lay.addWidget(row((self.alignment, 1), 5, self.bold, self.italics, self.vertical))
        self.preview = label("")
        self.preview.setFixedHeight(125)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background:#161616;border-radius:2px;")
        lay.addWidget(self.preview)
        lay.addWidget(label("转曲后保留可编辑轮廓，不嵌入字体文件。使用前请确认字体授权。", "tiny", True))
        self.status = label("", "danger", True)
        self.status.hide()
        lay.addWidget(self.status)
        lay.addWidget(row(self.separate, None, end_buttons(self, "添加到画板")))
        self.delay = QTimer(self, singleShot=True, interval=90)
        self.delay.timeout.connect(self.refresh)
        for sig in (
            self.input.textChanged,
            self.fonts.currentFontChanged,
            self.px.valueChanged,
            self.spacing.valueChanged,
            self.leading.valueChanged,
            self.bold.toggled,
            self.italics.toggled,
            self.vertical.toggled,
            self.alignment.changed,
        ):
            sig.connect(lambda *args: self.delay.start())
        self.path = fresh()
        self.parts = []
        self.vertical.toggled.connect(self.direction)

    def direction(self, on):
        self.alignment.buttons["start"].setText("上对齐" if on else "左对齐")
        self.alignment.buttons["end"].setText("下对齐" if on else "右对齐")

    def import_fonts(self):
        names, _ = QFileDialog.getOpenFileNames(self, "临时载入字体", "", "字体 (*.ttf *.otf *.ttc *.otc)")
        if names:
            self.add_fonts(names)

    def add_fonts(self, paths):
        app = QApplication.instance()
        if not hasattr(app, "_local_fonts"):
            app._local_fonts = {}
        families = []
        failures = []
        for path in paths:
            file = File(path)
            try:
                key = (file.resolve(), file.stat().st_mtime_ns)
                if key not in app._local_fonts:
                    index = QFontDatabase.addApplicationFont(str(file))
                    available = QFontDatabase.applicationFontFamilies(index) if index >= 0 else []
                    if not available:
                        failures.append(file.name)
                        continue
                    app._local_fonts[key] = available
                families.extend(app._local_fonts[key])
            except OSError:
                failures.append(file.name)
        families = list(dict.fromkeys(families))
        if families:
            self.fonts.setCurrentFont(QFont(families[0]))
        label_text = f"已载入 {len(families)} 个字体家族"
        if failures:
            label_text += f"，{len(failures)} 项失败"
        self.font_notice.setText(label_text)
        lines = families + ["无法读取 " + name for name in failures]
        self.font_notice.setToolTip("\n".join(lines))
        self.refresh()
        return families

    def refresh(self):
        self.delay.stop()
        self.status.hide()
        self.preview.clear()
        raw = self.input.toPlainText()
        self.path = fresh()
        self.parts = []
        if len(raw) > 1024:
            self.status.setText("一次最多可转曲 1024 个字符")
            self.status.show()
            return
        font = self.fonts.currentFont()
        font.setPixelSize(self.px.value())
        font.setBold(self.bold.isChecked())
        font.setItalic(self.italics.isChecked())
        vertical = self.vertical.isChecked()
        if not vertical:
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self.spacing.value())
        metrics = QFontMetricsF(font)
        leading = max(1.0, metrics.height() + self.leading.value())
        advance = max(0.1, self.px.value() + self.spacing.value())
        anchor = {"start": 0.0, "center": 0.5, "end": 1.0}[self.alignment.key()]
        for i, line in enumerate(raw.splitlines()):
            part = fresh()
            if vertical:
                # Upright grapheme columns run from right to left. Center
                # different glyph widths on the same column axis.
                clusters = list(graphemes(line))
                for j, c in enumerate(clusters):
                    x = -i * leading - metrics.horizontalAdvance(c) / 2
                    y = (j - (len(clusters) - 1) * anchor) * advance
                    part.addText(P(x, y), font, c)
            else:
                part.addText(P(-anchor * metrics.horizontalAdvance(line), i * leading), font, line)
            if not part.isEmpty():
                self.parts.append((line.strip()[:24] or "文字转曲", part))
                self.path.addPath(part)
        self.separate.setEnabled(len(self.parts) > 1)
        if not self.path.isEmpty():
            b = self.path.boundingRect()
            z = min(401 / max(1, b.width()), 105 / max(1, b.height()))
            im = rasterize([Shape(self.path, "#f4f4f5")], b.width(), b.height(), b.topLeft(), z)
            self.preview.setPixmap(QPixmap.fromImage(im))

    def outlines(self, center):
        delta = center - self.path.boundingRect().center()
        if self.separate.isChecked() and len(self.parts) > 1:
            return [(name, path.translated(delta)) for name, path in self.parts]
        return [(self.parts[0][0], self.path.translated(delta))] if self.parts else []

    def accept(self):
        self.refresh()
        if self.path.isEmpty():
            self.status.setText("请填写 1 至 1024 个可显示的字符")
            self.status.show()
            return
        super().accept()


def export_file(
    target,
    kind,
    items,
    rect,
    *,
    level=4,
    start=0,
    end=500,
    style="SVG2ASS",
    layer=0,
    zoom=1.0,
    paper=None,
    placement=None,
    compact=False,
    matrix="None",
):
    if not items:
        raise ValueError("没有可见的绘图路径")
    w, h = max(1, rect.width()), max(1, rect.height())
    origin = rect.topLeft()
    if kind == "svg":
        save_text(target, svg.write_svg(items, w, h, origin))
    elif kind == "ass":
        save_text(
            target,
            ass.write_ass(items, w, h, level, start, end, style, layer, origin, compact, placement, matrix),
        )
    elif kind == "txt":
        save_text(target, ass.to_path(items, level, origin, placement))
    elif kind == "png":
        save_png(target, items, w, h, origin, zoom, background=paper)
    elif kind == "pdf":
        save_pdf(target, items, w, h, origin, background=paper)
    else:
        raise ValueError("未知导出格式")


class ExportDialog(QDialog):
    def __init__(self, doc, code, trace, kind="ass", parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出")
        self.setMinimumWidth(456)
        self.doc, self.code, self.trace = doc, code, trace
        self.initial = (self.code.start, self.code.end, self.code.event_style, self.code.layer)
        lay = vbox(self, 13, 22)
        lay.addWidget(label("导出图形", "title"))
        self.format = Segments(
            [("ass", "ASS"), ("txt", "路径 TXT"), ("svg", "SVG"), ("png", "PNG"), ("pdf", "PDF")], h=32
        )
        self.format.set(kind)
        self.format.changed.connect(self.update_options)
        lay.addWidget(self.format)
        source = [("全部可见矢量", "all")]
        if doc.for_output(True) and doc.selection:
            source.append(("仅所选对象", "selected"))
        if trace.has_result():
            source.insert(0, ("当前描摹预览", "preview"))
        self.scope = Combo(source)
        self.scope.currentIndexChanged.connect(self.update_options)
        self.bounds = Combo([("保留画板坐标", "board"), ("紧贴内容并归零", "tight")])
        self.bounds.choose("tight" if code.origin.isChecked() and kind in ("ass", "txt") else "board")
        self.bounds.currentIndexChanged.connect(self.update_options)
        self.placement = check("使用字幕定位", self.update_options, value=bool(code.placement))
        self.placement.setToolTip("可在底部 ASS 栏的矩形箭头按钮中调整字幕定位")
        self.compact = check("合并同色图形", value=code.compact)
        self.compact.setToolTip("合并连续且互不重叠的同色对象，保留绘制顺序")
        self.check_row = row(self.placement, None, self.compact)
        lay.addWidget(field("内容", self.scope))
        lay.addWidget(field("范围", self.bounds))
        self.size_text = label("", "mono")
        lay.addWidget(field("尺寸", self.size_text))
        lay.addWidget(separator())
        self.level = Combo([(f"\\p{i}    ·    {1 << (i - 1)} 倍坐标", i) for i in range(1, 9)])
        self.level.choose(code.level.currentData() if code.explicit_level else 1 if kind == "txt" else 4)
        self.level_row = field("绘图精度", self.level)
        lay.addWidget(self.level_row)
        lay.addWidget(self.check_row)
        self.time_block = QWidget()
        times = vbox(self.time_block, 10)
        self.start_time = QLineEdit(ass.time_string(code.start))
        self.end_time = QLineEdit(ass.time_string(code.end))
        self.style = QLineEdit("SVG2ASS" if code.event_style == "Default" else code.event_style)
        self.layer = spin(0, 9999, code.layer, width=68)
        for s in (self.start_time, self.end_time, self.style):
            s.setFixedHeight(31)
        times.addWidget(field("起止时间", row((self.start_time, 1), label("至", "muted"), (self.end_time, 1))))
        times.addWidget(field("样式", row((self.style, 1), label("层级", "muted"), self.layer)))
        self.matrix = Combo(
            [
                ("None  ·  保留 RGB 颜色", "None"),
                ("TV.709", "TV.709"),
                ("TV.601", "TV.601"),
                ("PC.709", "PC.709"),
                ("PC.601", "PC.601"),
            ]
        )
        times.addWidget(field("颜色矩阵", self.matrix))
        lay.addWidget(self.time_block)
        self.zoom = Combo([(f"{k} ×", k) for k in (1, 1.5, 2, 3, 4, 6, 8)])
        self.zoom.currentIndexChanged.connect(self.update_options)
        self.zoom_row = field("倍率", self.zoom)
        lay.addWidget(self.zoom_row)
        self.background = check("包含画板底色")
        self.background.setEnabled(doc.scene.paper is not None)
        lay.addWidget(self.background)
        self.info = label("", "tiny", True)
        lay.addWidget(self.info)
        lay.addWidget(end_buttons(self, "选择位置…"))
        self.last_kind = kind
        self.update_options()

    def update_options(self, *args):
        kind = self.format.key()
        if kind != self.last_kind:
            self.level.choose(
                self.code.level.currentData() if self.code.explicit_level else 1 if kind == "txt" else 4
            )
            self.last_kind = kind
        self.kind = kind
        self.level_row.setVisible(kind in ("ass", "txt"))
        self.check_row.setVisible(kind == "ass" or (kind == "txt" and self.code.placement is not None))
        self.placement.setVisible(self.code.placement is not None)
        self.compact.setVisible(kind == "ass")
        self.layout_spec = (
            self.code.placement if kind in ("ass", "txt") and self.placement.isChecked() else None
        )
        self.bounds.setEnabled(not self.layout_spec)
        self.time_block.setVisible(kind == "ass")
        self.zoom_row.setVisible(kind == "png")
        self.background.setVisible(kind in ("png", "pdf"))
        self.info.setText(
            {
                "ass": "可在 Aegisub 中打开的完整脚本。每个颜色层单独输出，保留透明度及绘制顺序。",
                "txt": "只输出绘图命令，颜色与图层会合并。粘贴时请匹配对应的绘图精度。",
                "svg": "矢量对象保留曲线、填色和描边，可重新导入编辑。",
                "png": "默认透明背景，仅栅格化矢量内容。",
                "pdf": "按 96 dpi 换算页面尺寸，保留矢量曲线。",
            }[kind]
        )
        key = self.scope.currentData()
        self.items = self.trace.preview if key == "preview" else self.doc.for_output(key == "selected")
        self.rect = self.doc.scene.artboard()
        if self.layout_spec:
            self.rect = Rect(0, 0, self.layout_spec.width, self.layout_spec.height)
            if self.code.origin.isChecked() and self.items:
                self.rect.moveTopLeft(union_rects(s.extents() for s in self.items).topLeft())
        elif self.bounds.currentData() == "tight":
            self.rect = Rect(union_rects(s.extents() for s in self.items).toAlignedRect())
        z = self.zoom.currentData() if kind == "png" else 1
        self.size_text.setText(
            f"{round(self.rect.width() * z)} × {round(self.rect.height() * z)} px"
            + (f"   ·   {self.layout_spec.percent:g}%" if self.layout_spec else "")
        )
        QTimer.singleShot(0, self.adjustSize)

    def accept(self):
        try:
            a, b, style, layer = self.initial
            if self.kind == "ass":
                a = ass.parse_time(self.start_time.text())
                b = ass.parse_time(self.end_time.text())
                style = self.style.text().strip()
                layer = self.layer.value()
                ass.events([], 1, a, b, style, layer)
            if not self.items:
                raise ValueError("内容为空，请选择其他范围")
            self.opts = dict(
                level=self.level.currentData(),
                start=a,
                end=b,
                style=style,
                layer=layer,
                zoom=self.zoom.currentData(),
                placement=self.layout_spec,
                compact=self.compact.isChecked(),
                matrix=self.matrix.currentData(),
                paper=self.doc.scene.paper if self.background.isChecked() else None,
            )
        except ValueError as e:
            QMessageBox.warning(self, "请检查导出选项", str(e))
            return
        super().accept()
