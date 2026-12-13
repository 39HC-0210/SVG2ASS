"""Small, original vector symbols. Rendered at multiple Windows display scales."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

ACCENT = "#ff8651"
TEXT = "#d3d3d3"
MUTED = "#ababab"
LIGHT = "#f3f3f3"
LINE = "#424242"
BG = "#252525"

LOGO = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<defs><linearGradient id="a" x1="0" y1="0" x2=".8" y2="1" gradientUnits="objectBoundingBox">
<stop stop-color="#ffb571"/><stop offset="1" stop-color="#ef6437"/></linearGradient></defs>
<rect x="1" y="1" width="62" height="62" rx="12" fill="url(#a)"/>
<path fill="none" stroke="#201a18" stroke-width="7.5" stroke-linecap="round"
d="M46 17H29C15 17 13 29 26 31L38 33C51 35 49 47 35 47H19"/>
<path d="M12 40H26V54H12ZM39 10H53V24H39Z" fill="#201a18" stroke="#ff9162" stroke-width="2"/>
<path fill="#ffb487" d="M16.5 44.5H21.5V49.5H16.5ZM43.5 14.5H48.5V19.5H43.5Z"/></svg>"""

# Round joins, a single stroke weight, and consistent optical padding.
D = {
    "inspector": "M3 4H21V20H3ZM14 4V20M17 8H18M17 11H18",
    "viewer": "M3 4H21V20H3ZM3 15H21M3 17.5H21",
    "editing": "M4 19H20M7 16L17 3L22 7L12 18L7 19ZM15 6L19 10M3 4H11M3 8H8",
    "vector": "M3 18C5 10 9 5 18 4M2 17H7V22H2ZM17 2H22V7H17ZM7 4H10V7H7ZM8.5 7V10M15 14L22 21M14 21V14H21",
    "launcher": "M8 17L5 14Q9 4 21 3Q21 15 11 19ZM7 10L3 11L2 15L5 14M11 19L10 22L14 21L15 17M14 8a2 2 0 1 0 .1 .1M5 18L2 21",
    "scan": "M3 8V4H7M17 4H21V8M3 16V20H7M17 20H21V16M7 15L11 10L14 14L17 11M2 12H22",
    "target": "M7 8L3 12L7 16M17 8L21 12L17 16M14 5L10 19",
    "perspective": "M5 5H9V9H5ZM16 2H20V6H16ZM16 18H20V22H16ZM3 15H7V19H3ZM9 6L16 4M18 6V18M16 20L7 18M5 15L6 9M9 12L15 12",
    "bookmark": "M6 20.5V5Q6 3 8 3H16Q18 3 18 5V20.5L12 16.5Z M9.5 9H14.5 M12 6.5V11.5",
    "select": "M5 3 20 13 12.8 14.1 9 21Z",
    "node": "M5 17C6 10 10 6 17 5M3 17H7V21H3ZM17 3H21V7H17ZM10 10H14V14H10Z",
    "pen": "M4 20 6 9 16 5 20 9 16 18ZM4 20 11 13M11 13a2 2 0 1 0 2.83-2.83A2 2 0 0 0 11 13ZM15 4 17 2 22 7 20 9",
    "cubic": "M4 18C4 2 20 22 20 6 M4 16V6M20 8V18M2 16H6V20H2ZM18 4H22V8H18ZM2.6 5a1.4 1.4 0 1 0 2.8 0a1.4 1.4 0 1 0-2.8 0M18.6 19a1.4 1.4 0 1 0 2.8 0a1.4 1.4 0 1 0-2.8 0",
    "pencil": "M4 16 16 4Q18 2 20 4T20 8L8 20 3 21ZM14 6 18 10M4 16 8 20",
    "line": "M5 19 19 5M3 17H7V21H3ZM17 3H21V7H17Z",
    "rect": "M5 5H19Q21 5 21 7V17Q21 19 19 19H5Q3 19 3 17V7Q3 5 5 5Z",
    "ellipse": "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0Z",
    "polygon": "M12 2.5 21 9 17.5 20H6.5L3 9Z",
    "star": "M12 2.5 15 8.6 21.5 9.5 16.7 14.2 17.9 21 12 17.7 6.1 21 7.3 14.2 2.5 9.5 9 8.6Z",
    "pick": "M13 7 17 3Q19 1 21 3T21 7L17 11M10 6 18 14M12 8 4 16 3 21 8 20 16 12Z",
    "region": "M8 4H5Q3 4 3 6V9M16 4H19Q21 4 21 6V9M3 15V18Q3 20 5 20H8M21 15V18Q21 20 19 20H16M8 8H16V16H8Z",
    "hand": "M6 13V6a1.75 1.75 0 0 1 3.5 0v5-7a1.75 1.75 0 0 1 3.5 0v7-6a1.75 1.75 0 0 1 3.5 0v7-4a1.75 1.75 0 0 1 3.5 0v7q0 6-6 7h-3Q8 22 6 19L2 13q-1-2 1-3Z",
    "undo": "M9 5 3 11 9 17M4 11H15Q21 11 21 18V19",
    "redo": "M15 5 21 11 15 17M20 11H9Q3 11 3 18V19",
    "folder": "M3 18V6Q3 4 5 4H10L12.5 7H20Q21 7 21 9V11M3 19 6 11H22L19 20H4Z",
    "new": "M5 20V4Q5 2 7 2H14L19 7V20Q19 22 17 22H7Q5 22 5 20ZM14 2V7H19M8.5 14H15.5M12 10.5V17.5",
    "save": "M5 3H16L21 8V19Q21 21 19 21H5Q3 21 3 19V5Q3 3 5 3ZM8 3V9H16V3M7 20V14H17V20",
    "import": "M4 4H14M4 4V20H20V10M12 12 21 3M14 3H21V10",
    "image": "M5 4H19Q21 4 21 6V18Q21 20 19 20H5Q3 20 3 18V6Q3 4 5 4ZM3 17 8 12 12 16 16 11 21 16M7 8a1 1 0 1 0 2 0a1 1 0 1 0-2 0",
    "export": "M12 16V3M6.5 8.5 12 3 17.5 8.5M4 14V19Q4 21 6 21H18Q20 21 20 19V14",
    "trace": "M4 13V6H11M13 19H20V12M5 19 17 7M12 6 15 2 18 6 22 8 18 10 16 14 13 10 9 8ZM3 18H7V22H3Z",
    "layers": "M2 8 12 3 22 8 12 13ZM2 12 12 17 22 12M2 16 12 21 22 16",
    "props": "M4 7H9M13 7H20M4 17H13M17 17H20M9 4V10H13V4ZM13 14V20H17V14Z",
    "duplicate": "M8 8H21V21H8ZM4 16H3V3H16V4",
    "code": "M7 6 1 12 7 18M17 6 23 12 17 18M14 3 10 21",
    "collapse": "M6 9 12 15 18 9",
    "expand": "M6 15 12 9 18 15",
    "left": "M15 6 9 12 15 18",
    "right": "M9 6 15 12 9 18",
    "arrow": "M4 12H20M14 6 20 12 14 18",
    "tick": "M4 12 9 17 20 6",
    "plus": "M5 12H19M12 5V19",
    "minus": "M5 12H19",
    "close": "M6 6 18 18M18 6 6 18",
    "clear": "M8 3H16M3 6H21M5 6 6 19Q6 21 8 21H16Q18 21 18 19L19 6M10 10V17M14 10V17",
    "fit": "M9 3H3V9M15 3H21V9M9 21H3V15M15 21H21V15M8 8H16V16H8Z",
    "lock": "M5 10H19V21H5ZM8 10V7a4 4 0 0 1 8 0V10M12 14V17",
    "unlock": "M5 10H19V21H5ZM8 10V7a4 4 0 0 1 8 0M12 14V17",
    "eye": "M2 12Q12-3 22 12Q12 27 2 12ZM9 12a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
    "hidden": "M3 3 21 21M5 8 2 12Q7 20 15 18M9 6Q16 4 22 12L19 16",
    "grid": "M3 3H21V21H3ZM9 3V21M15 3V21M3 9H21M3 15H21",
    "snap": "M4 4V13a8 8 0 0 0 16 0V4H15V13a3 3 0 0 1-6 0V4ZM4 9H9M15 9H20",
    "palette": "M12 3a9 9 0 1 0 0 18h1.3a2 2 0 0 0 1.7-3c-1.7-2.9-.3-4 2.5-4H19Q22 14 21 10A9 9 0 0 0 12 3Z M8 8h.7M13 7h.7M17 10h.7M6 13h.7M9 17h.7",
    "gradient": "M3 4H21V20H3ZM6 5V19M9 5V19M13 5V12M13 15V19M17 6V8M17 11V13M17 16V18",
    "gallery": "M3 3H10V10H3ZM14 3H21V10H14ZM3 14H10V21H3ZM14 14H21V21H14Z",
    "placement": "M2 4H22V20H2ZM7 10V15H13M14 8H18V12M18 8L11 15",
    "eraser": "M3 14 13 4Q14 3 15 4L21 10Q22 11 21 12L13 20H8L3 15Z M8 9L16 17 M12 20H22",
    "pull": "M2 19Q6 19 8 14Q10 9 14 10Q18 11 22 6 M4 7L11 14 M4 7V12 M4 7H9 M17 18H21",
    "guide": "M12 2V8M12 16V22M2 12H8M16 12H22M5 12a7 7 0 1 0 14 0a7 7 0 1 0-14 0",
    "wire": "M4 7 12 2 20 7V17L12 22 4 17ZM4 7 12 12 20 7M12 12V22",
    "help": "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M9.4 9a2.7 2.7 0 1 1 4.35 2.15Q12 12 12 14M12 17V17.3",
    "rotate": "M4 10A8 8 0 1 1 6 18M4 4V10H10",
    "flipx": "M12 3V21M3 5 9 12 3 19ZM21 5 15 12 21 19Z",
    "flipy": "M3 12H21M5 3 12 9 19 3ZM5 21 12 15 19 21Z",
    "alignleft": "M4 3V21M8 6H21V10H8ZM8 14H16V18H8Z",
    "alignright": "M20 3V21M3 6H16V10H3ZM8 14H16V18H8Z",
    "alignhcenter": "M12 3V6M12 10V14M12 18V21M3 6H21V10H3ZM7 14H17V18H7Z",
    "aligntop": "M3 4H21M6 8H10V21H6ZM14 8H18V16H14Z",
    "alignbottom": "M3 20H21M6 3H10V16H6ZM14 8H18V16H14Z",
    "alignvcenter": "M3 12H6M10 12H14M18 12H21M6 3H10V21H6ZM14 7H18V17H14Z",
    "unite": "M3 3H15V9H21V21H9V15H3Z",
    "subtract": "M3 3H15V9H9V15H3ZM15 9H21V21H9V15",
    "intersect": "M9 9H15V15H9ZM6 15H3V3H15V6M18 9H21V21H9V18",
    "xor": "M3 3H15V9H9V15H3ZM9 15H15V9H21V21H9Z",
    "up": "M6 11 12 5 18 11M12 5V20",
    "down": "M6 13 12 19 18 13M12 19V4",
    "top": "M4 3H20M6 14 12 8 18 14M12 8V21",
    "bottom": "M4 21H20M6 10 12 16 18 10M12 16V3",
    "search": "M3 10a7 7 0 1 0 14 0a7 7 0 1 0-14 0M15 15 21 21",
    "split": "M12 2V22M8 6H3V18H8M16 6H21V18H16",
    "reload": "M4 10A8 8 0 1 1 5 17M4 4V10H10",
    "play": "M7 4 20 12 7 20Z",
    "swap": "M3 7H21L17 3M21 17H3L7 21",
    "none": "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M5.6 5.6 18.4 18.4",
    "more": "M5 11v2M12 11v2M19 11v2",
    "keyboard": "M2 5H22V19H2ZM5 9H6M9 9H10M13 9H14M17 9H18M5 12H6M9 12H10M13 12H14M17 12H18M8 15H16",
    "link": "M10 7 13 4a5 5 0 0 1 7 7L17 14M7 10 4 13a5 5 0 0 0 7 7L14 17M8 16 16 8",
    "circle": "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0",
    "clock": "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 7V12L15 14",
    "fullscreen": "M3 9V3H9M15 3H21V9M21 15V21H15M9 21H3V15",
    "contrast": "M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 3V21",
}


# The empty canvas uses a Bézier segment with its construction lines.
WELCOME = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">
<g fill="none" stroke-linecap="round">
<path d="M11 66L23 17M85 30L73 79" stroke="#84919d" stroke-width="1.4"/>
<path d="M11 66C23 17 73 79 85 30" stroke="#ff935d" stroke-width="3"/>
<g fill="#16181b" stroke="#ff935d" stroke-width="2">
<rect x="7" y="62" width="8" height="8" rx=".6"/>
<rect x="81" y="26" width="8" height="8" rx=".6"/>
</g><g fill="#16181b" stroke="#b0bac3" stroke-width="1.8">
<circle cx="23" cy="17" r="3.4"/><circle cx="73" cy="79" r="3.4"/>
</g></g></svg>"""


def svg_icon(name, color=TEXT):
    if name == "welcome":
        return WELCOME
    if name == "logo":
        return LOGO
    d = D[name]
    fill = color if name in ("play",) else "none"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path d="{d}" fill="{fill}" stroke="{color}" stroke-width="1.75" '
        'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )


@lru_cache(maxsize=512)
def pix(name, size=24, color=TEXT):
    img = QPixmap(size, size)
    img.fill(Qt.GlobalColor.transparent)
    q = QPainter(img)
    QSvgRenderer(svg_icon(name, color).encode("utf-8")).render(q, QRectF(0, 0, size, size))
    q.end()
    return img


class _Symbol(QIconEngine):
    """Evaluate the SVG once per physical size and colour actually used."""

    def __init__(self, name, color, active):
        super().__init__()
        self.name, self.color, self.active = name, color, active

    def clone(self):
        return _Symbol(self.name, self.color, self.active)

    def isNull(self):
        return False

    def actualSize(self, size, mode, state):
        return size

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size, mode, state, scale):
        side = max(1, round(min(size.width(), size.height()) * scale))
        color = self.active if state == QIcon.State.On else self.color
        if mode == QIcon.Mode.Disabled:
            color = "#6f747c"
        image = QPixmap(pix(self.name, side, color))
        image.setDevicePixelRatio(scale)
        return image

    def paint(self, painter, rect, mode, state):
        side = min(rect.width(), rect.height())
        if side <= 0:
            return
        area = rect.adjusted((rect.width() - side) // 2, (rect.height() - side) // 2, 0, 0)
        area.setWidth(side)
        area.setHeight(side)
        image = self.scaledPixmap(area.size(), mode, state, painter.device().devicePixelRatioF())
        painter.drawPixmap(area, image)


@lru_cache(maxsize=320)
def icon(name, color=TEXT, active=ACCENT):
    if name == "logo":
        # Keep a native multi-size icon for Windows task switching.
        result = QIcon()
        for size in (16, 24, 32, 48, 64, 128, 256):
            result.addPixmap(pix(name, size, color))
        return result
    return QIcon(_Symbol(name, color, active))
