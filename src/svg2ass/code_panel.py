"""Editable ASS console. Automatic mode preserves colour without extra clicks."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QKeySequence,
    QPainter,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QWidget,
)

from . import ass
from .geometry import P, Path, union_rects
from .icons import ACCENT, icon
from .widgets import Combo, btn, check, hbox, label, row, spin, tool, vbox


class CodeColors(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        self.rules = []
        for pattern, color, bold in (
            (r"(?<![A-Za-z])(?:m|n|l|b|s|p|c)(?=\s)", "#82d3c8", True),
            (r"\\[a-zA-Z0-9]+", "#e5b77e", False),
            (r"&H[0-9A-Fa-f]+&", "#e993a7", False),
            (r"^Dialogue: [^,]*,[^,]*,[^,]*,", "#92b6f6", False),
        ):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            if bold:
                fmt.setFontWeight(QFont.Weight.Bold)
            self.rules.append((re.compile(pattern), fmt))

    def highlightBlock(self, text):
        if len(text) > 16000:
            return
        for exp, fmt in self.rules:
            for m in exp.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)


class SummaryLabel(QLabel):
    """Show whole fields in narrow layouts instead of cutting a number in two."""

    def __init__(self):
        super().__init__()
        self.setObjectName("tiny")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.full = ""

    def setText(self, text):
        self.full = text
        self.setToolTip(text)
        self.refit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refit()

    def refit(self):
        parts = self.full.split("  ·  ")
        metrics = self.fontMetrics()
        room = max(0, self.width() - 3)
        while len(parts) > 1 and metrics.horizontalAdvance("  ·  ".join(parts)) > room:
            parts.pop()
        visible = metrics.elidedText("  ·  ".join(parts), Qt.TextElideMode.ElideRight, room)
        if visible != self.text():
            super().setText(visible)


class CodeEdit(QPlainTextEdit):
    commit = Signal()
    cancel = Signal()

    copy_complete = Signal()
    excerpt = False

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.document().isEmpty() and self.accessibleDescription():
            # A CJK placeholder in Consolas makes Qt enumerate fallback fonts on
            # first paint. Keep code monospaced and draw this hint in the UI font.
            painter = QPainter(self.viewport())
            painter.setFont(QApplication.font())
            painter.setPen(QColor("#9399a3"))
            area = self.viewport().rect().adjusted(5, 4, -4, -2)
            painter.drawText(
                area,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                self.accessibleDescription(),
            )
            painter.end()

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasImage() or mime.hasFormat("image/svg+xml"):
            # File and image drops belong to the whole window, even here.
            event.ignore()
            return
        super().dragEnterEvent(event)

    def _all_selected(self):
        cur = self.textCursor()
        return (
            self.excerpt
            and cur.selectionStart() == 0
            and cur.selectionEnd() == self.document().characterCount() - 1
        )

    def contextMenuEvent(self, event):
        if self._all_selected():
            menu = QMenu(self)
            menu.addAction("复制完整代码", self.copy_complete.emit)
            menu.exec(event.globalPos())
            menu.deleteLater()
            return
        super().contextMenuEvent(event)

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.StandardKey.Copy) and self._all_selected():
            self.copy_complete.emit()
            e.accept()
            return
        if (
            e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and e.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self.commit.emit()
            return
        if e.key() == Qt.Key.Key_Escape:
            self.cancel.emit()
            return
        super().keyPressEvent(e)


class Timing(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.setWindowTitle("ASS 事件设置")
        self.setMinimumWidth(365)
        lay = vbox(self, 13, 20)
        self.style = QLineEdit(panel.event_style)
        self.start = QLineEdit(ass.time_string(panel.start))
        self.end = QLineEdit(ass.time_string(panel.end))
        self.layer = spin(0, 9999, panel.layer, width=120)
        for text, w in (("样式", self.style), ("开始", self.start), ("结束", self.end), ("层级", self.layer)):
            w.setFixedHeight(32)
            a = label(text, "muted")
            a.setFixedWidth(60)
            lay.addWidget(row(a, (w, 1)))
        self.compact = check("合并相邻且互不重叠的同色对象", value=panel.compact)
        lay.addWidget(self.compact)
        lay.addWidget(label("粘贴事件时，目标字幕应已有对应样式。时间精确到百分之一秒。", "tiny", True))
        lay.addWidget(row(None, btn("取消", self.reject), btn("确定", self.accept, role="primary")))

    def accept(self):
        try:
            a, b = ass.parse_time(self.start.text()), ass.parse_time(self.end.text())
            style = self.style.text().strip()
            ass.events([], 1, a, b, style, self.layer.value())
            self.result_values = (a, b, style, self.layer.value())
        except ValueError as e:
            QMessageBox.warning(self, "请检查事件设置", str(e))
            return
        super().accept()


@dataclass(frozen=True, slots=True)
class DrawingOutput:
    """A render request reads no controls or mutable document state."""

    mode: str
    level: int
    origin: P
    placement: object
    start: int
    end: int
    style: str
    layer: int
    compact: bool

    def render(self, items):
        if not items:
            return ""
        if self.mode == "path":
            return ass.to_path(items, self.level, self.origin, self.placement)
        if self.mode == "tags":
            return "\r\n".join(ass.tags(items, self.level, self.origin, placement=self.placement))
        if self.mode == "events":
            return ass.events(
                items,
                self.level,
                self.start,
                self.end,
                self.style,
                self.layer,
                self.origin,
                self.compact,
                self.placement,
            )
        return ass.as_clip(items, self.level, self.mode == "iclip", self.origin, self.placement)

    def prepare(self, items):
        # Qt geometry uses implicit sharing. Give the background reader its
        # own value objects and leave the originals with the canvas.
        detached = [replace(item, path=Path(item.path)) for item in items]
        return self.render(detached)


class CodePanel(QFrame):
    toast = Signal(str)
    toggled = Signal(bool)
    updated = Signal(int)
    timingChanged = Signal()

    def __init__(self, doc, canvas, trace):
        super().__init__()
        self.setObjectName("assPanel")
        self.doc = doc
        self.canvas = canvas
        self.trace = trace
        self.collapsed = False
        self.explicit_level = False
        self.pending = False
        self.formatting = False
        self.is_preview = False
        self.cached = ""
        self._pending_render = self._render_job = self._renderer = None
        self._idle_render = QTimer(self, singleShot=True, interval=140)
        self._idle_render.timeout.connect(self._prepare_full)
        self.elided = False
        self._key = None
        self._draft_scene = None
        self._draft_ids = ()
        self._origin = P()
        self._format = "path"
        self._level = 1
        self._count = 0
        self.placement = None
        self.reference_frame = None
        self.reference_strength = 85
        self.compact = True
        self.start, self.end, self.event_style, self.layer = 0, 500, "Default", 0
        lay = vbox(self, 0)
        head = QWidget()
        head.setFixedHeight(46)
        bar = hbox(head, 7, (12, 5, 12, 5))
        self.fold = tool("collapse", "展开 / 收起  F4", self.toggle, size=25, px=15)
        bar.addWidget(self.fold)
        self.title = label("ASS 代码", "strong")
        bar.addWidget(self.title)
        self.format = Combo(
            [
                ("自动", "auto"),
                ("纯路径", "path"),
                ("绘图标签", "tags"),
                ("分层事件", "events"),
                ("裁剪", "clip"),
                ("反向裁剪", "iclip"),
            ],
            h=28,
        )
        self.format.setFixedWidth(104)
        self.format.setToolTip("自动模式下，单色生成路径，同色外描边使用绘图标签，多色保留为分层事件")
        self.format.setAccessibleName("ASS 输出形式")
        self.format.currentIndexChanged.connect(self._format_changed)
        bar.addWidget(self.format)
        self.level = Combo([("\\p" + str(i), i) for i in range(1, 9)], h=28)
        self.level.setFixedWidth(66)
        self.level.setAccessibleName("绘图精度")
        self.level.setToolTip("坐标倍率为 2 的 p−1 次幂。默认纯路径 p1，带标签 p4。")
        self.level.currentIndexChanged.connect(self._level_changed)
        bar.addWidget(self.level)
        self.settings_button = tool("props", "ASS 设置", self._settings, 29, px=18)
        self.options = QMenu(self)
        self.origin = QAction("相对坐标（左上角归零）", self.options)
        self.origin.setCheckable(True)
        self.origin.triggered.connect(self._option)
        self.options.addAction(self.origin)
        self.options.addSeparator()
        self.destination = self.options.addAction(icon("placement"), "字幕定位…", self.set_placement)
        self.timing = self.options.addAction(icon("clock"), "事件时间与样式…", self.set_timing)
        bar.addWidget(self.settings_button)
        self.info = SummaryLabel()
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.info, 1)
        self.reset_btn = tool("reload", "舍弃输入，恢复画布代码  Esc", self.discard, 26)
        self.apply_btn = btn("应用", self.apply, role="flat", h=28, tip="解析并应用代码  Ctrl+Enter")
        self.copy_btn = btn(
            "复制代码", self.copy, "duplicate", role="copyCode", h=30, tip="复制完整 ASS 代码  Ctrl+Shift+C"
        )
        bar.addWidget(self.reset_btn)
        bar.addWidget(self.apply_btn)
        bar.addWidget(self.copy_btn)
        self._copied = QTimer(self, singleShot=True, interval=1100)
        self._copied.timeout.connect(self._reset_copy)
        lay.addWidget(head)
        self.body = QWidget()
        inner = vbox(self.body, 0, (13, 0, 13, 10))
        self.editor = CodeEdit()
        self.editor.copy_complete.connect(self.copy)
        self.editor.setObjectName("drawingCode")
        self.editor.setAccessibleName("ASS 绘图代码编辑器")
        self.editor.setTabChangesFocus(True)
        self.editor.setAccessibleDescription("在此粘贴 m、l、b 绘图路径或 ASS 事件，Ctrl+Enter 应用到画布")
        font = QFont("Consolas")
        font.setPixelSize(14)
        self.editor.setFont(font)
        self.editor.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.editor.setMinimumHeight(50)
        self.editor.textChanged.connect(self._edited)
        self.editor.commit.connect(self.apply)
        canvas.gestureChanged.connect(self._copy_state)
        self.editor.cancel.connect(self.discard)
        self.highlight = CodeColors(self.editor.document())
        inner.addWidget(self.editor)
        lay.addWidget(self.body, 1)
        self.delay = QTimer(self, singleShot=True, interval=52)
        self._clear_preview = QTimer(self, singleShot=True, interval=155)
        self._clear_preview.timeout.connect(self.refresh)
        self.delay.timeout.connect(self.refresh)
        doc.selectionChanged.connect(self.queue)
        doc.changed.connect(self._scene)
        trace.stateChanged.connect(self._preview_state)
        self.refresh()

    def _settings(self):
        self.options.exec(self.settings_button.mapToGlobal(self.settings_button.rect().bottomLeft()))

    def _preview_state(self):
        # Publish fresh code in the same UI event as the finished preview.
        # A user who immediately clicks Copy must get this exact result.
        if (
            self.trace.enabled
            and self.trace.auto.isChecked()
            and self.is_preview
            and self._count
            and not self.pending
            and self.canvas.preview
            and not self.trace.has_result()
        ):
            # Avoid a flash of empty text between two fast previews. The old
            # text must be unselectable and cannot be copied in this interval.
            self._stop_render()
            self._key = None
            self.copy_btn.setEnabled(False)
            self.editor.setEnabled(False)
            self.info.setText("正在更新预览…")
            if not self._clear_preview.isActive():
                self._clear_preview.start()
            return
        if self.trace.enabled or not self.editor.isEnabled():
            self.refresh()
        else:
            self.queue()

    def _scene(self, action):
        if action == "打开":
            self.pending = False
            self._key = None
        self.queue()

    def toggle(self):
        self.collapsed = not self.collapsed
        self.body.setVisible(not self.collapsed)
        self.fold.setIcon(icon("expand" if self.collapsed else "collapse"))
        self.setMinimumHeight(45 if self.collapsed else 105)
        self.setMaximumHeight(45 if self.collapsed else 600)
        self.toggled.emit(self.collapsed)
        if not self.collapsed:
            self.queue()

    def _level_changed(self):
        self.explicit_level = True
        self._option()

    def _format_changed(self):
        self.explicit_level = False
        self._option()

    def _option(self):
        if self.pending:
            self.toast.emit("应用或放弃正在编辑的代码后，才能重新生成")
        else:
            self._key = None
            self.refresh()

    def set_timing(self):
        dialog = Timing(self)
        if dialog.exec():
            self.start, self.end, self.event_style, self.layer = dialog.result_values
            self.compact = dialog.compact.isChecked()
            self.timingChanged.emit()
            self._option()
        dialog.deleteLater()

    def set_placement(self):
        if self.pending:
            self.toast.emit("请先应用或放弃正在编辑的绘图代码")
            return
        from .placement_dialog import PlacementDialog

        d = PlacementDialog(self)
        if d.exec():
            self.placement = d.result_data
            self.origin.setChecked(d.origin)
            self.timingChanged.emit()
            self._option()
        d.deleteLater()

    def queue(self, *args):
        if self.pending:
            return
        self.delay.start()

    def _edited(self):
        if self.formatting or self.editor.isReadOnly():
            return
        if not self.pending:
            self._draft_scene = self.doc.scene
            self._draft_ids = self.doc.selection
        self.pending = True
        self._buttons()
        scope = "到选区" if self._draft_ids else "到全部可见对象" if self.doc.items else "到画布"
        self.info.setText("应用" + scope + "  ·  Ctrl+Enter")
        self.info.setStyleSheet("color:#f0c784;")

    def draft_snapshot(self):
        if not self.pending:
            return None
        return {
            "text": self.editor.toPlainText(),
            "ids": sorted(self._draft_ids),
            "stale": self.doc.scene is not self._draft_scene or self.doc.selection != self._draft_ids,
            "origin": [self._origin.x(), self._origin.y()],
        }

    def restore_draft(self, draft):
        """Reopen a recovery-only text draft without parsing or applying it."""
        if not isinstance(draft, dict) or not isinstance(draft.get("text"), str):
            return False
        ids = draft.get("ids", [])
        invalid = not isinstance(ids, list) or not all(
            type(i) is int and 0 <= i < len(self.doc.items) for i in ids
        )
        self.doc.select([] if invalid else ids)
        self.refresh()
        origin = draft.get("origin")
        if (
            isinstance(origin, list)
            and len(origin) == 2
            and all(type(n) in (int, float) and -1e8 <= n <= 1e8 for n in origin)
        ):
            self._origin = P(*origin)
        self.editor.setReadOnly(False)
        self.editor.setPlainText(draft["text"])
        if not self.pending:
            self._edited()
        if invalid or draft.get("stale"):
            # A different scene was open when the draft was last changed.
            # In this case apply() will ask to insert instead of replacing.
            self._draft_scene = None
        if self.collapsed:
            self.toggle()
        self.editor.setFocus()
        self.info.setText("已恢复草稿  ·  Ctrl+Enter 应用")
        return True

    def _copy_state(self):
        self.copy_btn.setEnabled(
            self.editor.isEnabled() and bool(self.pending or self.canvas.pen_nodes or self._count)
        )

    def _buttons(self):
        self.reset_btn.setVisible(self.pending)
        self.apply_btn.setVisible(self.pending)
        self.format.setEnabled(not self.pending)
        self.settings_button.setEnabled(not self.pending)
        self.settings_button.setIcon(
            icon("props", ACCENT if self.placement or self.origin.isChecked() else "#c6ccd3")
        )
        self.origin.setEnabled(not self.pending)
        self.timing.setEnabled(not self.pending)
        self.destination.setEnabled(not self.pending)
        self.destination.setIcon(icon("placement", ACCENT if self.placement else "#d4d4d4"))
        self.destination.setToolTip(
            (
                f"定位到 {self.placement.width} × {self.placement.height}"
                f"    X {self.placement.x:g}   Y {self.placement.y:g}   {self.placement.percent:g}%"
            )
            if self.placement
            else "字幕定位  ·  调整输出分辨率、缩放及位置"
        )
        self._copy_state()

    def current_items(self):
        if self.trace.enabled and self.doc.scene.bitmap is not None:
            return self.trace.preview if self.trace.has_result() else []
        return self.doc.for_output()

    def output_mode(self, items):
        mode = self.format.currentData()
        if mode != "auto":
            return mode
        if items and all(
            s.fill
            and s.stroke
            and s.outside
            and s.opacity == 1
            and (s.fill, s.stroke, s.width) == (items[0].fill, items[0].stroke, items[0].width)
            for s in items
        ):
            # A uniform keyline can be represented in one native drawing.
            if len(items) <= 96 and sum(s.path.elementCount() for s in items) < 440:
                return "tags" if len(list(ass.tags(items, 4))) == 1 else "events"
            return "events"
        colors = set()
        for s in items:
            if s.fill:
                colors.add((s.fill, s.opacity))
            if s.stroke:
                colors.add((s.stroke, s.opacity))
            if len(colors) > 1:
                return "events"
        if items and (
            self.placement or any(i.opacity < 1 for i in items) or any(i.fill and i.stroke for i in items)
        ):
            return "tags" if len(items) == 1 and not (items[0].fill and items[0].stroke) else "events"
        # Rounding the handles of a tiny curve to whole pixels can undo
        # subpixel smoothing. Keep the scale in the tags when using Auto.
        source = self.doc.scene.bitmap
        if (
            items
            and source is not None
            and self.trace.opts.mode == "spline"
            and (self.trace.opts.smoothness or self.trace.opts.deburr)
            and (self.is_preview or self.doc.scene.last_trace)
            and max((self.doc.scene.region or (0, 0, source.width(), source.height()))[2:]) <= 256
            and any(s.path.elementAt(i).isCurveTo() for s in items for i in range(s.path.elementCount()))
        ):
            return "tags" if len(list(ass.tags(items, 4))) == 1 else "events"
        return "path"

    def _stop_render(self):
        self._idle_render.stop()
        self._pending_render = None
        if self._render_job is not None:
            self._render_job.cancel()
            self._render_job = None

    def _prepare_full(self):
        if not self._pending_render or self.pending:
            return
        if self._renderer is None:
            from concurrent.futures import ThreadPoolExecutor

            self._renderer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ass-output")
        request, items = self._pending_render
        self._pending_render = None
        self._render_job = self._renderer.submit(request.prepare, items)

    def shutdown(self):
        self._clear_preview.stop()
        self.delay.stop()
        self._stop_render()
        if self._renderer is not None:
            self._renderer.shutdown(wait=True, cancel_futures=True)
            self._renderer = None

    def refresh(self, force=False):
        if self.pending:
            return
        self.delay.stop()
        self._clear_preview.stop()
        self.editor.setEnabled(True)
        self.is_preview = self.trace.enabled and self.doc.scene.bitmap is not None
        key = (
            self.doc.scene,
            self.doc.selection,
            self.is_preview,
            self.trace.proof if self.is_preview else None,
            self.trace.has_result(),
            id(self.trace.preview),
            self.format.currentData(),
            self.explicit_level,
            self.level.currentData() if self.explicit_level else 0,
            self.origin.isChecked(),
            self.placement,
            self.compact,
            self.start,
            self.end,
            self.event_style,
            self.layer,
        )
        if key == self._key and not force:
            return
        self._key = key
        self._stop_render()
        if self._copied.isActive():
            self._reset_copy()
        items = self.current_items()
        self._format = self.output_mode(items)
        if not self.explicit_level:
            self.level.choose(4 if self._format in ("tags", "events") else 1)
        self._level = self.level.currentData() or 1
        self._origin = (
            union_rects(s.extents() for s in items).topLeft() if self.origin.isChecked() and items else P()
        )
        self._count = len(items)
        elements = sum(s.path.elementCount() for s in items)
        abbreviated = not force and elements > 12000
        request = DrawingOutput(
            self._format,
            self._level,
            P(self._origin),
            self.placement,
            self.start,
            self.end,
            self.event_style,
            self.layer,
            self.compact,
        )
        try:
            if abbreviated:
                head = []
                n = 0
                for item in items:
                    head.append(item)
                    n += item.path.elementCount()
                    if n >= 640:
                        break
                code = request.render(head)
                if len(head) == len(items):
                    # One very large path can already contain the whole drawing.
                    self.cached = code
                    abbreviated = False
                else:
                    self.cached = ""
                    if elements <= 400000:
                        self._pending_render = (request, tuple(items))
                        self._idle_render.start()
            else:
                code = request.render(items)
                self.cached = code
        except (ValueError, RuntimeError, OverflowError) as exc:
            self.toast.emit(str(exc))
            code = self.cached = ""
        # The editor is a window into the full data, never a truncated export.
        self.elided = abbreviated or len(code) > 36000
        self.editor.excerpt = self.elided
        self._abbreviated = abbreviated
        self.formatting = True
        try:
            self.editor.setReadOnly(self.is_preview or self.elided)
            self.editor.setAccessibleDescription(
                "正在等待描摹结果"
                if self.is_preview
                else "在此粘贴 m、l、b 绘图路径或 ASS 事件，Ctrl+Enter 应用到画布"
            )
            body = code[:2500].rstrip() + "\n..." if self.elided else code
            if not self.is_preview or body.replace("\r\n", "\n") != self.editor.toPlainText():
                self.editor.setPlainText(body)
            self.editor.document().setModified(False)
        finally:
            self.formatting = False
        title = {
            "path": "纯路径",
            "tags": "绘图标签",
            "events": "分层事件",
            "clip": "裁剪",
            "iclip": "反向裁剪",
        }[self._format]
        source = "预览" if self.is_preview else "选区" if self.doc.selection else "全图"
        if not items:
            info = "预览中" if self.is_preview else ""
        elif abbreviated:
            info = f"{source}  ·  {title}  ·  按需生成"
        else:
            info = f"{source}  ·  {title}  ·  {len(code):,} 字符"
        if self._format in ("path", "clip", "iclip") and len({s.fill or s.stroke for s in items}) > 1:
            info = "合为单色  ·  " + info
        if self.elided:
            info = "节选，复制可取全文  ·  " + info
        if self.placement:
            info = f"{self.placement.width} × {self.placement.height}  ·  " + info
        self.info.setStyleSheet("")
        self.info.setText(info)
        self.info.setToolTip(info + "。纯路径不包含颜色。如需保留分层，请用分层事件。")
        self.updated.emit(-1 if abbreviated else len(code))
        self._buttons()
        self.copy_btn.setEnabled(bool(items or self.canvas.pen_nodes))

    def full_code(self):
        if self.pending:
            return self.editor.toPlainText()
        self.refresh()
        if self._abbreviated and self._render_job is not None:
            job = self._render_job
            if job.running() or job.done():
                try:
                    self.cached = job.result()
                    self._abbreviated = False
                except (ValueError, RuntimeError, OverflowError):
                    # Use the same reporting path as a synchronous request.
                    pass
                finally:
                    self._render_job = None
        if self._abbreviated:
            self.refresh(True)
        return self.cached

    def _reset_copy(self):
        self._copied.stop()
        self.copy_btn.setIcon(icon("duplicate"))

    def copy(self):
        if self.canvas.pen_nodes:
            self.canvas.finish_path()
        try:
            text = self.full_code()
            if not text:
                self.toast.emit("请先绘制图形、选择路径或完成描摹预览")
                return
            QApplication.clipboard().setText(text)
            self.copy_btn.setIcon(icon("tick", "#8ad8bb"))
            self._copied.start()
            if self.pending:
                note = "已复制输入内容"
            elif self._format == "events":
                note = f"已复制 {len(text.splitlines())} 行 ASS 事件"
            elif self._format == "path":
                note = f"已复制纯路径，绘图精度 \\p{self._level}"
            else:
                note = "已复制 ASS 代码"
            self.toast.emit(f"{note}  ·  {len(text):,} 字符")
        except (ValueError, RuntimeError) as e:
            self.toast.emit(str(e))

    def discard(self):
        self.pending = False
        self._key = None
        self.refresh()
        self.canvas.setFocus()

    def input_level(self):
        # A bare path from the clipboard is p1 by convention. A generated
        # multi-colour event defaults to p4, with its own explicit drawing tag.
        return (self.level.currentData() or 1) if self.explicit_level else 1

    def apply(self):
        if not self.pending:
            return
        raw = self.editor.toPlainText()
        if (
            raw.strip() == self.cached.replace("\r\n", "\n").strip()
            and (self.level.currentData() or 1) == self._level
        ):
            self.discard()
            return
        ids = [
            i
            for i, s in enumerate(self.doc.items)
            if s.visible and s.opacity > 0 and (not self.doc.selection or i in self.doc.selection)
        ]
        selected = [self.doc.items[i] for i in ids]
        try:
            level = self.input_level()
            fill = (selected[0].fill if selected else self.canvas.style.fill) or "#151a22"
            items = ass.read_ass(raw, level, fill)
            if self.placement:
                items = self.placement.transform(items, self._origin, inverse=True)
            elif self.origin.isChecked() and self._origin != P():
                items = [s.moved(self._origin) for s in items]
        except (ValueError, OverflowError, IndexError) as e:
            self.toast.emit(str(e))
            self.editor.setFocus()
            return
        changed = self.doc.scene is not self._draft_scene or self.doc.selection != self._draft_ids
        if changed:
            if (
                QMessageBox.question(
                    self,
                    "选区已变更",
                    "编辑代码期间画布已更改。要将代码添加为新对象吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        if not changed and (any(s.locked for s in selected) or (self.doc.selection and not ids)):
            self.toast.emit("目标包含锁定或不可见对象，请先解锁，或仅选择可编辑对象")
            return
        self.pending = False
        self._key = None
        if changed or not ids:
            self.doc.add(items, "从代码添加")
        else:
            bare = re.match(r"\s*[mn]\s*[-+.0-9]", raw, re.I)
            if len(selected) == len(items) == 1 and self._format == "path" and bare:
                items = (
                    [replace(selected[0], path=items[0].path)]
                    if selected[0].fill
                    else [
                        replace(
                            items[0],
                            fill=selected[0].stroke,
                            opacity=selected[0].opacity,
                            group=selected[0].group,
                            name=selected[0].name,
                        )
                    ]
                )
            if len(selected) == len(items):
                changes = {
                    i: replace(item, group=old.group, name=old.name)
                    for i, item, old in zip(ids, items, selected)
                }
                self.doc.patch(changes, "应用 ASS 代码")
            else:
                self.doc.replace_ids(ids, items, "应用 ASS 代码")
        self.canvas.switch("select")
        self.refresh()
        self.toast.emit("已将代码应用到画布")
