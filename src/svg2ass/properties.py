"""Property editor shared by current selection and new shape defaults."""

from __future__ import annotations

import re
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLineEdit, QSizePolicy, QWidget

from .canvas import TOOLS
from .geometry import Matrix, P, around, union_rects
from .icons import icon
from .widgets import (
    CHIPS,
    Range,
    Swatch,
    btn,
    check,
    get_color,
    hbox,
    label,
    row,
    scroll,
    separator,
    spin,
    tool,
    vbox,
)


class ColorRow(QWidget):
    changed = Signal(object)
    active = Signal()

    def __init__(self, title):
        super().__init__()
        self.title = title
        self.chip = Swatch(None, 29)
        self.chip.clicked.connect(self.pick)
        self.hex = QLineEdit()
        self.hex.setFixedHeight(29)
        self.hex.setMaxLength(7)
        self.hex.setMinimumWidth(50)
        self.hex.setAccessibleName(title + "颜色")
        self.hex.editingFinished.connect(self._enter)
        self.disable = tool("none", "移除" + title, self._disable, 27, px=16)
        self.caption = label(title, "muted")
        self.caption.setFixedWidth(45)
        lay = hbox(self, 6)
        lay.addWidget(self.caption)
        lay.addWidget(self.chip)
        lay.addWidget(self.hex, 1)
        lay.addWidget(self.disable)
        self.last = "#232c37"

    def set_value(self, value, mixed=False):
        self.chip.set_color(value)
        if value:
            self.last = value
        self.hex.setText("" if mixed or not value else value.upper())
        self.hex.setPlaceholderText("多种颜色" if mixed else "无")
        self.disable.setToolTip(("移除" if value or mixed else "恢复") + self.title)
        self.disable.setIcon(icon("none" if value or mixed else "plus"))

    def pick(self):
        color = get_color(self, self.chip.value or self.last, self.title + "颜色")
        if color:
            self.changed.emit(color)

    def _disable(self):
        self.changed.emit(None if self.chip.value or self.hex.placeholderText() == "多种颜色" else self.last)

    def _enter(self):
        val = "#" + self.hex.text().strip().lstrip("#")
        if re.fullmatch("#[a-fA-F0-9]{3}(?:[a-fA-F0-9]{3})?", val):
            value = QColor(val).name()
            if value != self.chip.value:
                self.changed.emit(value)
            else:
                self.hex.setText(value.upper())
        else:
            self.set_value(self.chip.value)


class Properties(QWidget):
    gradientRequest = Signal()
    recolorRequest = Signal()
    alert = Signal(str)

    def __init__(self, doc, canvas):
        super().__init__()
        self.doc = doc
        self.canvas = canvas
        self._loading = True
        self._bounds = None
        self._selecting = False
        w = QWidget()
        self.lay = vbox(w, 16, (18, 19, 18, 19))
        self.lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroller = scroll(w)
        vbox(self, 0).addWidget(self.scroller)
        self._header()
        self._transform()
        self._node()
        self._tool_settings()
        self._appearance()
        self._arrange()
        self._reference()
        self.lay.addStretch()
        self._loading = False
        self._refresh_timer = QTimer(self, singleShot=True, interval=0)
        self._refresh_timer.timeout.connect(self.refresh)
        doc.selectionChanged.connect(self.queue)
        canvas.toolChanged.connect(self.queue)
        canvas.styleChanged.connect(self.queue)
        canvas.nodeChanged.connect(self.queue)
        canvas.gestureChanged.connect(self.queue)
        self.refresh()

    def queue(self, *args):
        self._refresh_timer.start()

    def _header(self):
        self.board_block = QWidget()
        box = vbox(self.board_block, 10)
        box.addWidget(row(label("画板尺寸", "section"), None, label("像素", "tiny")))
        self.board_w = spin(1, 100000, 1280, prefix="W   ")
        self.board_h = spin(1, 100000, 720, prefix="H   ")
        self.board_w.editingFinished.connect(self.resize_board)
        self.board_h.editingFinished.connect(self.resize_board)
        self.board_w.setAccessibleName("画板宽度")
        self.board_h.setAccessibleName("画板高度")
        box.addWidget(
            row((self.board_w, 1), (self.board_h, 1), tool("swap", "交换画板宽高", self.swap_size, 28))
        )
        self.paper = Swatch("#ffffff", 26)
        self.paper.clicked.connect(self.set_paper)
        self.transparent = check("透明", self.toggle_transparent)
        box.addWidget(row(label("画板底色", "muted"), self.paper, None, self.transparent))
        box.addWidget(separator())
        self.lay.addWidget(self.board_block)
        self.selection = QWidget()
        info = vbox(self.selection, 7)
        self.name = label("", "section")
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.count = label("", "count")
        self.delete = tool("clear", "删除对象  Delete", self.doc.delete, 28, px=16)
        info.addWidget(row((self.name, 1), self.count, self.delete))
        self.lay.addWidget(self.selection)

    def _transform(self):
        self.trans_block = QWidget()
        lay = vbox(self.trans_block, 8)
        self.pos = {}
        for name, title in (("x", "水平位置"), ("y", "垂直位置"), ("w", "宽度"), ("h", "高度")):
            s = spin(-1000000 if name in "xy" else 0, 1000000, 0, 2, prefix=name.upper() + "   ")
            s.setAccessibleName(title)
            s.setToolTip(title + "，单位为画板像素")
            s.editingFinished.connect(lambda k=name: self._geometry(k))
            self.pos[name] = s
        self.keep = tool("link", "锁定宽高比", size=28, check=True)
        self.keep.setChecked(True)
        self.keep.setToolTip("等比缩放")
        lay.addWidget(
            row(
                (self.pos["x"], 1),
                (self.pos["y"], 1),
                tool("fit", "缩放至选区  Shift+1", lambda: self.canvas.fit(True), 28),
            )
        )
        lay.addWidget(row((self.pos["w"], 1), (self.pos["h"], 1), self.keep))
        self.angle = spin(-360, 360, 0, 1, suffix="°")
        self.angle.setToolTip("按回车应用相对旋转")
        self.angle.setAccessibleName("相对旋转角度")
        self.angle.editingFinished.connect(self.rotate)
        lay.addWidget(
            row(
                label("旋转", "muted"),
                (self.angle, 1),
                tool("rotate", "顺时针 90°", lambda: self.rotate(90), 28),
                tool("flipx", "水平翻转", lambda: self.flip(True), 28),
                tool("flipy", "垂直翻转", lambda: self.flip(False), 28),
                gap=5,
            )
        )
        lay.addWidget(separator())
        self.lay.addWidget(self.trans_block)

    def _node(self):
        self.node_block = QWidget()
        lay = vbox(self.node_block, 7)
        self.node_status = label("", "tiny")
        lay.addWidget(row(label("锚点", "section"), None, self.node_status))
        self.node_x = spin(-1000000, 1000000, 0, 2, prefix="X   ")
        self.node_y = spin(-1000000, 1000000, 0, 2, prefix="Y   ")
        self.node_x.editingFinished.connect(lambda: self._move_anchor("x"))
        self.node_y.editingFinished.connect(lambda: self._move_anchor("y"))
        self.node_xy = row((self.node_x, 1), (self.node_y, 1))
        lay.addWidget(self.node_xy)
        self.node_buttons = []
        for group in [
            [("smooth", "平滑"), ("corner", "角点"), ("delete", "删点")],
            [("curve", "后段转曲"), ("line", "后段转直")],
            [("reverse", "反向"), ("close", "开闭切换")],
        ]:
            buttons = []
            for key, title in group:
                b = btn(title, lambda k=key: self.canvas.node_action(k), h=28)
                buttons.append((b, 1))
                if key not in ("reverse", "close"):
                    self.node_buttons.append(b)
            lay.addWidget(row(*buttons))
        lay.addWidget(separator())
        self.lay.addWidget(self.node_block)

    def _tool_settings(self):
        self.tool_block = QWidget()
        lay = vbox(self.tool_block, 8)
        self.tool_header = label("", "section")
        lay.addWidget(self.tool_header)
        self.rounding = spin(0, 50000, 0, 1, suffix=" px", width=100)
        self.rounding.valueChanged.connect(lambda v: setattr(self.canvas, "radius", v))
        self.round_line = row(label("圆角半径", "muted"), None, self.rounding)
        lay.addWidget(self.round_line)
        self.side = spin(3, 64, 5, width=76)
        self.side.valueChanged.connect(lambda v: setattr(self.canvas, "sides", v))
        self.side_line = row(label("边数 / 角数", "muted"), None, self.side)
        lay.addWidget(self.side_line)
        self.smooth = Range("平滑度", 1, 100, 65)
        self.smooth.change.connect(lambda v: setattr(self.canvas, "smoothing", v))
        lay.addWidget(self.smooth)
        self.brush = spin(0.5, 5000, 30, 1, suffix=" px", width=108)
        self.brush.valueChanged.connect(self._brush_size)
        self.brush_line = row(label("笔刷直径", "muted"), None, self.brush)
        self.brush_note = label("", "tiny", True)
        lay.addWidget(self.brush_line)
        lay.addWidget(self.brush_note)
        self.pen_count = label("", "tiny", True)
        lay.addWidget(self.pen_count)
        self.end_pen = btn("结束", self.canvas.finish_path, h=29)
        self.close_pen = btn("闭合", lambda: self.canvas.finish_path(True), h=29)
        self.back_pen = tool("undo", "退回上一个点", self.canvas.undo_point, 29)
        self.pen_line = row((self.end_pen, 1), (self.close_pen, 1), self.back_pen)
        lay.addWidget(self.pen_line)
        lay.addWidget(separator())
        self.lay.addWidget(self.tool_block)

    def _brush_size(self, v):
        if self._loading or self.canvas.tool not in self.canvas.brush_diameters:
            return
        self.canvas.brush_diameters[self.canvas.tool] = v
        self.canvas.update()

    def _appearance(self):
        self.paint_block = QWidget()
        lay = vbox(self.paint_block, 9)
        self.look = label("外观", "section")
        self.swap = tool("swap", "交换填充和描边  X", self.swap_colors, 26, px=16)
        self.picker = tool("pick", "吸取填充色  I", lambda: self.canvas.switch("pick"), 26)
        self.gradient = tool("gradient", "生成线性或径向渐变色带", self.gradientRequest.emit, 26, px=16)
        self.recolor = tool("palette", "重新着色和限色  Ctrl+Shift+R", self.recolorRequest.emit, 26, px=17)
        lay.addWidget(row(self.look, None, self.recolor, self.gradient, self.swap, self.picker))
        self.fill = ColorRow("填充")
        self.stroke = ColorRow("描边")
        self.fill.changed.connect(lambda c: self.style(fill=c))
        self.stroke.changed.connect(lambda c: self.style(stroke=c))
        lay.addWidget(self.fill)
        lay.addWidget(self.stroke)
        self.sw = spin(0.05, 5000, 3, 2, suffix=" px", width=100, h=28)
        self.sw.setAccessibleName("描边宽度")
        self.sw.editingFinished.connect(self._stroke)
        self.outside = check("外描边", lambda on: self.style(outside=on))
        self.outside.setToolTip("描边置于填充下方，ASS 导出使用原生边框")
        self.sw_line = row(label("线宽", "muted"), self.sw, None, self.outside)
        lay.addWidget(self.sw_line)
        self.opacity = Range("不透明度", 0, 100, 100, "%")
        self.opacity.change.connect(lambda v: self.style(opacity=v / 100))
        lay.addWidget(self.opacity)
        self.palette = QWidget()
        self.chips = hbox(self.palette, 5)
        self.swatches = []
        for i in range(9):
            chip = Swatch(CHIPS[i], 23, 5)
            chip.clicked.connect(lambda on=False, k=i: self._chip(k))
            self.swatches.append(chip)
            self.chips.addWidget(chip)
        self.chips.addStretch()
        lay.addWidget(self.palette)
        self.lay.addWidget(self.paint_block)

    def _arrange(self):
        self.arrange_block = QWidget()
        box = vbox(self.arrange_block, 9)
        box.addWidget(separator())
        self.arrange_more = btn("对齐与顺序", symbol="right", role="flat", h=28)
        self.arrange_more.setCheckable(True)
        self.arrange_more.setStyleSheet("text-align:left;padding-left:0;")
        box.addWidget(self.arrange_more)
        self.arrange_body = QWidget()
        self.arrange_body.hide()
        box.addWidget(self.arrange_body)
        self.arrange_more.toggled.connect(self.arrange_body.setVisible)
        self.arrange_more.toggled.connect(
            lambda active: self.arrange_more.setIcon(icon("collapse" if active else "right"))
        )
        lay = vbox(self.arrange_body, 9)
        aligns = []
        for k, title in [
            ("left", "左对齐"),
            ("hcenter", "水平居中"),
            ("right", "右对齐"),
            ("top", "顶对齐"),
            ("vcenter", "垂直居中"),
            ("bottom", "底对齐"),
        ]:
            aligns.append(tool("align" + k, title, lambda key=k: self.doc.align(key), 34, role="", px=17))
        lay.addWidget(row(*aligns, None, gap=7))
        self.bool_line = row(
            *[
                tool(i, t, lambda mode=m: self._boolean(mode), 33, role="", px=18)
                for i, t, m in (
                    ("unite", "合并", "unite"),
                    ("subtract", "减去顶层", "minus"),
                    ("intersect", "相交", "intersect"),
                    ("xor", "排除重叠", "xor"),
                )
            ],
            (btn("复合路径", lambda: self._boolean("combine"), h=32), 1),
            gap=6,
        )
        lay.addWidget(self.bool_line)
        lay.addWidget(
            row(
                tool("top", "置顶", lambda: self.doc.reorder("top"), 31),
                tool("up", "上移", lambda: self.doc.reorder("up"), 31),
                tool("down", "下移", lambda: self.doc.reorder("down"), 31),
                tool("bottom", "置底", lambda: self.doc.reorder("bottom"), 31),
                (btn("创建副本", self.doc.duplicate, h=29), 1),
                gap=5,
            )
        )
        self.lay.addWidget(self.arrange_block)

    def _reference(self):
        self.ref_block = QWidget()
        lay = vbox(self.ref_block, 9)
        lay.addWidget(separator())
        self.ref_eye = tool("eye", "显示或隐藏参考图", self.toggle_reference, 28, check=True)
        self.ref_title = label("参考图", "section")
        self.ref_text = label("", "tiny")
        self.ref_head = row(self.ref_title, None, self.ref_text, self.ref_eye)
        lay.addWidget(self.ref_head)
        self.ref_opacity = Range("参考浓度", 0, 100, 60, "%")
        self.ref_opacity.change.connect(self._reference_opacity)
        lay.addWidget(self.ref_opacity)
        self.lay.addWidget(self.ref_block)

    def _boolean(self, mode):
        try:
            self.doc.boolean(mode)
        except ValueError as e:
            self.alert.emit(str(e))

    def _chip(self, k):
        from PySide6.QtWidgets import QApplication

        value = self.swatches[k].value
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.style(stroke=value)
        else:
            self.style(fill=value)

    def toggle_reference(self):
        if self.doc.scene.bitmap is not None:
            self.doc.update_scene("切换参考图", show_bitmap=not self.doc.scene.show_bitmap)

    def _reference_opacity(self, v):
        if not self._loading:
            self.doc.update_scene(
                "参考图透明度", merge="ref-opacity", reference_opacity=v / 100, show_bitmap=True
            )

    def resize_board(self):
        if self._loading:
            return
        w, h = self.board_w.value(), self.board_h.value()
        if (w, h) != (self.doc.scene.width, self.doc.scene.height):
            self.doc.update_scene("调整画板", width=w, height=h)
            self.canvas.fit()

    def swap_size(self):
        self.doc.update_scene("交换宽高", width=self.doc.scene.height, height=self.doc.scene.width)
        self.canvas.fit()

    def set_paper(self):
        color = get_color(self, self.doc.scene.paper or "#ffffff", "画板底色")
        if color:
            self.doc.update_scene("画板底色", paper=color)

    def toggle_transparent(self, on):
        if not self._loading:
            self.doc.update_scene("切换透明画板", paper=None if on else "#ffffff")

    def _geometry(self, key):
        if self._loading or not self.doc.editable:
            return
        r = union_rects(self.doc.items[i].bounds for i in self.doc.editable)
        value = self.pos[key].value()
        orig = {"x": r.x(), "y": r.y(), "w": r.width(), "h": r.height()}[key]
        if abs(value - orig) < 0.005:
            return
        if key in ("x", "y"):
            self.doc.transform(
                Matrix.fromTranslate(value - orig if key == "x" else 0, value - orig if key == "y" else 0),
                "位置",
            )
        elif orig > 1e-5 and value > 1e-5:
            s = value / orig
            sx = s if key == "w" or self.keep.isChecked() else 1.0
            sy = s if key == "h" or self.keep.isChecked() else 1.0
            self.doc.transform(around(r.topLeft(), sx, sy), "尺寸")
        else:
            self.refresh()

    def rotate(self, angle=None):
        if self._loading or not self.doc.editable:
            return
        degrees = self.angle.value() if angle is None else angle
        if degrees:
            c = union_rects(self.doc.items[i].bounds for i in self.doc.editable).center()
            self.angle.setValue(0)
            self.doc.transform(around(c, rotation=degrees), "旋转")

    def flip(self, horizontal):
        c = union_rects(self.doc.items[i].bounds for i in self.doc.editable).center()
        self.doc.transform(around(c, -1 if horizontal else 1, 1 if horizontal else -1), "翻转")

    def _move_anchor(self, axis):
        if self._loading or len(self.canvas.nodes) != 1:
            return
        k, i = next(iter(self.canvas.nodes))
        pos = self.canvas.parts[k].nodes[i].p
        d = P(self.node_x.value() - pos.x(), 0) if axis == "x" else P(0, self.node_y.value() - pos.y())
        if abs(d.x()) + abs(d.y()) >= 0.005:
            self.canvas.nudge_nodes(d)

    def _stroke(self):
        if self._loading:
            return
        item = self.doc.items[self.doc.editable[0]] if self.doc.editable else self.canvas.style
        if round(item.width, 2) != self.sw.value():
            self.style(width=self.sw.value())

    def swap_colors(self):
        if self.doc.editable:
            self.doc.patch(
                {
                    i: replace(self.doc.items[i], fill=self.doc.items[i].stroke, stroke=self.doc.items[i].fill)
                    for i in self.doc.editable
                },
                "交换颜色",
            )
        s = self.canvas.style
        self.canvas.style = replace(s, fill=s.stroke, stroke=s.fill)
        self.canvas.styleChanged.emit()
        self.refresh()
        self.canvas.update()

    def style(self, **kw):
        if self._loading:
            return

        def apply(s):
            result = replace(s, **kw)
            if not result.fill and not result.stroke:
                if "fill" in kw:
                    result = replace(result, stroke=s.fill or "#151a22")
                else:
                    result = replace(result, fill=s.stroke or "#151a22")
            return result

        self.canvas.style = apply(self.canvas.style)
        self.canvas.styleChanged.emit()
        if self.doc.editable:
            self.doc.patch(
                {i: apply(self.doc.items[i]) for i in self.doc.editable},
                "更改外观",
                "opacity" if "opacity" in kw else "",
            )
        self.canvas.update()
        self.refresh()

    def refresh(self):
        self._loading = True
        try:
            self._sync()
        finally:
            self._loading = False

    def _sync(self):
        scene = self.doc.scene
        editable = self.doc.editable
        selected = self.doc.selected
        has = bool(selected)
        self.selection.setVisible(has)
        self.trans_block.setVisible(has and self.canvas.tool != "node")
        self.trans_block.setEnabled(bool(editable))
        self.board_block.setVisible(not has)
        self.recolor.setVisible(bool(scene.shapes))
        self.board_w.setValue(scene.width)
        self.board_h.setValue(scene.height)
        self.paper.set_color(scene.paper)
        self.transparent.setChecked(scene.paper is None)
        if selected:
            text = selected[0].name if len(selected) == 1 else "多选对象"
            self.name.setText(self.name.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 150))
            self.name.setToolTip(text)
            self.count.setText(f"{len(selected):,} 项" if editable else "已锁定或隐藏")
            self.delete.setEnabled(bool(editable))
            r = (
                union_rects(self.doc.items[i].bounds for i in editable)
                if editable
                else self.doc.selection_bounds()
            )
            self._bounds = r
            for k, v in zip("xywh", (r.x(), r.y(), r.width(), r.height())):
                if not self.pos[k].hasFocus():
                    self.pos[k].setValue(v)
        t = self.canvas.tool
        show_nodes = t == "node" and self.canvas.node_shape is not None
        self.node_block.setVisible(show_nodes)
        if show_nodes:
            count = len(self.canvas.nodes)
            total = sum(len(p.nodes) for p in self.canvas.parts)
            self.node_status.setText(f"已选 {count} / {total}")
            for b in self.node_buttons:
                b.setEnabled(count > 0)
            self.node_xy.setVisible(count == 1)
            if count == 1:
                k, i = next(iter(self.canvas.nodes))
                pos = self.canvas.parts[k].nodes[i].p
                self.node_x.setValue(pos.x())
                self.node_y.setValue(pos.y())
        is_pen = t in ("pen", "cubic")
        brush = t in self.canvas.brush_diameters
        self.tool_block.setVisible(brush or t in ("pen", "cubic", "pencil", "polygon", "star", "rect"))
        self.brush_line.setVisible(brush)
        self.brush_note.setVisible(brush)
        if brush:
            self.brush.setValue(self.canvas.brush_diameters[t])
            scope = "仅作用于所选对象。" if has else "作用于全部可见且未锁定的对象。"
            text = (
                "拖动调整边缘。按住 Shift 刷过连续锚点，松开去毛边。用 [ ] 调整直径。"
                if t == "pull"
                else "按住 Alt 擦除整个对象。部分擦除会将描边展开。"
            )
            self.brush_note.setText(scope + text)
        self.tool_header.setText(TOOLS[t][0] + "工具")
        self.round_line.setVisible(t == "rect")
        self.side_line.setVisible(t in ("polygon", "star"))
        self.side.setValue(self.canvas.sides)
        self.smooth.setVisible(t == "pencil")
        self.pen_count.setVisible(is_pen)
        self.pen_line.setVisible(is_pen)
        if is_pen:
            n = len(self.canvas.pen_nodes)
            text = f"已放置 {n} 个锚点"
            if t == "cubic" and n:
                text += "    下一点为" + ("控制点 1", "控制点 2", "终点")[len(self.canvas.cubic_controls)]
            self.pen_count.setText(text)
            self.end_pen.setEnabled(n >= 2)
            self.close_pen.setEnabled(n >= 2)
            self.back_pen.setEnabled(n > 0)
        self.paint_block.setEnabled(bool(editable) or not has)
        self.gradient.setVisible(bool(editable))
        self.gradient.setEnabled(any(self.doc.items[i].fill for i in editable))
        obj = self.canvas.style if not selected else selected[0]
        self.look.setText("外观" if selected else "绘图样式")
        varied_fill = any(s.fill != obj.fill for s in selected)
        varied_stroke = any(s.stroke != obj.stroke for s in selected)
        self.fill.set_value(obj.fill, varied_fill)
        self.stroke.set_value(obj.stroke, varied_stroke)
        self.sw_line.setVisible(bool(obj.stroke) or varied_stroke or t in ("line", "pencil", "cubic", "pen"))
        self.sw.setValue(max(0.05, obj.width))
        self.outside.setVisible(bool(obj.fill and obj.stroke))
        self.outside.setChecked(obj.outside)
        self.opacity.set(round(obj.opacity * 100))
        palette = []
        for s in selected or scene.shapes:
            for c in (s.fill, s.stroke):
                if c and c not in palette:
                    palette.append(c)
            if len(palette) >= 9:
                break
        palette.extend(c for c in CHIPS if c not in palette)
        for chip, c in zip(self.swatches, palette):
            chip.set_color(c)
            chip.setToolTip(c.upper() + "  ·  单击填充，Shift 单击描边")
        self.arrange_block.setVisible(bool(editable) and not show_nodes)
        self.bool_line.setVisible(len(editable) > 1)
        self.ref_block.setVisible(scene.bitmap is not None)
        if scene.bitmap is not None:
            self.ref_eye.setChecked(scene.show_bitmap)
            self.ref_eye.setIcon(icon("eye" if scene.show_bitmap else "hidden"))
            self.ref_text.setText(f"{scene.bitmap.width()} × {scene.bitmap.height()}")
            self.ref_opacity.set(round(scene.reference_opacity * 100))
