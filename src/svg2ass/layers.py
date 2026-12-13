"""Virtualized layer list. Only rows in the viewport are painted."""

from dataclasses import replace

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QInputDialog,
    QLineEdit,
    QListView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)

from .icons import ACCENT, MUTED, icon, pix
from .storage import draw_shapes
from .widgets import btn, frame, label, row, tool, vbox


class LayerModel(QAbstractListModel):
    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.rows = []
        self.query = ""
        self.refresh()

    def refresh(self):
        self.beginResetModel()
        q = self.query.casefold()
        self.rows = [
            i
            for i in reversed(range(len(self.doc.items)))
            if not q
            or q in self.doc.items[i].name.casefold()
            or q in (self.doc.items[i].fill or "").casefold()
            or q in (self.doc.items[i].stroke or "").casefold()
        ]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        i = self.rows[index.row()]
        if i >= len(self.doc.items):
            return None
        obj = self.doc.items[i]
        if role == Qt.ItemDataRole.DisplayRole:
            return obj.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return (
                f"{obj.name}\n{(obj.fill or obj.stroke or '').upper()}    "
                f"{obj.bounds.width():.1f} × {obj.bounds.height():.1f} px\n"
                "双击重命名，Shift 连选，Ctrl 多选\n"
                + ("清空搜索后可拖动调整层级" if self.query else "拖动调整层级，Esc 取消拖动")
            )
        return i if role == Qt.ItemDataRole.UserRole else None


class LayerDelegate(QStyledItemDelegate):
    def __init__(self, doc, parent):
        super().__init__(parent)
        self.doc = doc
        self.images = {
            k: pix(k, 16, MUTED if k in ("eye", "hidden", "unlock") else ACCENT)
            for k in ("lock", "unlock", "eye", "hidden")
        }

    def sizeHint(self, opt, index):
        return QSize(150, 40)

    def paint(self, q, opt, index):
        i = index.data(Qt.ItemDataRole.UserRole)
        if i is None or i >= len(self.doc.items):
            return
        item = self.doc.items[i]
        r = opt.rect
        q.save()
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        hot = opt.state & QStyle.StateFlag.State_MouseOver
        sel = i in self.doc.selection
        if sel or hot:
            q.fillRect(r, QColor("#49362e" if sel else "#313131"))
        if sel:
            q.fillRect(r.left(), r.top(), 3, r.height(), QColor(ACCENT))
        cy = r.center().y()
        q.drawPixmap(11, cy - 8, self.images["eye" if item.visible else "hidden"])
        if not item.visible:
            q.setOpacity(0.48)
        tile = QRectF(36, cy - 13, 28, 26)
        q.setBrush(QColor("#dedfe1"))
        q.setPen(Qt.PenStyle.NoPen)
        q.drawRoundedRect(tile, 4, 4)
        box = item.extents()
        factor = min(22 / max(0.01, box.width()), 20 / max(0.01, box.height()))
        q.save()
        q.translate(tile.center())
        q.scale(factor, factor)
        q.translate(-box.center())
        draw_shapes(q, [replace(item, visible=True)])
        q.restore()
        q.setPen(QColor("#fff0e4" if sel else "#dddddd"))
        text = q.fontMetrics().elidedText(item.name, Qt.TextElideMode.ElideRight, r.width() - 147)
        q.drawText(
            QRect(75, r.y(), max(0, r.width() - 147), r.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )
        q.setPen(QPen(QColor("#848484"), 0.85))
        q.setBrush(QColor(item.fill or item.stroke or "#939393"))
        q.drawRoundedRect(QRectF(r.right() - 58, cy - 6, 12, 12), 3, 3)
        q.setOpacity(1.0 if item.locked or hot else 0.47)
        q.drawPixmap(r.right() - 28, cy - 8, self.images["lock" if item.locked else "unlock"])
        q.restore()


class LayerView(QListView):
    clickedIcon = Signal(int, str)

    def __init__(self, doc):
        super().__init__()
        self.doc = doc
        self.anchor_id = None
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setAccessibleName("矢量对象图层")

        self.press = None
        self.deferred = None
        self.slot = None
        self.last_pos = QPoint()
        self.timer = QTimer(self, interval=35)
        self.timer.timeout.connect(self._auto_scroll)
        self.doc.changed.connect(self.cancel_drag)

    def cancel_drag(self, *_):
        self.press = self.deferred = self.slot = None
        self.timer.stop()
        self.viewport().unsetCursor()
        self.viewport().update()

    def _auto_scroll(self):
        if self.slot is None:
            self.timer.stop()
            return
        height = self.viewport().height()
        y = self.last_pos.y()
        speed = min(0, y - 28) + max(0, y - height + 28)
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + max(-48, min(48, speed)))
        self._target()

    def _target(self):
        point = self.last_pos
        y = min(max(0, point.y()), self.viewport().height() - 1)
        index = self.indexAt(QPoint(12, y))
        if not index.isValid():
            self.slot = len(self.doc.items)
        else:
            self.slot = index.row() + int(point.y() > self.visualRect(index).center().y())
        if point.y() < 28 or point.y() > self.viewport().height() - 28:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        inside = self.viewport().rect().contains(point)
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor if inside else Qt.CursorShape.ForbiddenCursor)
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if (
            self.slot is None
            or not self.viewport().rect().contains(self.last_pos)
            or not self.model().rowCount()
        ):
            return
        if self.slot < self.model().rowCount():
            y = self.visualRect(self.model().index(self.slot, 0)).top()
        else:
            y = self.visualRect(self.model().index(self.slot - 1, 0)).bottom() + 1
        y = max(2, min(y, self.viewport().height() - 3))
        q = QPainter(self.viewport())
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.setPen(QPen(QColor(ACCENT), 2))
        q.drawLine(6, y, self.viewport().width() - 6, y)
        q.setBrush(QColor(ACCENT))
        q.drawEllipse(QPoint(6, y), 2, 2)
        q.end()

    def mousePressEvent(self, e):
        self.cancel_drag()
        p = e.position().toPoint()
        idx = self.indexAt(p)
        if not idx.isValid():
            self.doc.select()
            return
        i = idx.data(Qt.ItemDataRole.UserRole)
        left = e.button() == Qt.MouseButton.LeftButton
        if left and (p.x() < 31 or p.x() > self.viewport().width() - 37):
            self.clickedIcon.emit(i, "visible" if p.x() < 31 else "locked")
            return
        if e.button() == Qt.MouseButton.RightButton and i in self.doc.selection:
            return
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier and self.anchor_id in self.model().rows:
            a, b = sorted((self.model().rows.index(self.anchor_id), idx.row()))
            self.doc.select(self.model().rows[a : b + 1])
        elif e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.doc.select(self.doc.selection ^ {i})
            self.anchor_id = i
        else:
            # A click collapses the selection on release. Dragging any selected
            # row moves the full editable selection as a stable block.
            if left and i in self.doc.selection and len(self.doc.selection) > 1:
                self.deferred = i
            else:
                self.doc.select([i])
            self.anchor_id = i
            if left and not self.model().query and i in self.doc.editable:
                self.press = p
        self.setCurrentIndex(idx)
        self.setFocus()

    def mouseMoveEvent(self, e):
        if self.press is None:
            super().mouseMoveEvent(e)
            return
        if not e.buttons() & Qt.MouseButton.LeftButton:
            self.cancel_drag()
            return
        self.last_pos = e.position().toPoint()
        if (
            self.slot is not None
            or (self.last_pos - self.press).manhattanLength() >= QApplication.startDragDistance()
        ):
            self.deferred = None
            self._target()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        drop = None
        if self.slot is not None and not self.model().query:
            self.last_pos = e.position().toPoint()
            if self.viewport().rect().contains(self.last_pos):
                self._target()
                # Layer list is front-to-back, unlike the painting order.
                drop = len(self.doc.items) - self.slot
        select = self.deferred
        self.cancel_drag()
        if drop is not None and self.doc.move_layers(drop):
            self.anchor_id = max(self.doc.editable, default=None)
            if self.anchor_id is not None:
                self.setCurrentIndex(self.model().index(len(self.doc.items) - 1 - self.anchor_id, 0))
        elif select is not None:
            self.doc.select([select])

    def focusOutEvent(self, event):
        self.cancel_drag()
        super().focusOutEvent(event)

    def mouseDoubleClickEvent(self, e):
        self.cancel_drag()
        p = e.position().toPoint()
        idx = self.indexAt(p)
        if idx.isValid() and 31 <= p.x() < self.viewport().width() - 37:
            self.clickedIcon.emit(idx.data(Qt.ItemDataRole.UserRole), "rename")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and (self.press is not None or self.deferred is not None):
            self.cancel_drag()
            e.accept()
            return
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.doc.delete()
        elif e.key() == Qt.Key.Key_F2 and len(self.doc.selection) == 1:
            self.clickedIcon.emit(next(iter(self.doc.selection)), "rename")
        elif e.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.model().rows:
            idx = self.currentIndex().row()
            at = min(max(idx + (1 if e.key() == Qt.Key.Key_Down else -1), 0), self.model().rowCount() - 1)
            self.setCurrentIndex(self.model().index(at, 0))
            self.doc.select([self.model().rows[at]])
        else:
            super().keyPressEvent(e)


class Layers(QWidget):
    edit = Signal()

    def __init__(self, doc, canvas):
        super().__init__()
        self.doc = doc
        self.canvas = canvas
        lay = vbox(self, 0)
        head = QWidget()
        top = vbox(head, 9, (14, 14, 14, 10))
        self.search = QLineEdit()
        self.search.setFixedHeight(32)
        self.search.setPlaceholderText("搜索名称或色值")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search", MUTED), QLineEdit.ActionPosition.LeadingPosition)
        top.addWidget(self.search)
        self.title = label("", "tiny")
        self.solo = btn("独显", self._solo, role="flat", h=26)
        self.solo.setToolTip("暂时只显示选中的可编辑对象，保留锁定图层。再次点击恢复之前的显示状态。")
        top.addWidget(
            row(
                self.title,
                None,
                btn("同色", self._same, role="flat", h=26),
                self.solo,
                gap=4,
            )
        )
        lay.addWidget(head)
        self.view = LayerView(doc)
        self.model = LayerModel(doc, self.view)
        self.view.setModel(self.model)
        self.view.setItemDelegate(LayerDelegate(doc, self.view))
        self.view.clickedIcon.connect(self._icon)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.view, 1)
        self.blank = label("还没有矢量对象", "tiny")
        self.blank.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.blank.setFixedHeight(42)
        lay.addWidget(self.blank)
        self.footer = frame("foot")
        foot = vbox(self.footer, 8, (13, 9, 13, 14))
        self.reference = btn("参考位图", self.toggle_base, "image", "flat", 30)
        self.reference.setCheckable(True)
        foot.addWidget(self.reference)
        foot.addWidget(
            row(
                *[
                    tool(i, t, lambda k=i: self.doc.reorder(k), 30)
                    for i, t in (("top", "置顶"), ("up", "上移一层"), ("down", "下移一层"), ("bottom", "置底"))
                ],
                None,
                tool("duplicate", "创建副本", self.doc.duplicate, 30),
                tool("clear", "删除未锁定的所选对象", self.doc.delete, 30),
                gap=4,
            )
        )
        foot.addWidget(btn("编辑选中对象", self._edit, "node", h=32))
        lay.addWidget(self.footer)
        doc.changed.connect(self._change)
        doc.selectionChanged.connect(self._selection)
        self.search.textChanged.connect(self._search)
        self._change("")

    def _search(self, text):
        self.view.cancel_drag()
        self.model.query = text.strip()
        self.model.refresh()
        self._selection()

    def _change(self, label):
        self.view.anchor_id = None
        self._isolated = any(s.before_solo is not None for s in self.doc.items)
        self.solo.setText("恢复" if self._isolated else "独显")
        value = self.view.verticalScrollBar().value()
        if label == "打开":
            self.search.clear()
            value = 0
        self.model.refresh()
        self.view.verticalScrollBar().setValue(value)
        self.reference.setVisible(self.doc.scene.bitmap is not None)
        self.reference.setChecked(self.doc.scene.show_bitmap)
        self._selection()

    def _selection(self):
        self.solo.setEnabled(self._isolated or bool(self.doc.selection))
        self.title.setText(f"{len(self.doc.selection):,} 已选  /  {len(self.model.rows):,} 个对象")
        self.blank.setVisible(not self.model.rows)
        self.blank.setText("没有匹配的对象" if self.model.query else "还没有矢量对象")
        self.view.viewport().update()

    def reveal(self):
        if self.doc.selection:
            idx = max(self.doc.selection)
            if idx in self.model.rows:
                self.view.scrollTo(self.model.index(self.model.rows.index(idx), 0))

    def _icon(self, i, field):
        obj = self.doc.items[i]
        if field == "rename":
            text, ok = QInputDialog.getText(self, "重命名", "对象名称", text=obj.name)
            if ok and text.strip():
                self.doc.patch({i: replace(obj, name=text.strip()[:120])}, "重命名")
        else:
            change = not getattr(obj, field)
            ids = self.doc.selection if i in self.doc.selection else [i]
            self.doc.patch(
                {
                    j: replace(
                        self.doc.items[j],
                        **{field: change},
                        **({"before_solo": None} if field == "visible" else {}),
                    )
                    for j in ids
                },
                "切换可见性" if field == "visible" else "锁定图层",
            )

    def _edit(self):
        self.edit.emit()
        self.canvas.switch("node" if len(self.doc.editable) == 1 else "select")

    def _same(self):
        if self.doc.selected:
            first = self.doc.selected[0]
            self.doc.select_color(first.fill or first.stroke)

    def _solo(self):
        self.doc.toggle_solo()

    def toggle_base(self):
        self.doc.update_scene("切换参考图", show_bitmap=not self.doc.scene.show_bitmap)

    def _menu(self, pos):
        menu = QMenu(self)
        if len(self.doc.selection) == 1:
            i = next(iter(self.doc.selection))
            menu.addAction("重命名", lambda: self._icon(i, "rename"))
            menu.addAction("锁定 / 解锁", lambda: self._icon(i, "locked"))
        menu.addAction("选中同色对象", self._same)
        menu.addAction("独显 / 恢复显示", self._solo)
        menu.addSeparator()
        menu.addAction(
            "全部解锁",
            lambda: self.doc.patch(
                {i: replace(s, locked=False) for i, s in enumerate(self.doc.items) if s.locked}, "全部解锁"
            ),
        )
        menu.addAction(
            "显示全部",
            lambda: self.doc.patch(
                {
                    i: replace(s, visible=True, before_solo=None)
                    for i, s in enumerate(self.doc.items)
                    if not s.visible or s.before_solo is not None
                },
                "显示全部",
            ),
        )
        menu.exec(self.view.viewport().mapToGlobal(pos))
        menu.deleteLater()
