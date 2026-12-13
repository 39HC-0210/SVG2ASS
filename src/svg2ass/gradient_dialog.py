"""Create editable, ASS-compatible colour bands from selected fills."""

from __future__ import annotations

import math
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QDialog

from .budget import counts
from .geometry import Matrix, P, union_rects
from .paint import bands
from .storage import rasterize
from .widgets import Segments, Swatch, btn, check, get_color, label, row, separator, spin, tool, vbox


class GradientDialog(QDialog):
    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("渐变色带  ·  SVG2ASS")
        self.setMinimumWidth(462)
        self.items = items
        self.output = {}
        self.bounds = union_rects(item.bounds for item in items.values())
        first = next(iter(items.values()))
        base = QColor(first.fill or "#207587")
        end = QColor("#6ee4c6" if base.lightness() < 132 else "#4769e9")
        if abs(base.red() - end.red()) + abs(base.green() - end.green()) + abs(base.blue() - end.blue()) < 63:
            end = QColor("#ee9674")
        self.delay = QTimer(self, singleShot=True, interval=90)
        self.delay.timeout.connect(self.preview)
        lay = vbox(self, 10, 18)
        self.info = label("", "tiny")
        lay.addWidget(row(label("渐变色带", "title"), None, self.info))
        self.thumb = label("")
        self.thumb.setFixedSize(448, 185)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet("background:#161616;border-radius:6px")
        lay.addWidget(self.thumb)
        self.mode = Segments([("linear", "线性"), ("radial", "径向")], h=31)
        self.mode.set("linear")
        self.mode.changed.connect(self.schedule)
        lay.addWidget(self.mode)
        self.a = Swatch(base.name(), 30)
        self.b = Swatch(end.name(), 30)
        self.a.clicked.connect(lambda: self.pick(self.a))
        self.b.clicked.connect(lambda: self.pick(self.b))
        self.a_text = label("", "mono")
        self.b_text = label("", "mono")
        lay.addWidget(
            row(
                self.a,
                self.a_text,
                None,
                tool("swap", "交换两个颜色", self.swap, 30),
                None,
                self.b_text,
                self.b,
            )
        )
        self.steps = spin(2, 96, 16, width=85)
        self.angle = spin(-360, 360, 0, 1, suffix="°", width=106)
        self.angle.setWrapping(True)
        self.steps.setAccessibleName("色阶数")
        self.angle.setAccessibleName("线性渐变角度")
        self.steps.valueChanged.connect(self.schedule)
        self.angle.valueChanged.connect(self.schedule)
        lay.addWidget(row(label("色阶", "muted"), self.steps, None, label("方向", "muted"), self.angle))
        self.single = check("多个对象共用一个渐变范围", self.schedule, True)
        self.single.setVisible(len(items) > 1)
        lay.addWidget(self.single)
        lay.addWidget(
            label(
                "每一阶都会变为独立的实色路径。建议先尝试 8 至 24 阶。描边单独保留，确认后可以撤销。",
                "tiny",
                True,
            )
        )
        lay.addWidget(separator())
        self.ok = btn("生成色带", self.accept, role="primary", h=34)
        self.ok.setDefault(True)
        lay.addWidget(row(None, btn("取消", self.reject, role="flat", h=34), self.ok))
        self.preview()

    def pick(self, swatch):
        value = get_color(self, swatch.value, "色带颜色")
        if value:
            swatch.set_color(value)
            self.schedule()

    def swap(self):
        a, b = self.a.value, self.b.value
        self.a.set_color(b)
        self.b.set_color(a)
        self.schedule()

    def schedule(self, *args):
        self.delay.start()

    def create(self):
        a, b = QColor(self.a.value), QColor(self.b.value)
        stops = [(0.0, a.getRgb()[:3], 1.0), (1.0, b.getRgb()[:3], 1.0)]
        count = self.steps.value()
        radial = self.mode.key() == "radial"
        if (
            count * len(self.items) > 3000
            or sum(s.path.elementCount() for s in self.items.values()) * count > 1000000
        ):
            raise ValueError("色带过多，请减少色阶或选中更少对象")
        angle = math.radians(self.angle.value())
        direction = P(math.cos(angle), math.sin(angle))
        out = {}
        for key, item in self.items.items():
            r = self.bounds if self.single.isChecked() else item.bounds
            center = r.center()
            if radial:
                to_scene = Matrix().translate(center.x(), center.y()).scale(r.width() / 2, r.height() / 2)
            else:
                length = abs(r.width() * direction.x()) + abs(r.height() * direction.y())
                vector = direction * length
                start = center - vector / 2
                to_scene = Matrix(vector.x(), vector.y(), -vector.y(), vector.x(), start.x(), start.y())
            layers = bands(item.path, stops, to_scene, radial, count=count, opacity=item.opacity, name="色带")
            if not layers:
                continue
            layers = [replace(s, group=item.group) for s in layers]
            if item.stroke:
                edge = replace(item, fill=None, outside=False, width=item.width * (2 if item.outside else 1))
                layers.insert(0 if item.outside else len(layers), edge)
            out[key] = layers
        return out

    def preview(self):
        self.delay.stop()
        self.a_text.setText(self.a.value.upper())
        self.b_text.setText(self.b.value.upper())
        self.angle.setEnabled(self.mode.key() == "linear")
        self.output = {}
        self.ok.setEnabled(False)
        try:
            output = self.create()
            art = [s for v in output.values() for s in v]
            if not art:
                raise ValueError("请选择至少一个有面积的填充对象")
            r = union_rects(s.extents() for s in art)
            scale = min(424 / max(0.01, r.width()), 166 / max(0.01, r.height()))
            img = rasterize(art, r.width(), r.height(), r.topLeft(), scale)
            self.thumb.setPixmap(QPixmap.fromImage(img))
            n, points, _ = counts(art)
            self.info.setText(f"{n:,} 面  ·  {points:,} 锚点")
            self.ok.setEnabled(True)
            self.output = output
        except (ValueError, RuntimeError) as e:
            self.info.setText(str(e))
            self.thumb.setText("请调整范围或参数")

    def accept(self):
        if self.delay.isActive():
            self.preview()
        if self.output:
            super().accept()
