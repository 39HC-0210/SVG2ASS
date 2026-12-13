"""Compare real runs of trace presets side by side, using a bounded sample."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QDialog,
    QGridLayout,
    QProgressBar,
    QSizePolicy,
    QWidget,
)

from .icons import ACCENT
from .storage import rasterize
from .trace_options import PRESETS, preset
from .widgets import btn, label, row, scroll, vbox
from .worker import TraceProcess


class Tile(QAbstractButton):
    selected_twice = Signal()

    def __init__(self, name, info="", source=False):
        super().__init__()
        self.setCheckable(not source)
        self.setAccessibleName(name)
        self.setText(name)
        self.setToolTip(info)
        self.setCursor(Qt.CursorShape.ArrowCursor if source else Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(139, 125)
        self.image = QImage()
        self.detail = "等待"
        self.failure = ""
        self.source = source
        if source:
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def image_ready(self, image, detail):
        self.image = image
        self.detail = detail
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.source:
            self.click()
            self.selected_twice.emit()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        q = QPainter(self)
        try:
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            w, h = self.width(), self.height()
            focus = self.isChecked() or self.hasFocus()
            hover = self.underMouse() and not self.source
            q.setPen(QPen(QColor(ACCENT if focus else "#727272" if hover else "#434343"), 1.5 if focus else 1))
            q.setBrush(QColor("#41342c" if self.isChecked() else "#333333" if hover else "#252525"))
            q.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 8, 8)
            region = QRectF(6, 6, w - 12, h - 53)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor("#1a1a1a"))
            q.drawRoundedRect(region, 4, 4)
            centered = Qt.AlignmentFlag.AlignCenter
            left = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
            if not self.image.isNull():
                ratio = min(region.width() / self.image.width(), region.height() / self.image.height())
                box = QRectF(0, 0, self.image.width() * ratio, self.image.height() * ratio)
                box.moveCenter(region.center())
                q.drawImage(box, self.image)
            else:
                q.setPen(QColor("#eaa38c" if self.failure else "#969696"))
                q.drawText(region, centered, "未提取到图形" if self.failure else self.detail)
            q.setPen(QColor(ACCENT if self.isChecked() else "#eeeeee"))
            font = q.font()
            font.setPixelSize(13)
            font.setWeight(QFont.Weight.DemiBold)
            q.setFont(font)
            q.drawText(QRectF(11, h - 45, w - 21, 24), left, self.text())
            font.setWeight(QFont.Weight.Normal)
            font.setPixelSize(11)
            q.setFont(font)
            q.setPen(QColor("#bcbcbc" if self.isChecked() else "#b0b0b0"))
            q.drawText(QRectF(11, h - 24, w - 21, 18), left, self.detail if not self.image.isNull() else "")
            if self.isChecked():
                q.setPen(QPen(QColor(ACCENT), 2))
                q.drawLine(w - 24, h - 32, w - 20, h - 28)
                q.drawLine(w - 20, h - 28, w - 13, h - 36)
        finally:
            q.end()


class PresetGallery(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.setWindowTitle("比较描摹预设  ·  SVG2ASS")
        screen = self.screen().availableGeometry()
        self.resize(min(1100, screen.width() - 48), min(740, screen.height() - 75))
        self.setMinimumSize(670, 460)
        self.opts = panel.opts
        self.choice = self.opts.preset if preset(self.opts.preset, self.opts) == self.opts else "current"
        self.busy = ""
        self.closed = False
        self.worker = TraceProcess(self)
        self.worker.success.connect(self.finished_one)
        self.worker.failure.connect(self.failed)
        self.queue = (["current"] if self.choice == "current" else []) + list(PRESETS)
        self.total = len(self.queue)
        self.tiles = {}
        self.alternatives = QButtonGroup(self)
        scene = panel.doc.scene
        region = scene.region
        sample = scene.bitmap.copy(*region) if region else scene.bitmap
        self.original = sample.size()
        self.ox, self.oy = region[:2] if region else (0, 0)
        factor = min(1.0, 512.0 / max(sample.width(), sample.height()))
        self.factor = factor
        if factor < 1.0:
            sample = sample.scaled(
                512, 512, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        self.image = sample
        lay = vbox(self, 11, 19)
        self.counter = label("", "tiny")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(96, 5)
        self.progress.setRange(0, self.total)
        self.progress.setValue(0)
        lay.addWidget(row(label("比较描摹预设", "title"), None, self.counter, self.progress))
        dim = f"{self.image.width()} × {self.image.height()}"
        lay.addWidget(
            label(
                ("框选区域" if region else "整张图片")
                + f"   /   {dim} 像素预览。保留当前取色和复杂度上限，选用后重新计算完整结果。",
                "tiny",
                True,
            )
        )
        grid_body = QWidget()
        grid = QGridLayout(grid_body)
        grid.setContentsMargins(0, 0, 4, 0)
        grid.setSpacing(9)
        columns = 4 if len(self.queue) == 15 or self.width() < 960 else 5
        for i, key in enumerate(["source", *self.queue]):
            title, desc = (
                ("原图", "")
                if key == "source"
                else ("当前参数", "保留面板中的全部参数")
                if key == "current"
                else PRESETS[key][:2]
            )
            tile = Tile(title, desc, source=key == "source")
            self.tiles[key] = tile
            if key == "source":
                tile.image_ready(sample, f"{self.original.width()} × {self.original.height()} px")
            else:
                self.alternatives.addButton(tile)
                tile.clicked.connect(lambda _c=False, k=key: self.select(k))
                tile.selected_twice.connect(self.accept)
                tile.setChecked(key == self.choice)
            grid.addWidget(tile, i // columns, i % columns)
        scroller = scroll(grid_body)
        lay.addWidget(scroller, 1)
        self.desc = label("", "muted", True)
        self.confirm = btn("使用预设", self.accept, role="primary", h=34)
        self.confirm.setMinimumWidth(95)
        self.confirm.setDefault(True)
        lay.addWidget(row((self.desc, 1), btn("返回", self.reject, role="flat", h=34), self.confirm))
        self.select(self.choice)
        self.tick = QTimer(self, singleShot=True, interval=2)
        self.tick.timeout.connect(self.next_item)
        self.tick.start()

    def select(self, key):
        self.choice = key
        self.tiles[key].setChecked(True)
        note = PRESETS[key][1] if key in PRESETS else "当前方案  ·  " + PRESETS[self.opts.preset][0]
        if self.tiles[key].failure:
            note = self.tiles[key].failure
        self.desc.setText(note)
        self.confirm.setText("保留当前" if key == "current" else "使用预设")
        if key in self.queue:
            self.queue.remove(key)
            self.queue.insert(0, key)

    def next_item(self):
        if self.closed:
            return
        if not self.queue:
            self.progress.setValue(self.total)
            self.counter.setText("预览完成")
            self.busy = ""
            return
        key = self.busy = self.queue.pop(0)
        self.progress.setValue(self.total - len(self.queue) - 1)
        self.counter.setText(f"生成预览   {self.total - len(self.queue)} / {self.total}")
        tile = self.tiles[key]
        tile.detail = "正在描摹…"
        tile.update()
        cfg = self.opts if key == "current" else preset(key, self.opts)
        factor = self.factor
        work = replace(
            cfg,
            noise=round(cfg.noise * factor**1.6),
            seed_x=(cfg.seed_x - self.ox) * factor,
            seed_y=(cfg.seed_y - self.oy) * factor,
            thickness=cfg.thickness * factor,
        )
        self.worker.start(self.image, work)

    def finished_one(self, items, report):
        if self.closed:
            return
        shades = [QColor(s.fill or s.stroke or "#000000").lightness() for s in items]
        bg = (
            "#384350"
            if (sum(shades) / max(1, len(shades)) > 175 or any(s.stroke == "#ffffff" for s in items))
            else "#f0f2f3"
        )
        image = rasterize(items, self.image.width(), self.image.height(), background=bg)
        self.tiles[self.busy].image_ready(image, f"{report['faces']:,} 面  ·  {report['nodes']:,} 锚点")
        self.tick.start()

    def failed(self, reason):
        if self.closed:
            return
        tile = self.tiles[self.busy]
        tile.failure = reason
        tile.setToolTip(reason)
        tile.update()
        if self.busy == self.choice:
            self.select(self.choice)
        self.tick.start()

    def done(self, result):
        self.closed = True
        self.tick.stop()
        self.worker.close()
        super().done(result)
