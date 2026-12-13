"""Native widgets and a compact, keyboard-friendly inspector theme."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import ACCENT, LIGHT, MUTED, TEXT, icon, pix
from .theme import CSS


def install_style(app):
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(13)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    palette = QPalette()
    for role, color in {
        "Window": "#25282d",
        "WindowText": "#e1e1e1",
        "Base": "#171717",
        "AlternateBase": "#292929",
        "Text": TEXT,
        "Button": "#333333",
        "ButtonText": TEXT,
        "BrightText": "#ffffff",
        "Link": ACCENT,
        "Highlight": "#875034",
        "HighlightedText": "#ffffff",
        "ToolTipBase": "#343434",
        "ToolTipText": LIGHT,
        "PlaceholderText": "#898989",
        "Mid": "#464646",
        "Dark": "#121212",
        "Light": "#4a4a4a",
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(CSS)


def frame(name="panel"):
    w = QFrame()
    w.setObjectName(name)
    return w


def layout(cls, parent=None, gap=6, margins=0):
    lay = cls(parent) if parent is not None else cls()
    lay.setSpacing(gap)
    if isinstance(margins, int):
        margins = (margins,) * 4
    lay.setContentsMargins(*margins)
    return lay


def vbox(parent=None, gap=6, margins=0):
    return layout(QVBoxLayout, parent, gap, margins)


def hbox(parent=None, gap=6, margins=0):
    return layout(QHBoxLayout, parent, gap, margins)


def row(*widgets, gap=7):
    w = QWidget()
    lay = hbox(w, gap)
    for obj in widgets:
        if isinstance(obj, int):
            lay.addSpacing(obj)
        elif obj is None:
            lay.addStretch(1)
        elif isinstance(obj, tuple):
            lay.addWidget(*obj)
        else:
            lay.addWidget(obj)
    return w


def separator(vertical=False, extent=0):
    w = frame("rule")
    if vertical:
        w.setFixedWidth(1)
        if extent:
            w.setFixedHeight(extent)
    else:
        w.setFixedHeight(1)
    return w


def label(text, role="", wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setObjectName(role)
    w.setWordWrap(wrap)
    if wrap:
        w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return w


def btn(text, callback=None, symbol=None, role="", h=31, tip=None):
    w = QPushButton(text)
    w.setAutoDefault(False)
    w.setObjectName(role)
    w.setFixedHeight(h)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    if callback:
        w.clicked.connect(lambda checked=False: callback())
    if symbol:
        w.setIcon(icon(symbol, "#241e1a" if role == "primary" else TEXT))
        w.setIconSize(QSize(16, 16))
    if tip:
        w.setToolTip(tip)
    return w


def tool(symbol, tip, callback=None, size=31, role="flat", px=17, check=False):
    w = QToolButton()
    w.setObjectName(role)
    w.setToolTip(tip)
    w.setAccessibleName(tip)
    w.setCursor(Qt.CursorShape.PointingHandCursor)
    w.setFixedSize(size, size)
    w.setIconSize(QSize(px, px))
    w.setIcon(icon(symbol))
    w.setCheckable(check)
    w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if callback:
        w.clicked.connect(lambda checked=False: callback())
    return w


def scroll(child):
    s = QScrollArea()
    s.setFrameShape(QFrame.Shape.NoFrame)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    s.setWidgetResizable(True)
    s.setWidget(child)
    return s


def check(text, callback=None, value=False):
    box = Tick(text)
    box.setChecked(value)
    box.setMinimumHeight(22)
    box.setCursor(Qt.CursorShape.PointingHandCursor)
    if callback:
        box.toggled.connect(callback)
    return box


class Tick(QCheckBox):
    def paintEvent(self, event):
        q = QPainter(self)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = (self.height() - 15) / 2
        on = self.isChecked()
        q.setBrush(QColor(ACCENT if on else "#171717"))
        q.setPen(QPen(QColor(ACCENT if on or self.hasFocus() else "#686868"), 1.2))
        q.drawRoundedRect(QRectF(1, y, 15, 15), 2, 2)
        if on:
            q.drawPixmap(2, round(y + 1), pix("tick", 13, "#201915"))
        q.setPen(QColor("#dedede" if self.isEnabled() else "#767676"))
        q.drawText(
            QRectF(23, 0, self.width() - 23, self.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.text(),
        )
        q.end()

    def hitButton(self, pos):
        return self.rect().contains(pos)


class Combo(QComboBox):
    def __init__(self, items=(), h=31, parent=None):
        super().__init__(parent)
        self.setFixedHeight(h)
        self.setMaxVisibleItems(18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        for x in items:
            if isinstance(x, tuple):
                self.addItem(*x)
            else:
                self.addItem(x)

    def choose(self, data):
        with QSignalBlocker(self):
            self.setCurrentIndex(max(0, self.findData(data)))

    def paintEvent(self, e):
        super().paintEvent(e)
        q = QPainter(self)
        q.drawPixmap(self.width() - 22, (self.height() - 14) // 2, pix("collapse", 14, MUTED))
        q.end()

    def wheelEvent(self, e):
        e.ignore()


class Scrubber(QObject):
    """Horizontal numeric drag with a fine and a coarse gear.

    A label always handles a left drag. Editors reserve plain left drag for
    text selection. Keep keyboard and mouse text editing completely native.
    """

    def __init__(self, host, number, default=None):
        super().__init__(host)
        self.number = number
        self.default = default
        self.start = None
        self.coarse = Qt.KeyboardModifier.ControlModifier
        self.fine = Qt.KeyboardModifier.ShiftModifier
        self.active = None
        if default is not None:
            host.setCursor(Qt.CursorShape.SizeHorCursor)
        host.installEventFilter(self)

    def finish(self, host):
        if self.start is not None:
            self.start = None
            self.active = None
            host.setCursor(self.saved_cursor)
            self.number.editingFinished.emit()

    def eventFilter(self, host, event):
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if not self.number.isEnabled() or self.number.isReadOnly():
                return False
            label_mode = self.default is not None
            if event.button() == Qt.MouseButton.LeftButton:
                if not label_mode and not event.modifiers() & Qt.KeyboardModifier.AltModifier:
                    return False
            elif event.button() != Qt.MouseButton.MiddleButton:
                return False
            if label_mode and kind == QEvent.Type.MouseButtonDblClick:
                self.finish(host)
                self.number.setValue(self.default)
                return True
            self.active = event.button()
            self.saved_cursor = host.cursor()
            self.start = (event.globalPosition().x(), self.number.value())
            host.setCursor(Qt.CursorShape.SizeHorCursor)
            return True
        if self.start is None:
            return False
        if kind == QEvent.Type.MouseMove:
            if not event.buttons() & self.active:
                self.finish(host)
                return True
            x, value = self.start
            step = 0.1 if isinstance(self.number, QDoubleSpinBox) else 1.0
            factor = (
                0.1 if event.modifiers() & self.fine else (10.0 if event.modifiers() & self.coarse else 1.0)
            )
            v = value + (event.globalPosition().x() - x) * step * factor
            self.number.setValue(v if isinstance(self.number, QDoubleSpinBox) else round(v))
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == self.active:
            self.finish(host)
            return True
        if kind in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.UngrabMouse):
            self.finish(host)
        return False


class SpinMixin:
    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()

    def focusInEvent(self, e):
        super().focusInEvent(e)
        QTimer.singleShot(0, self.selectAll)


class Spin(SpinMixin, QSpinBox):
    pass


class DSpin(SpinMixin, QDoubleSpinBox):
    pass


def spin(low, high, default=0, decimals=0, suffix="", prefix="", width=0, h=30):
    w = DSpin() if decimals else Spin()
    if decimals:
        w.setDecimals(decimals)
    w.setRange(low, high)
    w.setValue(default)
    w.setSuffix(suffix)
    w.setPrefix(prefix)
    w.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    w.scrubber = Scrubber(w.lineEdit(), w)
    w.setToolTip("按 Alt 拖动数值或按住鼠标中键横拖，Shift 微调，Ctrl 加速")
    w.setKeyboardTracking(False)
    w.setFixedHeight(h)
    w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    if width:
        w.setFixedWidth(width)
    else:
        w.setMinimumWidth(0)
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    return w


class Slider(QSlider):
    def wheelEvent(self, e):
        e.ignore()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            v = QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), round(e.position().x()) - 6, max(1, self.width() - 12)
            )
            self.setValue(v)
            self.setSliderDown(True)
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.isSliderDown():
            self.setValue(
                QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(), round(e.position().x()) - 6, max(1, self.width() - 12)
                )
            )
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self.setSliderDown(False)
        super().mouseReleaseEvent(e)


class Range(QWidget):
    change = Signal(int)

    def __init__(self, text, low, high, value, suffix="", tip=""):
        super().__init__()
        self.label = label(text, "muted")
        self.label.setFixedWidth(58)
        self.slider = Slider(Qt.Orientation.Horizontal)
        self.slider.setRange(low, high)
        self.slider.setValue(value)
        self.slider.setAccessibleName(text)
        self.slider.setMinimumWidth(35)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.number = spin(low, high, value, suffix=suffix, width=57, h=28)
        self.number.setAccessibleName(text)
        self.scrubber = Scrubber(self.label, self.number, value)
        self.label.setToolTip((tip + "\n" if tip else "") + "横拖调整，Shift 微调，Ctrl 加速，双击还原")
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.slider.valueChanged.connect(self.number.setValue)
        self.number.valueChanged.connect(self.slider.setValue)
        self.number.valueChanged.connect(self.change)
        lay = hbox(self, 8)
        lay.addWidget(self.label)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.number)
        if tip:
            self.setToolTip(tip)

    def set(self, v):
        # Set both without signalling on document or preset changes.
        with QSignalBlocker(self.number), QSignalBlocker(self.slider):
            self.number.setValue(v)
            self.slider.setValue(self.number.value())

    def set_default(self, value):
        self.scrubber.default = value

    def value(self):
        return self.number.value()


class Segments(QFrame):
    changed = Signal(str)

    def __init__(self, items, tab=False, h=28):
        super().__init__()
        self.setObjectName("toolbar" if tab else "segments")
        lay = hbox(self, 1 if not tab else 0, 0 if tab else 3)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for i, (key, text) in enumerate(items):
            b = btn(text, role="tab" if tab else "segment", h=h)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.group.addButton(b)
            b.clicked.connect(lambda checked, k=key: self.changed.emit(k))
            self.buttons[key] = b
            lay.addWidget(b, 1)
            if i == 0:
                b.setChecked(True)

    def set(self, key):
        self.buttons[key].setChecked(True)

    def key(self):
        return next((k for k, b in self.buttons.items() if b.isChecked()), None)


class Swatch(QPushButton):
    def __init__(self, value=None, size=25, roundness=2):
        super().__init__()
        self.value = value
        self.corner = roundness
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAutoDefault(False)
        self.marked = False
        self.set_color(value)

    def set_color(self, value):
        self.value = value
        self.setToolTip((value or "无").upper())
        self.setAccessibleName(self.toolTip())
        self.update()

    def paintEvent(self, e):
        q = QPainter(self)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        q.setPen(QPen(QColor("#797979"), 1))
        q.setBrush(QColor(self.value or "#f0f1f2"))
        q.drawRoundedRect(r, self.corner, self.corner)
        if not self.value:
            q.setPen(QPen(QColor("#fb4a52"), 2))
            q.drawLine(r.bottomLeft() + QPointF(1, -1), r.topRight() + QPointF(-1, 1))
        if self.underMouse() or self.hasFocus() or self.marked:
            q.setBrush(Qt.BrushStyle.NoBrush)
            q.setPen(QPen(QColor(ACCENT if self.marked else "#ffffff"), 1.5))
            q.drawRoundedRect(r.adjusted(-0.5, -0.5, 0.5, 0.5), self.corner, self.corner)
        q.end()


class ColorField(QWidget):
    changed = Signal()

    def __init__(self, hue=False):
        super().__init__()
        self.hue_only = hue
        self.h = 0.48
        self.s = 0.67
        self.v = 0.85
        self.setFixedSize(21 if hue else 275, 177)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def paintEvent(self, e):
        q = QPainter(self)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        if self.hue_only:
            grad = QLinearGradient(r.topLeft(), r.bottomLeft())
            for i in range(7):
                grad.setColorAt(i / 6, QColor.fromHsvF(i / 6, 1, 1))
            q.fillRect(r, grad)
            y = r.top() + r.height() * self.h
            for width, col in [(3, "#172026"), (1.5, "#fff")]:
                q.setPen(QPen(QColor(col), width))
                q.drawRect(QRectF(1.5, y - 2, self.width() - 3, 4))
        else:
            sat = QLinearGradient(r.topLeft(), r.topRight())
            sat.setColorAt(0, QColor("#fff"))
            sat.setColorAt(1, QColor.fromHsvF(self.h, 1, 1))
            q.fillRect(r, sat)
            val = QLinearGradient(r.topLeft(), r.bottomLeft())
            val.setColorAt(0, QColor(0, 0, 0, 0))
            val.setColorAt(1, QColor("#000"))
            q.fillRect(r, val)
            pos = QPointF(r.left() + self.s * r.width(), r.top() + (1.0 - self.v) * r.height())
            for width, col in [(3.5, "#172026"), (1.9, "#ffffff")]:
                q.setPen(QPen(QColor(col), width))
                q.drawEllipse(pos, 5.2, 5.2)
        q.end()

    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            x = min(1.0, max(0.0, (e.position().x() - 2) / (self.width() - 4)))
            y = min(1.0, max(0.0, (e.position().y() - 2) / (self.height() - 4)))
            if self.hue_only:
                self.h = y
            else:
                self.s, self.v = x, 1.0 - y
            self.changed.emit()
            self.update()


CHIPS = [
    "#ffffff",
    "#151a22",
    "#737d89",
    "#ea4248",
    "#fa8740",
    "#ffc15c",
    "#afda79",
    "#199b87",
    "#267bdd",
    "#8259dd",
    "#e7659a",
    "#513a35",
]


class ColorDialog(QDialog):
    def __init__(self, current, parent=None, title="选择颜色"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        lay = vbox(self, 12, 17)
        self.sv = ColorField()
        self.hue = ColorField(True)
        lay.addWidget(row(self.sv, self.hue, gap=9))
        self.old = Swatch(current, 30)
        self.preview = Swatch(current, 30)
        self.hex = QLineEdit()
        self.hex.setMaxLength(7)
        self.hex.setFixedHeight(31)
        self.hex.setMinimumWidth(85)
        self.hex.setAccessibleName("十六进制色值")
        lay.addWidget(row(self.old, label("→", "muted"), self.preview, None, label("HEX", "muted"), self.hex))
        self.rgb = [spin(0, 255, 0, prefix=k + "  ", width=94) for k in "RGB"]
        lay.addWidget(row(*self.rgb, gap=9))
        palette = []
        for color in CHIPS:
            chip = Swatch(color, 22, 4)
            chip.clicked.connect(lambda on=False, c=color: self.set_color(c))
            palette.append(chip)
        lay.addWidget(row(*palette, gap=3))
        ok = btn("确定", self.accept, role="primary", h=33)
        ok.setDefault(True)
        lay.addWidget(row(None, btn("取消", self.reject, h=33), ok))
        self.sv.changed.connect(self._field)
        self.hue.changed.connect(self._field)
        self.hex.textEdited.connect(self._input)
        for s in self.rgb:
            s.valueChanged.connect(self._rgb)
        self.old.clicked.connect(lambda: self.set_color(current))
        self.set_color(current or "#178875")
        self.setFixedSize(self.sizeHint())

    def set_color(self, color, field=True, writing=False):
        c = QColor(color or "#178875")
        if not c.isValid():
            return
        if field:
            h, s, v, _ = c.getHsvF()
            if h >= 0:
                self.sv.h = self.hue.h = h
            self.sv.s, self.sv.v = s, v
            self.hue.update()
            self.sv.update()
        self.value = c.name()
        self.preview.set_color(self.value)
        if not writing:
            self.hex.setText(c.name().upper())
        for widget, v in zip(self.rgb, c.getRgb()[:3]):
            with QSignalBlocker(widget):
                widget.setValue(v)

    def _field(self):
        self.sv.h = self.hue.h
        self.sv.update()
        self.set_color(QColor.fromHsvF(self.sv.h, self.sv.s, self.sv.v), False)

    def _input(self, text):
        text = text.lstrip("#")
        if len(text) == 6:
            self.set_color("#" + text, True, True)

    def _rgb(self):
        self.set_color(QColor(*(s.value() for s in self.rgb)))

    def accept(self):
        text = "#" + self.hex.text().strip().lstrip("#")
        if len(text) not in (4, 7) or not QColor(text).isValid():
            self.hex.setFocus()
            self.hex.selectAll()
            return
        self.set_color(text)
        super().accept()


def get_color(parent, current, title="选择颜色"):
    d = ColorDialog(current, parent, title)
    result = d.value if d.exec() else None
    d.deleteLater()
    return result
