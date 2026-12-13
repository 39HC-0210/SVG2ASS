"""SVG2ASS desktop application."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from dataclasses import replace
from pathlib import Path as File

from PySide6.QtCore import (
    QEasingCurve,
    QLockFile,
    QMimeData,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRunnable,
    QStandardPaths,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QAction, QFontDatabase, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QGraphicsOpacityEffect,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QWidget,
)

from . import NAME, VERSION, ass, svg
from .budget import counts
from .canvas import SHAPES, TOOLS, Canvas
from .code_panel import CodePanel
from .dialogs import BudgetDialog, ExportDialog, NewDialog, TextPathDialog, export_file
from .document import Document, Scene
from .geometry import P
from .icons import icon, pix
from .placement import Placement
from .properties import Properties
from .storage import (
    PROJECT,
    RASTER,
    decode_shapes,
    imported_scene,
    open_project,
    read_image,
    read_text,
    save_project,
    save_text,
    shape_data,
)
from .trace_panel import TracePanel
from .widgets import Segments, btn, frame, hbox, install_style, label, row, separator, tool, vbox

ALL_FILTER = (
    "支持的文件 (*.s2a *.svg *.ass *.ssa *.txt *.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.ico *.tga *.ppm *.pbm *.pgm);;"
    "SVG2ASS 工程 (*.s2a);;矢量与绘图代码 (*.svg *.ass *.ssa *.txt);;所有文件 (*)"
)
BITMAP_FILTER = "图像文件 (" + " ".join("*" + ext for ext in RASTER) + ");;所有文件 (*)"
MIME = "application/x-svg2ass-objects"


def _warm_numerics():
    # Qt widgets and pixmaps stay on the GUI thread.
    try:
        import importlib

        importlib.import_module("numpy")
    except (ImportError, OSError):
        logging.warning("Unable to warm up the tracing library", exc_info=True)


class OpenSignals(QObject):
    done = Signal(object, object, str)


class OpenTask(QRunnable):
    def __init__(self, token, path):
        super().__init__()
        self.signals = OpenSignals()
        self.token, self.path = token, path

    def run(self):
        try:
            scene, opt, extra, warnings = imported_scene(self.path)
            palette = None
            if scene.bitmap is not None:
                from .trace import inspect_source

                opt, palette = inspect_source(scene.bitmap, opt)
            result = (scene, opt, extra, warnings, palette)
        except Exception as exc:
            self.signals.done.emit(self.token, None, str(exc))
        else:
            self.signals.done.emit(self.token, result, "")


class SaveSignals(QObject):
    done = Signal(str)


class SaveTask(QRunnable):
    def __init__(self, path, scene, opts, extra):
        super().__init__()
        self.path, self.scene, self.opts, self.extra = path, scene, opts, extra
        self.signals = SaveSignals()

    def run(self):
        error = ""
        try:
            save_project(self.path, self.scene, self.opts, self.extra)
        except Exception as e:
            error = str(e)
        self.signals.done.emit(error)


def read_settings(path):
    try:
        data = json.loads(path.read_text("utf-8"))
        if not isinstance(data, dict):
            return {}
        for key in ("window", "new_size"):
            pair = data.get(key)
            if not (
                isinstance(pair, list)
                and len(pair) == 2
                and all(type(v) is int and 1 <= v <= 100000 for v in pair)
            ):
                data.pop(key, None)
        for key in ("grid_size", "console", "inspector"):
            v = data.get(key)
            if type(v) is not int or not 1 <= v <= 10000:
                data.pop(key, None)
        if not isinstance(data.get("recent"), list):
            data.pop("recent", None)
        if not isinstance(data.get("folder"), str):
            data.pop("folder", None)
        if data.get("export_kind") not in ("ass", "svg", "png", "pdf", "txt"):
            data.pop("export_kind", None)
        return data
    except (OSError, ValueError):
        return {}


def short(text, maxlen=132):
    return text if len(text) <= maxlen else text[: maxlen - 1] + "…"


class MainWindow(QMainWindow):
    def __init__(self, data_dir=None):
        super().__init__()
        self.setWindowTitle(NAME)
        self.setAcceptDrops(True)
        self.data = File(
            data_dir or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        )
        self.data.mkdir(parents=True, exist_ok=True)
        self.pref = self.data / "preferences.json"
        self.settings = read_settings(self.pref)
        self.folder = self.settings.get("folder", "")
        self.recent = [s for s in self.settings.get("recent", []) if isinstance(s, str)][:9]
        self.cache_dir = self.data / "recovery"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.autopath = self.cache_dir / f"session-{os.getpid()}-{time.time_ns()}.s2a"
        self.guard = QLockFile(str(self.autopath) + ".lock")
        self.guard.tryLock(0)
        self._open_pool = self._opening = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._saving = False
        self._saving_key = None
        self._last_snapshot = None
        self._saved_options = None
        self._saved_timing = (0, 500, "Default", 0, None, True, False, "auto", None)
        self._options_edited = False
        self._initializing = True
        self._code_height = self.settings.get("console", 141)
        self._mode = "props"
        self._focus_layout = None
        self._code_layout = None
        self._panel_width = min(550, max(309, self.settings.get("inspector", 312)))
        self._last_canvas_key = None
        self._last_count = (0, 0, 0)
        self._closing = False
        self._tab_busy = False
        self._help_windows = {}
        self.doc = Document(self)
        self.canvas = Canvas(self.doc)
        self.trace = TracePanel(self.doc, self.canvas, self.data / "presets.json")
        self.props = Properties(self.doc, self.canvas)
        self._layers = None
        self.code = CodePanel(self.doc, self.canvas, self.trace)
        self.setMinimumSize(920, 548)
        self.resize(1400, 875)
        self._build()
        self._connect()
        self._menus()
        self._shortcuts()
        self._init_settings()
        self._initializing = False
        self._refresh()
        self.auto = QTimer(self, interval=55000)
        self.auto.timeout.connect(self.autosave)
        self.auto.start()
        self.canvas.setFocus()

    @property
    def layers(self):
        if self._layers is None:
            from .layers import Layers

            self._layers = Layers(self.doc, self.canvas)
            self._layers.edit.connect(lambda: self.set_tab("props"))
            self.pages.addWidget(self._layers)
        return self._layers

    @property
    def dirty(self):
        return (
            self.doc.dirty
            or self.code.pending
            or self._timing() != self._saved_timing
            or self._options_edited
            and self.doc.scene.bitmap is not None
        )

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        lay = vbox(root, 0)
        lay.addWidget(self._header())
        center = hbox(gap=0)
        lay.addLayout(center, 1)
        center.addWidget(self._tools())
        self.dock_split = QSplitter(Qt.Orientation.Horizontal)
        self.dock_split.setHandleWidth(3)
        self.dock_split.setChildrenCollapsible(False)
        self.viewer = QWidget()
        self.viewer.setMinimumWidth(554)
        viewer_layout = vbox(self.viewer, 0)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setHandleWidth(2)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.canvas)
        self.splitter.addWidget(self.code)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.code.setMinimumHeight(105)
        self.splitter.setSizes([620, self._code_height])
        viewer_layout.addWidget(self.splitter, 1)
        self.dock_split.addWidget(self.viewer)
        self.inspector = frame("inspector")
        self.inspector.setMinimumWidth(309)
        self.inspector.setMaximumWidth(550)
        right = vbox(self.inspector, 0)
        self.tabs = Segments([("props", "属性"), ("trace", "描摹"), ("layers", "图层")], tab=True, h=42)
        right.addWidget(self.tabs)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.props)
        self.pages.addWidget(self.trace)
        right.addWidget(self.pages, 1)
        self.dock_split.addWidget(self.inspector)
        self.dock_split.setStretchFactor(0, 1)
        self.dock_split.setStretchFactor(1, 0)
        self.dock_split.setSizes([self.width() - 52 - self._panel_width, self._panel_width])
        center.addWidget(self.dock_split, 1)
        self.toast_label = QLabel(root)
        self.toast_label.setTextFormat(Qt.TextFormat.PlainText)
        self.toast_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.toast_label.setStyleSheet(
            "QLabel{background:#292929;color:#f6f6f6;border:1px solid #74503f;padding:9px 15px;border-radius:3px;}"
        )
        self.toast_label.hide()
        self.toast_timer = QTimer(self, singleShot=True, interval=2100)
        self.toast_timer.timeout.connect(self._hide_toast)
        self._toast_fade = None
        self._refresh_delay = QTimer(self, singleShot=True, interval=15)
        self._refresh_delay.timeout.connect(self._refresh)
        self._intro = QWidget(self.canvas)
        intro = vbox(self._intro, 10)
        sign = label("")
        sign.setPixmap(pix("welcome", 92))
        title = self._intro_title = label("拖入图片或 SVG", "intro")
        desc = label("按 Ctrl + V 粘贴截图，或从左侧选择工具直接绘制", "muted")
        for obj in (sign, title, desc):
            intro.addWidget(obj, 0, Qt.AlignmentFlag.AlignCenter)
        intro.addSpacing(14)
        buttons = row(
            btn("打开文件", self.open_dialog, "folder", "primary", 37),
            btn("新建画板", self.new, "new", "", 37),
            gap=12,
        )
        for i in range(2):
            buttons.layout().itemAt(i).widget().setMinimumWidth(119)
        intro.addWidget(buttons, 0, Qt.AlignmentFlag.AlignCenter)
        vbox(self.canvas, 0).addWidget(self._intro, 0, Qt.AlignmentFlag.AlignCenter)
        self._intro.hide()

    def prepare_tracing(self):
        """Give the first paint priority, then prepare tracing during idle time."""
        if self._closing or not self.trace.auto.isChecked():
            return
        if not self.doc.items or self.doc.scene.bitmap is not None:
            if "numpy" not in sys.modules:
                self.pool.start(_warm_numerics)
            self.trace.worker.warm()

    def welcome(self):
        if not self.doc.items and self.doc.scene.bitmap is None:
            self.canvas.show_welcome = True
            self._intro.show()
            self.inspector.hide()
            self.canvas.update()
            self.queue()

    def _enter_canvas(self, *args):
        if self.canvas.show_welcome:
            self.canvas.show_welcome = False
            self._intro.hide()
            if self._focus_layout is None:
                self.inspector.show()
            self.canvas.update()
            self.queue()

    def _header(self):
        header = frame("header")
        header.setFixedHeight(45)
        bar = hbox(header, 2, (8, 0, 12, 0))
        # A single menu bar owns the active action while popups grab the
        # mouse. Independent hover states can outlive an interrupted leave.
        self.menu_strip = QMenuBar(header)
        self.menu_strip.setNativeMenuBar(False)
        self.menu_strip.setObjectName("mainMenu")
        self.menu_strip.setAccessibleName("主菜单")
        self.menu_strip.setFixedHeight(29)
        self.menu_strip.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.menu_strip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.menu_map = {}
        self._menu_focus = None
        for key, name in (
            ("file", "文件"),
            ("edit", "编辑"),
            ("object", "路径"),
            ("view", "视图"),
            ("help", "帮助"),
        ):
            menu = self.menu_strip.addMenu(name)
            menu.setAccessibleName(name + "菜单")
            menu.aboutToShow.connect(self._begin_menu)
            menu.aboutToHide.connect(self._end_menu)
            self.menu_map[key] = menu
        bar.addWidget(self.menu_strip)
        bar.addSpacing(9)
        bar.addWidget(separator(True, 17))
        bar.addSpacing(9)
        self.undo_btn = tool("undo", "撤销  Ctrl+Z", self.undo, 31, px=18)
        self.redo_btn = tool("redo", "重做  Ctrl+Y", self.redo, 31, px=18)
        bar.addWidget(self.undo_btn)
        bar.addWidget(self.redo_btn)
        bar.addSpacing(14)
        self.help_text = label("", "tiny")
        self.help_text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.help_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(self.help_text, 1)
        bar.addSpacing(12)
        self.stats = label("", "tiny")
        self.stats.setToolTip("按独立对象统计面数，复合对象的孔洞归入同一面。锚点不含控制柄。")
        bar.addWidget(self.stats)
        bar.addSpacing(12)
        # Preview controls belong to the image, not to a second workspace bar.
        bar.addWidget(self.trace.view)
        self.compare_button = tool(
            "split", "原图与矢量分屏  F6\n按住 Q 暂看原图", self.compare, 31, px=18, check=True
        )
        bar.addWidget(self.compare_button)
        bar.addSpacing(6)
        bar.addWidget(separator(True, 17))
        bar.addSpacing(5)
        self.zoom_btn = btn("100%", self._zoom_menu, role="flat", h=29, tip="选择缩放比例")
        self.zoom_btn.setFixedWidth(68)
        bar.addWidget(self.zoom_btn)
        bar.addWidget(tool("fit", "适应画板  Ctrl+0", self.canvas.fit, 31, px=18))
        self.focus_button = tool("fullscreen", "专注画布  Ctrl+F", self.focus_view, 31, px=17, check=True)
        bar.addWidget(self.focus_button)
        self.toggles = ("contrast", "wireframe", "guides", "grid", "snap")
        return header

    def _tools(self):
        self.rail = frame("tools")
        self.rail.setFixedWidth(53)
        items = vbox(self.rail, 4, (5, 12, 5, 12))
        self.group = QButtonGroup(self)
        self.tools = {}
        for group in (("select", "node"), ("pen", "pencil", "line", "rect", "ellipse"), ("hand", "more")):
            if self.tools:
                items.addSpacing(5)
                items.addWidget(row(6, (separator(), 1), 6, gap=0))
                items.addSpacing(5)
            for key in group:
                if key == "more":
                    b = tool("more", "更多工具", self._more_tools, 40, "tool", 22, True)
                else:
                    title, shortcut, tip = TOOLS[key]
                    b = tool(
                        key,
                        f"{title}    {shortcut}\n{tip}",
                        lambda k=key: self.set_tool(k),
                        40,
                        "tool",
                        21,
                        True,
                    )
                self.group.addButton(b)
                self.tools[key] = b
                items.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        self.tools["select"].setChecked(True)
        items.addStretch(1)
        self.coords = label("", "mono")
        self.coords.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.coords.setFixedWidth(43)
        self.coords.setStyleSheet("font-size:11px;color:#8a919b;")
        self.coords.setToolTip("画板坐标  X / Y")
        items.addWidget(self.coords, 0, Qt.AlignmentFlag.AlignHCenter)
        return self.rail

    def _more_tools(self):
        menu = QMenu(self)
        for key in ("pull", "eraser", "cubic", "polygon", "star", "pick", "region"):
            name, shortcut, tip = TOOLS[key]
            action = menu.addAction(icon(key), name + "\t" + shortcut)
            action.setToolTip(tip)
            action.triggered.connect(lambda checked=False, k=key: self.set_tool(k))
        b = self.tools["more"]
        menu.exec(b.mapToGlobal(b.rect().topRight() + QPoint(5, 0)))
        menu.deleteLater()
        self._tool_changed(self.canvas.tool)

    def _sync_layout(self):
        self.focus_button.setChecked(self._focus_layout is not None)

    def _restore_editor(self):
        if self._code_layout is not None:
            folded, sizes = self._code_layout
            self._code_layout = None
            if folded != self.code.collapsed:
                self.code.toggle()
            self.splitter.setSizes(sizes)
            self.canvas.setFocus()
        self._sync_layout()

    def workspace(self, key):
        if self._focus_layout is not None:
            self.focus_view()
        if key == "export":
            self.export_dialog()
        elif key == "code":
            if self._code_layout is not None:
                self._restore_editor()
                return
            self._code_layout = (self.code.collapsed, self.splitter.sizes())
            if self.code.collapsed:
                self.code.toggle()
            height = self.splitter.height()
            portion = max(self.splitter.sizes()[-1], int(height * 0.40))
            self.splitter.setSizes([max(120, height - portion), portion])
            self.code.editor.setFocus()
        else:
            self.set_tab(key)
        self._sync_layout()

    def focus_view(self):
        """Temporarily clear surrounding panels without touching document or preview."""
        if self._focus_layout is None:
            self._focus_layout = (not self.inspector.isHidden(), self.splitter.sizes(), self.dock_split.sizes())
            self.inspector.hide()
            self.rail.hide()
            self.code.hide()
            self.focus_button.setToolTip("恢复工作区  Ctrl+F")
        else:
            show_inspector, heights, widths = self._focus_layout
            self._focus_layout = None
            self.rail.show()
            self.code.show()
            self.inspector.setVisible(show_inspector)
            self.splitter.setSizes(heights)
            self.dock_split.setSizes(widths)
            self.focus_button.setToolTip("专注画布  Ctrl+F")
        self._sync_layout()
        self.canvas.setFocus()
        self.queue()

    def toggle_console(self):
        if self._focus_layout is not None:
            self.focus_view()
            if not self.code.collapsed:
                return
        self.code.toggle()

    def reset_layout(self):
        if self._focus_layout is not None:
            self.focus_view()
        self._restore_editor()
        self.inspector.show()
        self._code_height = 141
        if self.code.collapsed:
            self.code.toggle()
        self._panel_width = 312
        self.dock_split.setSizes([self.dock_split.width() - 312, 312])
        self.splitter.setSizes([self.splitter.height() - 141, 141])
        self._sync_layout()
        self.canvas.fit()
        self.canvas.setFocus()

    def _connect(self):
        self.tabs.changed.connect(self.set_tab)
        self.trace.browse.connect(self.bitmap_dialog)
        self.trace.paste.connect(self.paste_bitmap)
        self.trace.committed.connect(lambda: self.set_tab("props"))
        self.trace.stateChanged.connect(self.queue)
        self.trace.settingsChanged.connect(self._settings_edited)
        self.trace.toast.connect(self.toast)
        self.props.alert.connect(self.toast)
        self.props.gradientRequest.connect(self.gradient)
        self.props.recolorRequest.connect(self.recolor)
        self.code.toast.connect(self.toast)
        self.code.toggled.connect(self._code_toggled)
        self.code.updated.connect(self.queue)
        self.code.timingChanged.connect(self.queue)
        self.code.editor.textChanged.connect(self.queue)
        self.canvas.message.connect(self.toast)
        self.canvas.positionChanged.connect(self._coords)
        self.canvas.zoomChanged.connect(self._zoom)
        self.canvas.toolChanged.connect(self._tool_changed)
        self.canvas.styleChanged.connect(self.queue)
        self.canvas.modeChanged.connect(self.queue)
        self.canvas.gestureChanged.connect(self.queue)
        self.canvas.sampled.connect(self._picked)
        self.canvas.regionSet.connect(self._area_picked)
        self.canvas.context.connect(self._context)
        self.canvas.traceRequest.connect(self._start_trace)
        self.doc.selectionChanged.connect(self.queue)
        self.doc.historyChanged.connect(self.queue)
        self.doc.changed.connect(self._enter_canvas)
        self.splitter.splitterMoved.connect(self._moved_splitter)
        self.dock_split.splitterMoved.connect(self._moved_dock)

    def _moved_dock(self, *args):
        if not self.inspector.isHidden():
            self._panel_width = self.inspector.width()
            self.queue()

    def _moved_splitter(self, *args):
        if self._code_layout is None and not self.code.collapsed:
            self._code_height = max(106, self.splitter.sizes()[-1])

    def _code_toggled(self, collapsed):
        if collapsed:
            self._code_layout = None
        self._sync_layout()
        height = 45 if collapsed else min(self._code_height, self.splitter.height() // 2)
        self.splitter.setSizes([self.splitter.height() - height, height])

    def _init_settings(self):
        for key in self.toggles:
            value = self.settings.get(key, getattr(self.canvas, key))
            setattr(self.canvas, key, bool(value))
        self.canvas.grid_size = max(1, min(500, int(self.settings.get("grid_size", 16))))
        if self.settings.get("folded", False) and self.settings.get("layout_version") == 2:
            self.code.toggle()
        self.trace.auto.setChecked(bool(self.settings.get("auto_trace", True)))
        self._zoom(self.canvas.zoom)
        self._sync_layout()

    def queue(self, *args):
        if not self._closing and not self._refresh_delay.isActive():
            self._refresh_delay.start()

    def _coords(self, p):
        if not self.coords.isVisible():
            return
        text = f"{p.x():.0f}\n{p.y():.0f}"
        if self.coords.text() != text:
            self.coords.setText(text)
        self.coords.setToolTip(f"X  {p.x():.2f}    Y  {p.y():.2f}")

    def _zoom(self, z):
        if hasattr(self, "zoom_btn"):
            self.zoom_btn.setText(f"{z * 100:.0f}%" if z >= 0.1 else f"{z * 100:.1f}%")

    def _zoom_menu(self):
        menu = QMenu(self)
        menu.addAction("适应画板", self.canvas.fit)
        menu.addAction("缩放至所选", lambda: self.canvas.fit(True))
        menu.addSeparator()
        for v in (25, 50, 75, 100, 150, 200, 400, 800, 1600):
            menu.addAction(f"{v}%", lambda checked=False, pct=v: self.canvas.set_zoom(pct / 100))
        menu.exec(self.zoom_btn.mapToGlobal(QPoint(0, self.zoom_btn.height() + 3)))
        menu.deleteLater()

    def _tool_changed(self, key):
        self._enter_canvas()
        b = self.tools["more"]
        extra = key not in self.tools
        b.setIcon(icon(key if extra else "more"))
        b.setToolTip((TOOLS[key][0] + "  ·  " if extra else "") + "更多工具")
        self.tools.get(key, b).setChecked(True)
        self.queue()

    def _area_picked(self, region):
        if region:
            self.toast(f"描摹区域  {region[2]} × {region[3]} px")

    def _picked(self, color, p):
        if self.trace.enabled and self.doc.scene.bitmap is not None:
            self.trace.set_target(color, p)
            self.canvas.switch("select")
        else:
            self.props.style(fill=color)
        self.toast("已吸取 " + color.upper())
        self.queue()

    def _settings_edited(self):
        if self.doc.scene.bitmap is not None:
            self._options_edited = self._saved_options != self.trace.opts
        self.queue()

    def set_tool(self, key):
        if key == "region":
            self.set_tab("trace")
            if self.doc.scene.bitmap is None:
                self.bitmap_dialog()
                if self.doc.scene.bitmap is None:
                    self._tool_changed(self.canvas.tool)
                    return
        elif key == "select" and self.trace.enabled and self.doc.scene.bitmap is not None:
            # Leave a live preview in place when returning from the crop or eyedropper tool.
            self.canvas.switch(key)
            return
        elif key == "node" and self.trace.enabled and self.doc.scene.bitmap is not None and not self.doc.items:
            if self.trace.has_result():
                self.trace.commit()
                if not self.trace.enabled:
                    self.canvas.switch("node")
            else:
                self.toast("请等待描摹完成后再编辑节点")
                self._tool_changed(self.canvas.tool)
            return
        elif key not in ("pick", "hand", "region"):
            if self._mode == "trace" or self._mode == "layers" and key not in ("select", "node"):
                self.set_tab("props")
        if key in (*SHAPES, "pen", "pencil", "cubic") and key != self.canvas.tool:
            self.doc.select()
        self.canvas.switch(key)

    def set_tab(self, key):
        self._enter_canvas()
        if self._tab_busy:
            return
        self._tab_busy = True
        try:
            if self._focus_layout is not None:
                self.focus_view()
            if self._code_layout is not None:
                self._restore_editor()
            self.inspector.show()
            self._mode = key
            self._sync_layout()
            self.tabs.set(key)
            self.pages.setCurrentWidget(
                self.layers if key == "layers" else self.trace if key == "trace" else self.props
            )
            if key == "trace":
                if self.canvas.tool not in ("pick", "hand", "region", "select") or self.canvas.pen_nodes:
                    self.canvas.switch("select")
                self.trace.activate(True)
            else:
                self.trace.activate(False)
                if self.canvas.tool == "region":
                    self.canvas.switch("select")
            if key == "layers":
                self.layers.reveal()
            self.canvas.setFocus()
            self.queue()
        finally:
            self._tab_busy = False

    def _start_trace(self):
        if self.doc.scene.bitmap is None:
            self.bitmap_dialog()
        else:
            self.set_tab("trace")

    def compare(self):
        can_compare = self.doc.scene.bitmap is not None
        if self.trace.enabled and self.trace.has_result():
            self.canvas.set_mode("preview" if self.canvas.preview_mode == "compare" else "compare")
        elif can_compare and self.doc.items and not self.trace.enabled:
            self.canvas.wipe = not self.canvas.wipe
            self.canvas.update()
        else:
            self.toast("有参考位图和矢量对象后即可分屏对比")
        # The F6 action and its toolbar mirror should agree in this event,
        # even while other inspector updates are queued for the next frame.
        self._sync_compare()
        self.canvas.setFocus()
        self.queue()

    def _sync_compare(self):
        split = (self.trace.has_result() and self.canvas.preview_mode == "compare") or self.canvas.edit_wipe()
        self.compare_button.setChecked(bool(split))
        self.actions["compare"].setChecked(bool(split))

    def toggle_view(self, key):
        if key == "wireframe" and self.trace.enabled:
            self.canvas.set_mode("preview" if self.canvas.preview_mode == "wire" else "wire")
            self.canvas.setFocus()
            self.queue()
            return
        value = not getattr(self.canvas, key)
        setattr(self.canvas, key, value)
        self.canvas.update()
        self.canvas.setFocus()
        self.queue()

    def _refresh(self):
        if self._closing:
            return
        title = self.doc.title + ("  •" if self.dirty else "")
        caption = title + "   —   SVG2ASS"
        if self.windowTitle() != caption:
            self.setWindowTitle(caption)
        is_preview = self.trace.enabled and self.doc.scene.bitmap is not None
        if self.trace.has_result():
            stats = self.trace.stats
            count, nodes = stats["faces"], stats["nodes"]
        elif is_preview:
            count, nodes = 0, 0
        else:
            stamp = (self.doc.scene, self.doc.selection)
            if stamp != self._last_canvas_key:
                self._last_count = counts(self.doc.for_output())
                self._last_canvas_key = stamp
            count, nodes, _ = self._last_count
        scene = self.doc.scene
        self.compare_button.setEnabled(
            self.trace.has_result()
            or bool(scene.bitmap is not None and self.doc.items and not self.trace.enabled)
        )
        self._sync_compare()
        self.trace.view.setVisible(is_preview)
        self.compare_button.setVisible(not is_preview and self.compare_button.isEnabled())
        self.stats.setVisible(not is_preview and bool(count))
        scope = "选区   " if self.doc.selection else ""
        self.stats.setText(f"{scope}{count:,} 面    {nodes:,} 锚点")
        note = TOOLS[self.canvas.tool][2]
        if self.trace.has_result() and self.canvas.tool == "select":
            note = (
                "拖动分隔线对比原图和矢量"
                if self.canvas.preview_mode == "compare"
                else "点击右侧「编辑路径」可微调锚点"
            )
        elif self.canvas.edit_wipe():
            note = "拖动分隔线对比，按住 Q 查看原图，F6 退出分屏"
        if not is_preview and self.canvas.tool == "select" and not self.canvas.edit_wipe():
            note = "" if scene.shapes else "拖入图片或 SVG，也可按 Ctrl+V 粘贴"
        if self.canvas.show_welcome:
            note = ""
        self.coords.setVisible(not self.canvas.show_welcome and self.height() >= 600 and self.width() >= 1000)
        self.help_text.setText(
            self.help_text.fontMetrics().elidedText(
                note, Qt.TextElideMode.ElideRight, max(0, self.help_text.width())
            )
        )
        self.help_text.setToolTip(note)
        self.undo_btn.setEnabled(bool(self.doc.undo_stack or self.canvas.pen_nodes))
        self.redo_btn.setEnabled(bool(self.doc.redo_stack))
        self.undo_btn.setToolTip(
            "撤销" + (self.doc.undo_stack[-1].label if self.doc.undo_stack else "") + "  Ctrl+Z"
        )
        self.redo_btn.setToolTip(
            "重做" + (self.doc.redo_stack[-1].label if self.doc.redo_stack else "") + "  Ctrl+Y"
        )

    def toast(self, text):
        if not text or self._closing:
            return
        text = str(text)
        limit = max(180, self.canvas.width() - 55)
        fm = self.toast_label.fontMetrics()
        self.toast_label.setText(fm.elidedText(text, Qt.TextElideMode.ElideRight, limit))
        self.toast_label.adjustSize()
        root = self.centralWidget()
        pos = self.canvas.mapTo(root, QPoint(self.canvas.width() // 2, self.canvas.height() - 20))
        self.toast_label.move(pos.x() - self.toast_label.width() // 2, pos.y() - self.toast_label.height())
        if self.canvas.animations:
            self._fade_toast(1.0, 90)
        self.toast_label.raise_()
        self.toast_label.show()
        self.toast_timer.start()

    def _fade_toast(self, end, duration):
        if self._toast_fade is None:
            effect = QGraphicsOpacityEffect(self.toast_label)
            self.toast_label.setGraphicsEffect(effect)
            self._toast_fade = QPropertyAnimation(effect, b"opacity", self)
            self._toast_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._toast_fade.finished.connect(self._toast_finished)
        fade = self._toast_fade
        fade.stop()
        fade.setDuration(duration)
        fade.setStartValue(0.28 if self.toast_label.isHidden() else fade.targetObject().opacity())
        fade.setEndValue(end)
        fade.start()

    def _toast_finished(self):
        if self._toast_fade.endValue() == 0.0:
            self.toast_label.hide()

    def _hide_toast(self):
        if not self.toast_label.isVisible() or not self.canvas.animations:
            self.toast_label.hide()
        else:
            self._fade_toast(0.0, 155)

    def problem(self, text, detail=""):
        logging.warning("%s %s", text, detail)
        d = QMessageBox(self)
        d.setWindowTitle(NAME)
        d.setIcon(QMessageBox.Icon.Warning)
        d.setTextFormat(Qt.TextFormat.PlainText)
        d.setText(str(text))
        if detail:
            d.setInformativeText(short(str(detail), 520))
        d.setStandardButtons(QMessageBox.StandardButton.Ok)
        d.button(QMessageBox.StandardButton.Ok).setText("确定")
        d.exec()
        d.deleteLater()

    def _menus(self):
        self.actions = {}

        def add(menu, key, text, callback, shortcut="", ic="", checkable=False):
            if not isinstance(menu, QMenu):
                menu = self.menu_map[menu]
            action = QAction(text + ("\t" + shortcut if shortcut else ""), menu)
            if ic:
                action.setIcon(icon(ic))
            if checkable:
                action.setCheckable(True)
            action.triggered.connect(lambda checked=False: callback())
            menu.addAction(action)
            self.actions[key] = action
            return action

        def line(key):
            self.menu_map[key].addSeparator()

        add("file", "new", "新建画板…", self.new, "Ctrl+N", "new")
        add("file", "open", "打开…", self.open_dialog, "Ctrl+O", "folder")
        self.recents_menu = self.menu_map["file"].addMenu("最近打开")
        self.recents_menu.aboutToShow.connect(self._recent_menu)
        add("file", "ref", "置入参考位图…", self.bitmap_dialog, "Ctrl+I", "image")
        add("file", "paste_image", "粘贴剪贴板图片", self.paste_bitmap, "Ctrl+Shift+V")
        add("file", "import_svg", "置入 SVG 对象…", self.place_svg)
        line("file")
        add("file", "save", "保存工程", self.save, "Ctrl+S", "save")
        add("file", "saveas", "工程另存为…", lambda: self.save(True), "Ctrl+Shift+S")
        add("file", "export", "导出…", self.export_dialog, "Ctrl+E", "export")
        add("file", "batch", "批量转换…", self.batch, "Ctrl+Shift+B", "layers")
        add("file", "copy_svg", "复制为 SVG", self.copy_svg, "Ctrl+Alt+C")
        line("file")
        add("file", "exit", "退出", self.close, "Alt+F4")

        add("edit", "undo", "撤销", self.undo, "Ctrl+Z", "undo")
        add("edit", "redo", "重做", self.redo, "Ctrl+Y", "redo")
        line("edit")
        add("edit", "cut", "剪切对象", self.cut, "Ctrl+X")
        add("edit", "copy", "复制对象", self.copy_objects, "Ctrl+C", "duplicate")
        add("edit", "copy_ass", "复制 ASS 代码", self.copy_ass, "Ctrl+Shift+C", "code")
        add("edit", "paste", "粘贴代码、图形或图像", self.paste, "Ctrl+V")
        add("edit", "duplicate", "创建副本", self.doc.duplicate, "Ctrl+D")
        add("edit", "delete", "删除", self.canvas.delete_active, "Del", "clear")
        line("edit")
        add("edit", "all", "全选可编辑对象", self.doc.select_all, "Ctrl+A")
        add("edit", "none", "取消选择", lambda: self.doc.select(), "Esc")
        add("edit", "same", "选择相同颜色", lambda: self.layers._same(), "Ctrl+Shift+A")
        add("edit", "recolor", "重新着色…", self.recolor, "Ctrl+Shift+R", "palette")
        add("edit", "budget", "约束复杂度…", self.budget, "Ctrl+Shift+L", "props")

        add("object", "trace", "位图描摹", self._start_trace, "Ctrl+T", "trace")
        add("object", "text", "文字转曲…", self.text_path, "T")
        add("object", "node", "编辑节点", lambda: self.set_tool("node"), "A", "node")
        add("object", "gradient", "渐变色带…", self.gradient, "", "gradient")
        add("object", "perspective", "四角透视…", self.perspective, "Ctrl+Shift+P", "perspective")
        add("object", "outline", "描边转轮廓", self.doc.expand_strokes)
        add("object", "simplify", "简化曲线…", self.simplify_dialog)
        add("object", "reverse", "反转路径方向", self.reverse)
        line("object")
        for mode, title, sym in (
            ("unite", "合并", "unite"),
            ("minus", "减去顶层", "subtract"),
            ("intersect", "相交", "intersect"),
            ("xor", "排除重叠", "xor"),
            ("combine", "创建复合路径", "layers"),
        ):
            add(
                "object",
                mode,
                title,
                lambda k=mode: self.props._boolean(k),
                "Ctrl+G" if mode == "combine" else "",
                sym,
            )
        add("object", "split", "拆分子路径", self.doc.split_parts, "Ctrl+Shift+G")
        line("object")
        for mode, title, key in (
            ("top", "置于顶层", "Ctrl+Shift+]"),
            ("up", "上移一层", "Ctrl+]"),
            ("down", "下移一层", "Ctrl+["),
            ("bottom", "置于底层", "Ctrl+Shift+["),
        ):
            add("object", mode, title, lambda k=mode: self.doc.reorder(k), key, mode)

        add("view", "fit", "适应画板", self.canvas.fit, "Ctrl+0", "fit")
        add("view", "actual", "实际大小", lambda: self.canvas.set_zoom(1.0), "Ctrl+1")
        add("view", "fit_selection", "缩放至选区", lambda: self.canvas.fit(True), "Shift+1")
        line("view")
        for attr, title, shortcut in (
            ("contrast", "深色预览背景", ""),
            ("wireframe", "轮廓模式", "Ctrl+Shift+Y"),
            ("grid", "网格", "Ctrl+'"),
            ("snap", "吸附到网格", "Ctrl+;"),
            ("guides", "智能参考线", ""),
        ):
            add("view", attr, title, lambda k=attr: self.toggle_view(k), shortcut, checkable=True)
        add("view", "grid_size", "网格间距…", self.grid_dialog)
        add("view", "base", "显示参考图", self.props.toggle_reference, "F3", checkable=True)
        line("view")
        add("view", "console", "绘图代码面板", self.toggle_console, "F4", checkable=True)
        add("view", "sidebar", "右侧检查器", self.toggle_inspector, "F5", checkable=True)
        add("view", "compare", "原图与矢量分屏", self.compare, "F6", checkable=True)
        add("view", "focus", "专注画布", self.focus_view, "Ctrl+F", checkable=True)
        add("view", "layout", "重置工作区布局", self.reset_layout)
        add("view", "full", "全屏", self.fullscreen, "F11", "fullscreen")
        add("help", "help", "使用帮助", self.guide, "F1", "help")
        add("help", "keyboard", "快捷键", lambda: self.guide(True), "Shift+F1", "keyboard")

    def _begin_menu(self):
        focus = self.focusWidget()
        if focus is not None and focus is not self.menu_strip and focus.window() is self:
            self._menu_focus = focus
        self._menu_state()

    def _end_menu(self):
        # Qt hides the previous popup before showing its neighbour. Wait for
        # the switch to finish so keyboard traversal keeps its active action.
        QTimer.singleShot(0, self, self._restore_menu_focus)

    def _restore_menu_focus(self):
        if self._closing or any(menu.isVisible() for menu in self.menu_map.values()):
            return
        previous, self._menu_focus = self._menu_focus, None
        if self.menu_strip.hasFocus():
            from shiboken6 import isValid

            if not (previous and isValid(previous) and previous.isVisible() and previous.isEnabled()):
                previous = self.canvas
            previous.setFocus(Qt.FocusReason.PopupFocusReason)

    def _recent_menu(self):
        self.recents_menu.clear()
        if not self.recent:
            self.recents_menu.addAction("暂无记录").setEnabled(False)
            return
        for path in self.recent:
            a = self.recents_menu.addAction(File(path).name.replace("&", "&&"))
            a.setToolTip(path)
            a.triggered.connect(lambda checked=False, p=path: self.open_path(p, background=True))
        self.recents_menu.addSeparator()
        self.recents_menu.addAction("清空记录", self.recent.clear)

    def _menu_state(self):
        ok = len(self.doc.editable)
        for k in (
            "cut",
            "duplicate",
            "delete",
            "outline",
            "simplify",
            "reverse",
            "split",
            "top",
            "bottom",
            "up",
            "down",
        ):
            self.actions[k].setEnabled(ok > 0)
        for k in ("combine", "unite", "minus", "intersect", "xor"):
            self.actions[k].setEnabled(ok >= 2)
        self.actions["undo"].setEnabled(bool(self.doc.undo_stack or self.canvas.pen_nodes))
        self.actions["redo"].setEnabled(bool(self.doc.redo_stack))
        self.actions["recolor"].setEnabled(bool(self.doc.items) and not self.trace.enabled)
        self.actions["perspective"].setEnabled(ok > 0 and not self.trace.enabled)
        self.actions["gradient"].setEnabled(
            not self.trace.enabled and any(self.doc.items[i].fill for i in self.doc.editable)
        )
        self.actions["budget"].setEnabled(bool(self.doc.items or self.trace.has_result()))
        self.actions["copy"].setEnabled(bool(self.doc.for_output()))
        self.actions["base"].setEnabled(self.doc.scene.bitmap is not None)
        self.actions["base"].setChecked(self.doc.scene.bitmap is not None and self.doc.scene.show_bitmap)
        for k in self.toggles:
            self.actions[k].setChecked(getattr(self.canvas, k))
        self.actions["console"].setChecked(not self.code.isHidden() and not self.code.collapsed)
        self.actions["compare"].setChecked(self.compare_button.isChecked())
        self.actions["compare"].setEnabled(self.compare_button.isEnabled())
        if self.trace.enabled:
            self.actions["wireframe"].setChecked(self.canvas.preview_mode == "wire")
        self.actions["focus"].setChecked(self._focus_layout is not None)
        self.actions["sidebar"].setChecked(self.inspector.isVisible())

    def _shortcuts(self):
        self.shortcuts = []

        def register(key, callback):
            action = QShortcut(QKeySequence(key), self)
            action.activated.connect(callback)
            self.shortcuts.append(action)

        for keys, callback in [
            (("Ctrl+N",), self.new),
            (("Ctrl+O",), self.open_dialog),
            (("Ctrl+I",), self.bitmap_dialog),
            (("Ctrl+T",), self._start_trace),
            (("Ctrl+S",), self.save),
            (("Ctrl+Shift+S",), lambda: self.save(True)),
            (("Ctrl+Shift+B",), self.batch),
            (("Ctrl+E",), self.export_dialog),
            (("Ctrl+Shift+C",), self.copy_ass),
            (("Ctrl+Alt+C",), self.copy_svg),
            (("Ctrl+Shift+V",), self.paste_bitmap),
            (("Ctrl+Shift+R",), self.recolor),
            (("Ctrl+Shift+P",), self.perspective),
            (("Ctrl+Shift+L",), self.budget),
            (("Ctrl+0",), self.canvas.fit),
            (("Ctrl+1",), lambda: self.canvas.set_zoom(1.0)),
            (("Shift+1",), lambda: self.canvas.fit(True)),
            (("Ctrl++", "Ctrl+="), lambda: self.canvas.set_zoom(self.canvas.zoom * 1.25)),
            (("Ctrl+-",), lambda: self.canvas.set_zoom(self.canvas.zoom / 1.25)),
            (("Ctrl+'",), lambda: self.toggle_view("grid")),
            (("Ctrl+;",), lambda: self.toggle_view("snap")),
            (("Ctrl+Shift+Y",), lambda: self.toggle_view("wireframe")),
            (("F3",), self.props.toggle_reference),
            (("F4",), self.toggle_console),
            (("Ctrl+F",), self.focus_view),
            (("F5",), self.toggle_inspector),
            (("F6",), self.compare),
            (("F11",), self.fullscreen),
            (("F1",), self.guide),
            (("Shift+F1",), lambda: self.guide(True)),
        ]:
            for key in keys:
                register(key, callback)
        for index, key in enumerate(("trace", "props", "layers", "code", "export"), start=1):
            register("Alt+" + str(index), lambda k=key: self.workspace(k))
        # Plain letters and clipboard commands are handled by keyPressEvent so
        # standard text editing remains native inside every text field.
        self.edit_bindings = {
            "Ctrl+Z": self.undo,
            "Ctrl+Y": self.redo,
            "Ctrl+Shift+Z": self.redo,
            "Ctrl+X": self.cut,
            "Ctrl+C": self.copy_objects,
            "Ctrl+V": self.paste,
            "Ctrl+A": self.doc.select_all,
            "Ctrl+Shift+A": lambda: self.layers._same(),
            "Ctrl+D": self.doc.duplicate,
            "Ctrl+G": lambda: self.props._boolean("combine"),
            "Ctrl+Shift+G": self.doc.split_parts,
            "Ctrl+]": lambda: self.doc.reorder("up"),
            "Ctrl+[": lambda: self.doc.reorder("down"),
            "Ctrl+Shift+]": lambda: self.doc.reorder("top"),
            "Ctrl+Shift+[": lambda: self.doc.reorder("bottom"),
        }

    def keyPressEvent(self, event):
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)):
            if event.key() == Qt.Key.Key_Escape:
                self.canvas.setFocus()
                return
            super().keyPressEvent(event)
            return
        key = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
        if key in self.edit_bindings:
            self.edit_bindings[key]()
            return
        if event.modifiers() == Qt.KeyboardModifier.NoModifier:
            for tool_key, (_, letter, _) in TOOLS.items():
                if key.upper() == letter:
                    self.set_tool(tool_key)
                    return
            if key == "T":
                self.text_path()
                return
            if key == "X":
                self.props.swap_colors()
                return
            if event.key() == Qt.Key.Key_Escape:
                self.canvas.escape()
                self.canvas.setFocus()
                return
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                self.canvas.delete_active()
                return
        super().keyPressEvent(event)

    def _context(self, pos):
        m = QMenu(self)
        self._menu_state()
        if self.canvas.tool == "node" and self.canvas.parts:
            for k, t in (
                ("smooth", "平滑节点"),
                ("corner", "转成角点"),
                ("delete", "删除锚点"),
                ("curve", "后一段转曲线"),
                ("line", "后一段转直线"),
                ("reverse", "反转方向"),
                ("close", "闭合 / 打开"),
            ):
                a = m.addAction(t)
                a.triggered.connect(lambda checked=False, key=k: self.canvas.node_action(key))
                a.setEnabled(bool(self.canvas.nodes) or k in ("reverse", "close"))
            m.addSeparator()
        for k in ("copy_ass", "copy_svg", "paste", "duplicate", "delete"):
            m.addAction(self.actions[k])
        if self.doc.selection:
            m.addSeparator()
            for k in ("node", "same", "budget", "perspective", "top", "bottom"):
                m.addAction(self.actions[k])
        m.exec(pos)
        m.deleteLater()

    def fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self._was_max else self.showNormal()
        else:
            self._was_max = self.isMaximized()
            self.showFullScreen()

    def toggle_inspector(self):
        if self.canvas.show_welcome:
            self._enter_canvas()
            return
        if self._focus_layout is not None:
            self.focus_view()
            self.inspector.show()
        else:
            self.inspector.setVisible(self.inspector.isHidden())
        self._sync_layout()
        self.queue()

    def grid_dialog(self):
        value, ok = QInputDialog.getInt(self, "网格间距", "画板像素", self.canvas.grid_size, 1, 500)
        if ok:
            self.canvas.grid_size = value
            self.canvas.update()

    def undo(self):
        if self.canvas.undo_point():
            return
        if self.canvas.drag:
            self.canvas.clear_gesture()
            return
        self.doc.undo()

    def redo(self):
        if not self.canvas.pen_nodes:
            self.doc.redo()

    def reverse(self):
        self.doc.patch(
            {
                i: replace(self.doc.items[i], path=self.doc.items[i].path.toReversed())
                for i in self.doc.editable
            },
            "反转方向",
        )

    def simplify_dialog(self):
        value, ok = QInputDialog.getDouble(self, "简化曲线", "最大偏差参考值（像素）", 0.8, 0.05, 100.0, 2)
        if ok:
            try:
                self.doc.simplify(value)
            except ValueError as e:
                self.problem("无法简化", e)

    def budget(self):
        if self.trace.has_result():
            source = self.trace.preview
            dialog = BudgetDialog(source, self, trace_settings=self.trace.opts)
            if dialog.exec():
                self.trace._set_opts(
                    replace(
                        self.trace.opts, face_limit=dialog.face_cap.value(), node_limit=dialog.node_cap.value()
                    )
                )
                self.trace.schedule(instant=True)
                if not self.trace.auto.isChecked():
                    self.trace.run()
            dialog.deleteLater()
            return
        if self.trace.enabled:
            self.toast("请等待描摹完成，或在右侧直接输入面数和锚点上限")
            return
        ids = (
            self.doc.editable
            if self.doc.selection
            else [i for i, s in enumerate(self.doc.items) if s.visible and not s.locked]
        )
        if not ids:
            self.toast("请先选择可编辑的对象")
            return
        source = [self.doc.items[i] for i in ids]
        dialog = BudgetDialog(source, self)
        if dialog.exec() and (dialog.face_cap.value() or dialog.node_cap.value()):
            changed = self.doc.reduce_in_place(ids, dialog.retained, dialog.output)
            self.toast("已精简，可使用 Ctrl+Z 撤销" if changed else "图形已满足当前上限")
        dialog.deleteLater()

    def recolor(self):
        if self.trace.enabled:
            self.toast("转为可编辑路径后即可重新着色")
            return
        from .recolor import Recolor

        try:
            d = Recolor(self.doc, self)
        except ValueError as e:
            self.toast(str(e))
            return
        if d.exec() and d.output:
            items, ids = d.output
            self.doc.set_items(items, "重新着色", ids if self.doc.selection else ())
            self.canvas.setFocus()
        d.deleteLater()

    def perspective(self):
        if self.trace.enabled or not self.doc.editable:
            self.toast("请先选择可编辑的矢量对象，再设置四角透视")
            return
        from .perspective_dialog import PerspectiveDialog

        try:
            dialog = PerspectiveDialog(self.doc, self)
        except ValueError as exc:
            self.toast(str(exc))
            return
        if dialog.exec() and dialog.output:
            self.doc.expand_each(dialog.output, "四角透视")
            self.canvas.switch("select")
            self.canvas.setFocus()
            self.toast("已完成透视，可继续编辑锚点或按 Ctrl+Z 撤销")
        dialog.deleteLater()

    def gradient(self):
        from .gradient_dialog import GradientDialog

        items = {i: self.doc.items[i] for i in self.doc.editable if self.doc.items[i].fill}
        if not items:
            self.toast("请先选择带填充色的图形")
            return
        dialog = GradientDialog(items, self)
        if dialog.exec():
            self.doc.expand_each(dialog.output, "渐变色带")
            self.canvas.switch("select")
            self.toast(f"已生成 {len(self.doc.selection)} 个可编辑对象")
        dialog.deleteLater()

    def text_path(self):
        d = TextPathDialog(self)
        if d.exec():
            self.set_tab("props")
            self.canvas.switch("select")
            center = self.doc.scene.artboard().center()
            shapes = [self.canvas.style_for(path, name) for name, path in d.outlines(center)]
            self.doc.add(shapes, "文字转曲")
            self.canvas.setFocus()
        d.deleteLater()

    def _settle(self):
        if self.canvas.pen_nodes:
            if len(self.canvas.pen_nodes) >= 2:
                self.canvas.finish_path()
            else:
                self.canvas.clear_gesture()
        if self.code.pending:
            self.code.apply()
            if self.code.pending:
                return False
        return True

    def confirm_close(self):
        if not (self.dirty or len(self.canvas.pen_nodes) >= 2):
            return True
        d = QMessageBox(self)
        d.setWindowTitle("保存更改")
        d.setIcon(QMessageBox.Icon.Question)
        d.setTextFormat(Qt.TextFormat.PlainText)
        d.setText(f"要保存对「{self.doc.title}」的更改吗？")
        d.setInformativeText("工程会保留图形、原始位图与描摹参数。")
        save = d.addButton("保存", QMessageBox.ButtonRole.AcceptRole)
        discard = d.addButton("不保存", QMessageBox.ButtonRole.DestructiveRole)
        cancel = d.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        d.setDefaultButton(save)
        d.setEscapeButton(cancel)
        d.exec()
        chosen = d.clickedButton()
        d.deleteLater()
        if chosen == save:
            return bool(self.save())
        return chosen == discard

    def _drop_recovery(self):
        if self._saving:
            self.pool.waitForDone()
        try:
            self.autopath.unlink(missing_ok=True)
        except OSError:
            pass
        self._last_snapshot = None

    def load_scene(
        self, scene, title="未命名", path="", options=None, dirty=False, trace=False, extras=None, palette=None
    ):
        self._clear_open()
        self._drop_recovery()
        self.trace.activate(False)
        self.canvas.clear_gesture()
        self.canvas.switch("select")
        self.canvas.divider = 0.5
        self.code.pending = False
        self.code.explicit_level = False
        self.code.format.choose("auto")
        self.code.origin.setChecked(False)
        self.code._key = None
        self._options_edited = False
        self.trace.next_source = (options, palette, trace)
        self.doc.reset(scene, path, title, dirty=dirty)
        self._saved_options = self.trace.opts
        self.trace.replace_trace.setChecked(True)
        self.trace.only_inside.setChecked(True)
        self.trace.view.choose("compare")
        self.canvas.set_mode("compare")
        self.code.start, self.code.end, self.code.layer, self.code.event_style = 0, 500, 0, "Default"
        self.code.placement = None
        self.code.reference_frame = None
        self.code.reference_strength = 85
        self.code.compact = True
        if isinstance(extras, dict):
            self.code.placement = Placement.load(extras.get("placement"))
            self.code.compact = bool(extras.get("compact", True))
            self.code.origin.setChecked(bool(extras.get("relative", False)))
            mode = extras.get("output_format", "auto")
            if isinstance(mode, str) and self.code.format.findData(mode) >= 0:
                self.code.format.choose(mode)
            level = extras.get("output_level")
            if type(level) is int and 1 <= level <= 8:
                self.code.level.choose(level)
                self.code.explicit_level = True
        if isinstance(extras, dict) and "timing" in extras:
            try:
                a, b, style, layer = extras["timing"]
                ass.events([], 1, int(a), int(b), str(style), int(layer))
                self.code.start, self.code.end, self.code.event_style, self.code.layer = (
                    int(a),
                    int(b),
                    str(style),
                    int(layer),
                )
            except (ValueError, TypeError, OverflowError):
                pass
        self._saved_timing = self._timing()
        self.set_tab("trace" if trace else "props")
        self.props.scroller.verticalScrollBar().setValue(0)
        self.trace.scroller.verticalScrollBar().setValue(0)
        self.canvas.fit()
        self.code.refresh()
        self.queue()

    def new(self):
        w, h = self.settings.get("new_size", [1920, 1080])
        d = NewDialog((w, h), self)
        if d.exec() and self.confirm_close():
            s = d.scene()
            self.settings["new_size"] = [s.width, s.height]
            self.load_scene(s)
        d.deleteLater()

    def _record_file(self, path):
        path = str(File(path).absolute())
        self.recent = [path] + [p for p in self.recent if p != path][:8]
        self.folder = str(File(path).parent)

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开图片、工程或矢量", self.folder, ALL_FILTER)
        if path:
            self.open_path(path, background=True)

    def _open_stamp(self):
        # A slow read must never overwrite work done while it was in flight.
        draft = self.code.editor.document().revision() if self.code.pending else None
        return (
            self.doc.scene,
            self.doc.filepath,
            self._timing(),
            self.trace.opts,
            draft,
            tuple((n.p.x(), n.p.y()) for n in self.canvas.pen_nodes),
        )

    def _clear_open(self):
        if self._opening is not None:
            self._opening = None
            self._open_delay.stop()
            self._open_pool.clear()
            if self.toast_label.text().startswith("正在打开 "):
                self.toast_timer.stop()
                self.toast_label.hide()

    def _loading_hint(self):
        if self._opening is not None:
            self.toast("正在打开 " + self._opening[1].name)

    def open_path(self, path, ask=True, *, background=False):
        file = File(path)
        if ask and not self.confirm_close():
            return False
        self._clear_open()
        if background:
            if self._open_pool is None:
                self._open_pool = QThreadPool(self)
                self._open_pool.setMaxThreadCount(2)
                self._open_delay = QTimer(self, singleShot=True, interval=145)
                self._open_delay.timeout.connect(self._loading_hint)
            if file.suffix.lower() in RASTER and self.trace.auto.isChecked():
                self.trace.worker.warm()
            token = object()
            task = OpenTask(token, file)
            self._opening = (token, file, self._open_stamp())
            task.signals.done.connect(self._opened, Qt.ConnectionType.QueuedConnection)
            self._open_delay.start()
            self._open_pool.start(task)
            return True
        try:
            result = imported_scene(file)
        except Exception as exc:
            self.problem("无法打开 " + file.name, exc)
            return False
        self._accept_open(file, *result)
        return True

    def _opened(self, token, result, error):
        if self._closing or not self._opening or self._opening[0] is not token:
            return
        _, file, before = self._opening
        self._clear_open()
        if before != self._open_stamp() or self.canvas.drag or QApplication.activeModalWidget() is not None:
            self.toast("已保留当前操作，未打开 " + file.name)
            return
        if result is None:
            self.problem("无法打开 " + file.name, error)
            return
        self._accept_open(file, *result)

    def _accept_open(self, file, scene, opt, extras, warnings, palette=None):
        is_project = file.suffix.lower() == PROJECT
        self.load_scene(
            scene,
            file.stem,
            str(file.absolute()) if is_project else "",
            opt,
            trace=scene.bitmap is not None and not scene.shapes,
            extras=extras,
            palette=palette,
        )
        self._record_file(file)
        if warnings:
            self.toast("，".join(warnings))

    def bitmap_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入位图", self.folder, BITMAP_FILTER)
        if path:
            try:
                image = read_image(path)
                self._put_bitmap(image, File(path).name)
                self.folder = str(File(path).parent)
            except Exception as e:
                self.problem("无法置入位图", e)

    def _put_bitmap(self, image, name):
        if image is None or image.isNull():
            self.toast("没有可读取的图片")
            return
        if image.width() * image.height() > 55_000_000:
            self.problem("图片过大", "请使用 5500 万像素以下的图片。")
            return
        image.setDevicePixelRatio(1.0)
        if not self.doc.items and self.doc.scene.bitmap is None and not self.doc.filepath and not self.dirty:
            self.load_scene(
                Scene(image.width(), image.height(), bitmap=image, source=name, reference_opacity=1.0),
                File(name).stem,
                trace=True,
            )
        else:
            self.doc.commit(
                replace(
                    self.doc.scene,
                    bitmap=image,
                    source=name,
                    region=None,
                    last_trace="",
                    show_bitmap=True,
                    reference_opacity=0.7,
                    width=max(image.width(), self.doc.scene.width),
                    height=max(image.height(), self.doc.scene.height),
                ),
                "更换参考图",
                selection=(),
            )
            self.canvas.fit()
            self.set_tab("trace")
            self.toast("已置入参考图，现有矢量仍保留在图层中")

    def place_svg(self):
        path, _ = QFileDialog.getOpenFileName(self, "置入 SVG 对象", self.folder, "SVG 文件 (*.svg)")
        if not path:
            return
        try:
            _, _, items, warnings = svg.read_svg(read_text(path))
            self.add_art(items, "置入 SVG")
            if warnings:
                self.toast("，".join(warnings))
        except Exception as e:
            self.problem("无法置入 SVG", e)

    def _timing(self):
        return (
            self.code.start,
            self.code.end,
            self.code.event_style,
            self.code.layer,
            self.code.placement,
            self.code.compact,
            self.code.origin.isChecked(),
            self.code.format.currentData(),
            self.code.level.currentData() if self.code.explicit_level else None,
        )

    def _extra(self):
        return {
            "title": self.doc.title,
            "timing": self._timing()[:4],
            "placement": self.code.placement.save() if self.code.placement else None,
            "compact": self.code.compact,
            "relative": self.code.origin.isChecked(),
            "output_format": self.code.format.currentData(),
            "output_level": self.code.level.currentData() if self.code.explicit_level else None,
        }

    def _base_name(self):
        title = self.doc.title
        return "".join("_" if k in '<>:"/\\|?*' else k for k in title).strip(" .") or "未命名"

    def save(self, as_new=False):
        if not self._settle():
            return False
        path = self.doc.filepath
        if not path or as_new:
            start = File(self.folder or File.home() / "Documents") / (self._base_name() + PROJECT)
            path, _ = QFileDialog.getSaveFileName(self, "保存 SVG2ASS 工程", str(start), "SVG2ASS 工程 (*.s2a)")
            if not path:
                return False
            if not path.lower().endswith(PROJECT):
                path += PROJECT
                if File(path).exists() and not self._overwrite(path):
                    return False
        return self.save_to(path)

    def save_to(self, path):
        try:
            save_project(path, self.doc.scene, self.trace.opts, self._extra())
        except Exception as e:
            self.problem("保存失败，已保留原文件", e)
            return False
        self.doc.mark_saved(str(path), File(path).stem)
        self._saved_timing = self._timing()
        self._saved_options = self.trace.opts
        self._options_edited = False
        self._record_file(path)
        self._drop_recovery()
        self.toast("已保存工程  ·  " + File(path).name)
        return True

    def _overwrite(self, path):
        result = QMessageBox.question(
            self,
            "文件已存在",
            "确认覆盖 " + File(path).name + " 吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return result == QMessageBox.StandardButton.Yes

    def export_dialog(self):
        if not self._settle():
            return
        if self.trace.enabled and self.doc.scene.bitmap is not None and not self.trace.has_result():
            self.toast("请先完成当前描摹预览，或切回属性面板导出已有图形")
            return
        if not (self.trace.has_result() or self.doc.for_output(False)):
            self.toast("没有可见的矢量图形")
            return
        d = ExportDialog(self.doc, self.code, self.trace, self.settings.get("export_kind", "ass"), self)
        if not d.exec():
            d.deleteLater()
            return
        kind, items, rect, opts = d.kind, d.items, d.rect, d.opts
        d.deleteLater()
        ext = "." + kind
        out = File(self.folder or File.home() / "Documents") / (self._base_name() + ext)
        if out.exists():
            out = out.with_name(out.stem + "-导出" + ext)
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 " + kind.upper(), str(out), kind.upper() + " (*" + ext + ")"
        )
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext
            if File(path).exists() and not self._overwrite(path):
                return
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            export_file(path, kind, items, rect, **opts)
        except Exception as e:
            self.problem("导出失败", e)
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.settings["export_kind"] = kind
        self.folder = str(File(path).parent)
        self.toast("已导出 " + File(path).name)

    def add_art(self, items, action="粘贴对象", offset=False):
        if not items:
            return
        self.set_tab("props")
        self.canvas.switch("select")
        if offset:
            items = [replace(s.moved(P(10, 10)), group="", before_solo=None) for s in items]
        self.doc.add(items, action)
        box = self.doc.selection_bounds(True)
        if not self.doc.scene.artboard().intersects(box):
            self.canvas.fit(True)
            self.toast("路径位于画板外，已缩放到选区")
        else:
            self.toast(f"{action}  ·  {len(items)} 项")

    def copy_ass(self):
        self.code.copy()

    def copy_objects(self):
        items = self.code.current_items()
        if not items:
            self.toast("没有可复制的对象")
            return
        try:
            mime = QMimeData()
            mime.setData(
                MIME, json.dumps([shape_data(s) for s in items], separators=(",", ":")).encode("utf-8")
            )
            mime.setText(self.code.full_code())
            QApplication.clipboard().setMimeData(mime)
            current = QApplication.clipboard().mimeData()
            if current is None or not current.hasFormat(MIME):
                raise OSError("系统剪贴板不可用")
            self.toast(f"已复制 {len(items):,} 个对象，可粘贴为 ASS 文本")
            return True
        except Exception as e:
            self.problem("复制失败", e)
            return False

    def cut(self):
        if self.doc.editable and not self.trace.enabled and self.copy_objects():
            self.doc.delete()

    def copy_svg(self):
        items = self.code.current_items()
        if not items:
            self.toast("暂无可复制的矢量内容")
            return
        scene = self.doc.scene
        try:
            content = svg.write_svg(items, scene.width, scene.height)
            mime = QMimeData()
            mime.setText(content)
            mime.setData("image/svg+xml", content.encode("utf-8"))
            QApplication.clipboard().setMimeData(mime)
            self.toast("已复制 SVG 源码")
        except Exception as e:
            self.problem("无法复制 SVG", e)

    def paste_bitmap(self):
        clip = QApplication.clipboard()
        image = clip.image()
        if image.isNull():
            m = clip.mimeData()
            if m and m.hasUrls():
                for u in m.urls():
                    if u.isLocalFile() and File(u.toLocalFile()).suffix.lower() in RASTER:
                        try:
                            self._put_bitmap(read_image(u.toLocalFile()), File(u.toLocalFile()).name)
                        except Exception as e:
                            self.problem("无法粘贴图像", e)
                        return
            self.toast("剪贴板里没有可用的位图")
            return
        self._put_bitmap(image, "剪贴板图像.png")

    def paste(self):
        mime = QApplication.clipboard().mimeData()
        if not mime:
            self.toast("剪贴板为空")
            return
        try:
            if mime.hasFormat(MIME):
                data = bytes(mime.data(MIME))
                if len(data) > 96 * 1024 * 1024:
                    raise ValueError("剪贴板内容过大")
                self.add_art(
                    [
                        replace(s, locked=False, group="", before_solo=None)
                        for s in decode_shapes(json.loads(data))
                    ],
                    offset=True,
                )
            elif mime.hasUrls() and mime.urls()[0].isLocalFile():
                paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
                if len(paths) > 1 or File(paths[0]).is_dir():
                    self.batch(paths)
                else:
                    self.open_path(paths[0], background=True)
            elif mime.hasFormat("image/svg+xml") or (mime.hasText() and "<svg" in mime.text()[:1024].lower()):
                src = (
                    bytes(mime.data("image/svg+xml")).decode("utf-8-sig")
                    if mime.hasFormat("image/svg+xml")
                    else mime.text()
                )
                w, h, items, warnings = svg.read_svg(src)
                if not self.dirty and (not self.doc.items and self.doc.scene.bitmap is None):
                    self.load_scene(Scene(w, h, tuple(items)), "粘贴的 SVG", dirty=True)
                else:
                    self.add_art(items, "粘贴 SVG")
                if warnings:
                    self.toast("，".join(warnings))
            elif mime.hasImage():
                self.paste_bitmap()
            elif mime.hasText():
                raw = mime.text().strip()
                if len(raw) < 768 and "\n" not in raw and File(raw.strip('"')).is_file():
                    self.open_path(raw.strip('"'), background=True)
                else:
                    self.add_art(
                        ass.read_ass(raw, self.code.input_level(), self.canvas.style.fill or "#111923"),
                        "粘贴绘图",
                    )
            else:
                self.toast("可粘贴图片、矢量对象、SVG 或 ASS 绘图代码")
        except Exception as e:
            self.problem("粘贴失败", e)

    def batch(self, paths=()):
        from .batch_dialog import BatchDialog

        dialog = BatchDialog(self, paths)
        dialog.exec()
        dialog.deleteLater()

    def _drop_feedback(self, active, count=1):
        if self.canvas.drop_active != active:
            self.canvas.drop_active = active
            self.canvas.update()
        if self.canvas.show_welcome:
            title = "松开以批量转换" if count > 1 else "松开以导入"
            self._intro_title.setText(title if active else "拖入图片或 SVG")

    def dragEnterEvent(self, e):
        m = e.mimeData()
        if m.hasUrls() or m.hasImage() or m.hasText() or m.hasFormat("image/svg+xml"):
            self._drop_feedback(True, len(m.urls()) if m.hasUrls() else 1)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._drop_feedback(False)
        e.accept()

    def dropEvent(self, e):
        self._drop_feedback(False)
        data = e.mimeData()
        try:
            if data.hasUrls() and data.urls()[0].isLocalFile():
                path = data.urls()[0].toLocalFile()
                if len(data.urls()) > 1 or File(path).is_dir():
                    paths = [u.toLocalFile() for u in data.urls() if u.isLocalFile()]
                    QTimer.singleShot(0, lambda: self.batch(paths))
                elif e.modifiers() & Qt.KeyboardModifier.ShiftModifier and File(path).suffix.lower() in RASTER:
                    self._put_bitmap(read_image(path), File(path).name)
                else:
                    self.open_path(path, background=True)
            elif data.hasImage():
                self._put_bitmap(QImage(data.imageData()), "拖入的位图.png")
            elif data.hasText() or data.hasFormat("image/svg+xml"):
                raw = data.text() if data.hasText() else bytes(data.data("image/svg+xml")).decode("utf-8-sig")
                if "<svg" in raw[:1024].lower():
                    self.add_art(svg.read_svg(raw)[2], "置入 SVG")
                else:
                    self.add_art(ass.read_ass(raw), "置入代码")
            e.acceptProposedAction()
        except Exception as exc:
            self.problem("不能导入该内容", exc)

    def autosave(self):
        if self._saving or self._closing:
            return
        if not self.dirty:
            if self._last_snapshot is not None:
                self._drop_recovery()
            return
        draft_key = (self.code.editor.document().revision(), self.doc.selection) if self.code.pending else None
        key = (self.doc.scene, self.trace.opts, self._timing(), draft_key)
        if key == self._last_snapshot:
            return
        self._saving = True
        self._saving_key = key
        meta = self._extra()
        if self.code.pending:
            meta["draft"] = self.code.draft_snapshot()
        worker = SaveTask(self.autopath, self.doc.scene, self.trace.opts, meta)
        worker.signals.done.connect(self._autosaved)
        self.pool.start(worker)

    def _autosaved(self, error):
        self._saving = False
        if error:
            self.toast("恢复副本写入失败，请手动保存")
            logging.warning("Auto-save failed: %s", error)
        else:
            self._last_snapshot = self._saving_key
        self._saving_key = None

    def recover(self):
        for path in sorted(self.cache_dir.glob("session-*.s2a"), key=lambda p: p.stat().st_mtime, reverse=True):
            if path == self.autopath:
                continue
            claim = QLockFile(str(path) + ".lock")
            claim.setStaleLockTime(0)
            if not claim.tryLock(5):
                continue
            try:
                scene, opts, extras = open_project(path)
                title = str(extras.get("title") or "未命名")
                d = QMessageBox(self)
                d.setWindowTitle("发现恢复副本")
                d.setTextFormat(Qt.TextFormat.PlainText)
                d.setText("检测到上一次未正常关闭的工程「" + title + "」。")
                d.setInformativeText(
                    "副本时间 " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
                )
                restore = d.addButton("恢复工程", QMessageBox.ButtonRole.AcceptRole)
                later = d.addButton("稍后", QMessageBox.ButtonRole.RejectRole)
                discard = d.addButton("丢弃副本", QMessageBox.ButtonRole.DestructiveRole)
                d.setDefaultButton(restore)
                d.setEscapeButton(later)
                d.exec()
                chosen = d.clickedButton()
                d.deleteLater()
                if chosen == restore:
                    self.load_scene(scene, title + " · 恢复", options=opts, dirty=True, extras=extras)
                    if self.code.restore_draft(extras.get("draft")):
                        self.toast("已恢复未应用的 ASS 草稿。按 Ctrl+Enter 应用，Esc 舍弃。")
                    try:
                        os.replace(path, self.autopath)
                    except OSError:
                        pass
                    return True
                if chosen == discard:
                    path.unlink(missing_ok=True)
            except Exception as e:
                logging.warning("Could not open recovery file: %s", e)
            finally:
                claim.unlock()
        return False

    def guide(self, keyboard=False):
        from .help_sheet import reference

        if keyboard not in self._help_windows:
            self._help_windows[keyboard] = reference(self, keyboard)
        dialog = self._help_windows[keyboard]
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "coords"):
            self.coords.setVisible(
                not self.canvas.show_welcome and e.size().height() >= 600 and e.size().width() >= 1000
            )
            self.queue()

    def closeEvent(self, e):
        if not self._closing and not self.confirm_close():
            e.ignore()
            return
        self._closing = True
        self._clear_open()
        self.auto.stop()
        self.trace.cancel(quiet=True)
        self.trace.worker.close()
        self.code.shutdown()
        self._drop_recovery()
        self.guard.unlock()
        self.settings.update(
            folder=self.folder,
            recent=self.recent,
            inspector=self._panel_width,
            layout_version=2,
            folded=self._code_layout[0] if self._code_layout else self.code.collapsed,
            console=self._code_height,
            auto_trace=self.trace.auto.isChecked(),
            grid_size=self.canvas.grid_size,
            maximized=self.isMaximized(),
            window=[self.normalGeometry().width(), self.normalGeometry().height()],
        )
        self.settings.update({key: getattr(self.canvas, key) for key in self.toggles})
        try:
            save_text(self.pref, json.dumps(self.settings, ensure_ascii=False, indent=2))
        except OSError:
            pass
        e.accept()


def prepare_app():
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SVG2ASS.Desktop.1")
        except Exception:
            pass
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName(NAME)
    app.setApplicationDisplayName(NAME)
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(icon("logo"))
    from PySide6.QtCore import QLibraryInfo, QTranslator

    if not hasattr(app, "_zh_translator"):
        translator = QTranslator(app)
        if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            app.installTranslator(translator)
        app._zh_translator = translator
    if app.platformName() == "offscreen":
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "segoeuib.ttf", "consola.ttf"):
            f = File(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
            if f.exists():
                QFontDatabase.addApplicationFont(str(f))
    install_style(app)
    from .native_frame import install

    install(app)
    return app


def launch(args):
    app = prepare_app()
    data = File(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    data.mkdir(parents=True, exist_ok=True)
    from logging.handlers import RotatingFileHandler

    logging.basicConfig(
        handlers=[
            RotatingFileHandler(str(data / "svg2ass.log"), maxBytes=512000, backupCount=2, encoding="utf-8")
        ],
        format="%(asctime)s %(levelname)s %(message)s",
        level=logging.WARNING,
    )

    def report(t, v, tb):
        logging.error("Application error", exc_info=(t, v, tb))
        QMessageBox.warning(None, "SVG2ASS", "操作未完成，工程仍保留在内存中。请先另存工程。\n" + short(str(v)))

    sys.excepthook = report
    window = MainWindow(data)
    screen = app.primaryScreen().availableGeometry()
    w, h = window.settings.get("window", [1440, 900])
    window.resize(min(max(1000, int(w)), screen.width() - 25), min(max(675, int(h)), screen.height() - 32))
    files = [v for v in args if not v.startswith("--")]
    start_empty = not files and "--blank" not in args
    if start_empty:
        size = window.settings.get("new_size", [1920, 1080])
        window.load_scene(Scene(*size))
        window.welcome()
    if window.settings.get("maximized", False) or screen.width() < 1300 or screen.height() < 760:
        window.showMaximized()
    else:
        window.show()
    if files:
        # Let the native frame paint before opening an expensive project.
        QTimer.singleShot(0, window, lambda: window.open_path(files[0], ask=False, background=True))
    elif "--blank" in args:
        window.load_scene(Scene(1920, 1080))
    else:
        window.recover()
    QTimer.singleShot(180, window, window.prepare_tracing)
    return app.exec()
