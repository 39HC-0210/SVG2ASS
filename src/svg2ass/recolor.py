"""Selection-scoped remapping of vector paints. Does not touch reference pixels."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QDialog, QSizePolicy, QWidget

from .geometry import union_rects
from .palette import _averages, _lab, _nearest
from .storage import rasterize
from .widgets import Swatch, btn, check, get_color, hbox, label, row, scroll, separator, spin, tool, vbox


def reduced(weights, count):
    """Assign each colour to an actual swatch close to its OKLab centroid."""
    keys = list(weights)
    if count >= len(keys):
        return dict(zip(keys, keys))
    rgb = np.array([QColor(k).getRgb()[:3] for k in keys])
    points = _lab(rgb)
    weights = np.asarray(list(weights.values()), dtype=float) ** 0.72
    centers = [points[weights.argmax()]]
    error = np.full(len(keys), np.inf)
    while len(centers) < count:
        diff = points - centers[-1]
        error = np.minimum(error, np.einsum("ij,ij->i", diff, diff))
        centers.append(points[(error * weights).argmax()])
    centers = np.array(centers)
    for _ in range(10):
        ids, _ = _nearest(points, centers)
        updated = _averages(points, ids, weights, len(centers)).astype(np.float32)
        if np.allclose(centers, updated):
            break
        centers = updated
    closest, _ = _nearest(centers, points)
    return {k: keys[closest[i]] for k, i in zip(keys, ids)}


def remap(scene, ids, colors):
    output = []
    selection = []
    for i, s in enumerate(scene.shapes):
        if i in ids and s.visible and not s.locked:
            fill = colors.get(s.fill, s.fill)
            stroke = colors.get(s.stroke, s.stroke)
            if not fill and not stroke:
                continue
            if (fill, stroke) != (s.fill, s.stroke):
                width = s.width * 2 if s.outside and s.fill and not fill and stroke else s.width
                s = replace(
                    s, fill=fill, stroke=stroke, width=width, outside=bool(s.outside and fill and stroke)
                )
            selection.append(len(output))
        output.append(s)
    return output, selection


class Recolor(QDialog):
    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.setWindowTitle("重新着色  ·  SVG2ASS")
        self.resize(820, 555)
        self.setMinimumSize(700, 465)
        self.doc = doc
        self.ids = (
            set(doc.editable)
            if doc.selection
            else {i for i, s in enumerate(doc.items) if s.visible and not s.locked}
        )
        self.weights = Counter()
        self.freq = Counter()
        for i in sorted(self.ids):
            s = doc.items[i]
            box = s.bounds
            if s.fill:
                self.weights[s.fill] += max(1, box.width() * box.height()) * s.opacity
                self.freq[s.fill] += 1
            if s.stroke:
                self.weights[s.stroke] += max(1, (box.width() + box.height()) * s.width * 2) * s.opacity
                self.freq[s.stroke] += 1
        self.order = [k for k, _ in self.weights.most_common()]
        if len(self.order) > 320:
            raise ValueError("选区超过 320 种颜色，请先选择部分图形")
        if not self.order:
            raise ValueError("没有可调整的对象")
        self.colors = dict(zip(self.order, self.order))
        self.lines = {}
        self.output = None
        lay = vbox(self, 11, 18)
        self.status = label("", "tiny")
        scope = "所选对象" if doc.selection else "可见对象"
        lay.addWidget(row(label("重新着色", "title"), None, label(f"{scope}   {len(self.ids):,} 项", "muted")))
        main = hbox(gap=17)
        lay.addLayout(main, 1)
        left = vbox(gap=10)
        main.addLayout(left, 1)
        self.preview = label("")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(294, 218)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.preview.setStyleSheet("background:#171717;border-radius:7px;")
        left.addWidget(self.preview, 1)
        self.dark = check("深色底", self.schedule, doc.scene.paper not in ("#ffffff", "#fafafa"))
        self.isolate = check("只看选区", self.schedule, bool(doc.selection))
        self.isolate.setVisible(bool(doc.selection))
        self.original = btn("按住看原图", role="flat", h=28)
        self.original.pressed.connect(lambda: self.render(True))
        self.original.released.connect(lambda: self.render(False))
        left.addWidget(row(self.dark, self.isolate, None, self.original))
        left.addWidget(
            label("单击右侧色块修改颜色。关闭眼睛可移除这种填充或描边，隐藏及锁定对象会保留。", "tiny", True)
        )
        right = QWidget()
        right.setFixedWidth(324)
        controls = vbox(right, 8)
        controls.addWidget(
            row(label("原色", "tiny"), 74, label("替换为", "tiny"), None, label("数量", "tiny"), 65)
        )
        body = QWidget()
        stack = vbox(body, 6, (0, 0, 5, 0))
        stack.setAlignment(Qt.AlignmentFlag.AlignTop)
        for color in self.order:
            first = Swatch(color, 25)
            first.setToolTip("还原 " + color.upper())
            first.clicked.connect(lambda c=False, key=color: self.set(key, key))
            chip = Swatch(color, 26)
            chip.setToolTip("修改映射颜色")
            chip.clicked.connect(lambda c=False, key=color: self.pick(key))
            origin = label(color.upper(), "mono")
            origin.setFixedWidth(65)
            mapped = label(color.upper(), "mono")
            mapped.setFixedWidth(65)
            n = label(f"{self.freq[color]:,}", "tiny")
            n.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            n.setMinimumWidth(36)
            eye = tool("eye", "保留 / 移除该颜色", lambda key=color: self.toggle(key), 27, px=15)
            restore = tool("reload", "还原该色", lambda key=color: self.set(key, key), 26, px=14)
            self.lines[color] = (chip, mapped, eye, restore)
            stack.addWidget(row(first, origin, 6, chip, mapped, (n, 1), eye, restore, gap=5))
        controls.addWidget(scroll(body), 1)
        self.limit = spin(1, len(self.order), min(6, len(self.order)), width=60)
        controls.addWidget(separator())
        controls.addWidget(
            row(
                label("颜色上限", "muted"),
                self.limit,
                btn("自动限色", self.reduce, h=29),
                None,
                btn("灰阶", self.grayscale, role="flat", h=29),
            )
        )
        main.addWidget(right)
        lay.addWidget(separator())
        self.ok = btn("应用颜色", self.accept, role="primary", h=33)
        lay.addWidget(
            row(
                self.status,
                None,
                btn("全部还原", self.reset, role="flat", h=32),
                btn("取消", self.reject, role="flat", h=32),
                self.ok,
            )
        )
        self.delay = QTimer(self, singleShot=True, interval=60)
        self.delay.timeout.connect(self.render)
        self.sync()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "delay"):
            self.schedule()

    def schedule(self, *args):
        if hasattr(self, "delay"):
            self.delay.start()

    def set(self, key, value):
        self.colors[key] = value
        self.sync()

    def pick(self, key):
        value = get_color(self, self.colors[key] or key, "替换 " + key.upper())
        if value:
            self.set(key, value)

    def toggle(self, key):
        self.set(key, None if self.colors[key] else key)

    def reduce(self):
        current = Counter()
        for k, v in self.colors.items():
            if v:
                current[v] += self.weights[k]
        if current:
            mapping = reduced(current, self.limit.value())
            self.colors = {k: mapping.get(c, c) for k, c in self.colors.items()}
            self.sync()

    def grayscale(self):
        for key, entry in self.colors.items():
            if entry:
                r, g, b, _ = QColor(entry).getRgb()
                value = round(0.2126 * r + 0.7152 * g + 0.0722 * b)
                self.colors[key] = QColor(value, value, value).name()
        self.sync()

    def reset(self):
        self.colors = dict(zip(self.order, self.order))
        self.sync()

    def sync(self):
        from .icons import icon

        for k, (chip, text, eye, restore) in self.lines.items():
            c = self.colors[k]
            chip.set_color(c)
            text.setText(c.upper() if c else "移除")
            eye.setIcon(icon("eye" if c else "hidden"))
            restore.setEnabled(k != c)
        count = len(set(v for v in self.colors.values() if v))
        self.status.setText(f"{len(self.order)} 色   →   {count} 色")
        self.ok.setEnabled(count > 0 and any(k != v for k, v in self.colors.items()))
        self.schedule()

    def render(self, original=False):
        self.delay.stop()
        items, ids = remap(self.doc.scene, self.ids, {} if original else self.colors)
        if self.isolate.isChecked():
            paint = [items[k] for k in ids]
            area = union_rects(self.doc.items[k].extents() for k in self.ids)
        else:
            paint = [s for s in items if s.visible]
            area = self.doc.scene.artboard()
        scale = min(
            (self.preview.width() - 8) / max(0.001, area.width()),
            (self.preview.height() - 8) / max(0.001, area.height()),
        )
        image = rasterize(
            paint,
            area.width(),
            area.height(),
            area.topLeft(),
            scale,
            "#303944" if self.dark.isChecked() else "#f5f6f8",
        )
        self.preview.setPixmap(QPixmap.fromImage(image))

    def accept(self):
        if self.ok.isEnabled():
            self.output = remap(self.doc.scene, self.ids, self.colors)
            super().accept()
