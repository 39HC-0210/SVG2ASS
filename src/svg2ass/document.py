"""Transactional editor model. All persistent edits are atomic and undoable."""

from __future__ import annotations

from dataclasses import dataclass, replace
from time import monotonic

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .geometry import ODD, Matrix, P, Rect, Shape, contours, fresh, outline, simplify, union_rects
from .path_math import combine


@dataclass(frozen=True, slots=True, eq=False)
class Scene:
    width: int = 1280
    height: int = 720
    shapes: tuple[Shape, ...] = ()
    bitmap: QImage | None = None
    source: str = ""
    show_bitmap: bool = True
    reference_opacity: float = 0.55
    region: tuple[int, int, int, int] | None = None
    paper: str | None = "#ffffff"
    last_trace: str = ""

    def preview_paper(self, items):
        """Keep white outlines visible on a previously blank sheet."""
        if (
            not self.shapes
            and self.paper == "#ffffff"
            and items
            and all(s.stroke == "#ffffff" or s.fill in ("#ffffff", "#fefefe", "#fafafa") for s in items)
        ):
            return "#303944"
        return self.paper

    def artboard(self):
        return Rect(0, 0, self.width, self.height)


@dataclass(slots=True)
class Entry:
    before: Scene
    after: Scene
    old_selection: frozenset
    new_selection: frozenset
    label: str
    stamp: float
    key: str


class Document(QObject):
    changed = Signal(str)
    selectionChanged = Signal()
    historyChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene = Scene()
        self.saved = self.scene
        self.filepath = ""
        self.title = "未命名"
        self.selection = frozenset()
        self.undo_stack: list[Entry] = []
        self.redo_stack: list[Entry] = []

    @property
    def dirty(self):
        return self.scene is not self.saved

    @property
    def items(self):
        return self.scene.shapes

    @property
    def selected(self):
        return [self.items[i] for i in sorted(self.selection)]

    @property
    def editable(self):
        return [i for i in sorted(self.selection) if self.items[i].visible and not self.items[i].locked]

    def for_output(self, selected=True):
        items = self.selected if selected and self.selection else self.items
        return [s for s in items if s.visible and s.opacity > 0]

    def selection_bounds(self, extents=False):
        return union_rects(s.extents() if extents else s.bounds for s in self.selected)

    def reset(self, scene=None, filepath="", title="未命名", dirty=False):
        self.filepath = filepath
        self.title = title
        self.scene = scene or Scene()
        self.saved = None if dirty else self.scene
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.selection = frozenset()
        self._notify("打开")

    def mark_saved(self, path, title):
        self.saved = self.scene
        self.filepath = path
        self.title = title
        self.historyChanged.emit()

    def _notify(self, label):
        self.changed.emit(label)
        self.selectionChanged.emit()
        self.historyChanged.emit()

    def select(self, ids=()):
        new = frozenset(i for i in ids if 0 <= i < len(self.items))
        if new != self.selection:
            self.selection = new
            self.selectionChanged.emit()

    def select_all(self):
        self.select(i for i, s in enumerate(self.items) if s.visible and not s.locked)

    def select_color(self, color):
        self.select(
            i for i, s in enumerate(self.items) if s.visible and not s.locked and color in (s.fill, s.stroke)
        )

    def commit(self, new, label, selection=None, merge=""):
        if new is self.scene:
            return
        now = monotonic()
        selected = frozenset(
            i for i in (self.selection if selection is None else selection) if 0 <= i < len(new.shapes)
        )
        entry = Entry(self.scene, new, self.selection, selected, label, now, merge)
        if merge and self.undo_stack and not self.redo_stack and self.scene is not self.saved:
            prev = self.undo_stack[-1]
            if prev.key == merge and prev.new_selection == self.selection and now - prev.stamp < 0.6:
                entry.before = prev.before
                entry.old_selection = prev.old_selection
                self.undo_stack.pop()
        self.undo_stack.append(entry)
        if len(self.undo_stack) > 100:
            self.undo_stack.pop(0)
        # Keep at most 4 distinct reference bitmaps in the undo chain.
        images = set()
        for i in range(len(self.undo_stack) - 1, -1, -1):
            image = self.undo_stack[i].before.bitmap
            if image is not None:
                images.add(id(image))
            if len(images) > 4:
                del self.undo_stack[: i + 1]
                break
        self.redo_stack.clear()
        self.scene, self.selection = new, selected
        self._notify(label)

    def undo(self):
        if self.undo_stack:
            e = self.undo_stack.pop()
            self.redo_stack.append(e)
            self.scene, self.selection = e.before, e.old_selection
            self._notify("撤销" + e.label)

    def redo(self):
        if self.redo_stack:
            e = self.redo_stack.pop()
            self.undo_stack.append(e)
            self.scene, self.selection = e.after, e.new_selection
            self._notify("重做" + e.label)

    def update_scene(self, label, merge="", **values):
        if any(getattr(self.scene, k) != v for k, v in values.items()):
            self.commit(replace(self.scene, **values), label, merge=merge)

    def set_items(self, items, label, selection=None, merge="", **changes):
        self.commit(replace(self.scene, shapes=tuple(items), **changes), label, selection, merge)

    def add(self, items, label="添加路径"):
        if not items:
            return
        n = len(self.items)
        self.set_items(self.items + tuple(items), label, range(n, n + len(items)))

    def patch(self, changes, label="修改对象", merge=""):
        if not changes:
            return
        all_items = list(self.items)
        for i, obj in changes.items():
            all_items[i] = obj
        self.set_items(all_items, label, merge=merge)

    def modify(self, label, merge="", **kwargs):
        self.patch(
            {
                i: replace(self.items[i], **kwargs)
                for i in self.editable
                if any(getattr(self.items[i], k) != v for k, v in kwargs.items())
            },
            label,
            merge,
        )

    def expand_each(self, replacements, label):
        """Replace every affected object at its own z index, in one undo step."""
        art, ids = [], []
        for i, s in enumerate(self.items):
            if i in replacements and s.visible and not s.locked:
                layers = replacements[i]
                ids.extend(range(len(art), len(art) + len(layers)))
                art.extend(layers)
            else:
                art.append(s)
        self.set_items(art, label, ids)

    def reduce_in_place(self, ids, retained, objects):
        """Replace or drop each budgeted item in its old stacking position."""
        chosen = set(ids)
        changes = {ids[j]: item for j, item in zip(retained, objects)}
        if not changes or all(i in changes and changes[i] is self.items[i] for i in chosen):
            return False
        result, selected = [], []
        for i, old in enumerate(self.items):
            if i in chosen and i not in changes:
                continue
            if i in self.selection:
                selected.append(len(result))
            result.append(changes.get(i, old))
        self.set_items(result, "约束复杂度", selected)
        return True

    def replace_selection(self, replacements, label):
        self.replace_ids(self.editable, replacements, label)

    def replace_ids(self, ids, replacements, label):
        chosen = {
            i for i in ids if 0 <= i < len(self.items) and self.items[i].visible and not self.items[i].locked
        }
        if not chosen:
            if replacements and not self.selection:
                self.add(replacements, label)
            return
        items = []
        selected = []
        last = max(chosen)
        for i, s in enumerate(self.items):
            if i == last:
                selected = list(range(len(items), len(items) + len(replacements)))
                items.extend(replacements)
            if i not in chosen:
                items.append(s)
        self.set_items(items, label, selected)

    def delete(self):
        self.replace_selection([], "删除对象")

    def duplicate(self, delta=P(12, 12)):
        self.add(
            [replace(self.items[i].moved(delta), group="", before_solo=None) for i in self.editable], "复制对象"
        )

    def transform(self, m, label="变换", merge=""):
        if m.isIdentity():
            return
        self.patch({i: self.items[i].transform(m) for i in self.editable}, label, merge)

    def nudge(self, dx, dy):
        self.transform(Matrix.fromTranslate(dx, dy), "微移", "nudge")

    def align(self, mode):
        chosen = self.editable
        if not chosen:
            return
        target = union_rects(self.items[i].bounds for i in chosen) if len(chosen) > 1 else self.scene.artboard()
        result = {}
        for i in chosen:
            s = self.items[i]
            r = s.bounds
            delta = {
                "left": P(target.left() - r.left(), 0),
                "right": P(target.right() - r.right(), 0),
                "top": P(0, target.top() - r.top()),
                "bottom": P(0, target.bottom() - r.bottom()),
                "hcenter": P(target.center().x() - r.center().x(), 0),
                "vcenter": P(0, target.center().y() - r.center().y()),
            }[mode]
            result[i] = s.moved(delta)
        self.patch(result, "排列对齐")

    def move_layers(self, gap):
        """Insert selected layers at a boundary in the original back-to-front order."""
        chosen = self.editable
        n = len(self.items)
        if not chosen or not 0 <= gap <= n:
            return False
        moving = set(chosen)
        ids = [i for i in range(n) if i not in moving]
        at = gap - sum(i < gap for i in chosen)
        ids[at:at] = chosen
        if all(i == j for i, j in enumerate(ids)):
            return False
        self.set_items(
            [self.items[i] for i in ids],
            "拖动图层排序",
            [j for j, i in enumerate(ids) if i in self.selection],
        )
        return True

    def toggle_solo(self):
        """Remember only visibility overrides. Restoring never reverts geometry."""
        if any(s.before_solo is not None for s in self.items):
            changes = {
                i: replace(s, visible=s.visible if s.locked else s.before_solo, before_solo=None)
                for i, s in enumerate(self.items)
                if s.before_solo is not None
            }
            self.patch(changes, "恢复独显前的可见性")
        elif self.selection and any(not s.locked or s.visible for s in self.selected):
            self.patch(
                {
                    i: replace(s, visible=i in self.selection, before_solo=s.visible)
                    for i, s in enumerate(self.items)
                    if not s.locked and s.visible != (i in self.selection)
                },
                "独显",
            )

    def reorder(self, mode):
        ids = list(range(len(self.items)))
        chosen = set(self.editable)
        if not chosen:
            return
        if mode == "top":
            ids.sort(key=lambda i: i in chosen)
        elif mode == "bottom":
            ids.sort(key=lambda i: i not in chosen)
        elif mode == "up":
            for j in range(len(ids) - 2, -1, -1):
                if ids[j] in chosen and ids[j + 1] not in chosen:
                    ids[j], ids[j + 1] = ids[j + 1], ids[j]
        elif mode == "down":
            for j in range(1, len(ids)):
                if ids[j] in chosen and ids[j - 1] not in chosen:
                    ids[j], ids[j - 1] = ids[j - 1], ids[j]
        if ids != list(range(len(ids))):
            self.set_items(
                [self.items[i] for i in ids], "调整层级", [j for j, i in enumerate(ids) if i in self.selection]
            )

    def boolean(self, mode):
        chosen = self.editable
        if len(chosen) < 2:
            raise ValueError("请先选择至少两个未锁定的对象")
        src = [self.items[i] for i in chosen]
        base = src[0]
        if mode == "combine":
            path = fresh(ODD)
            for s in src:
                path.addPath(s.path)
            result = replace(base, path=path, name="复合路径", group="")
        else:
            if sum(s.path.elementCount() for s in src) > 65000 or len(src) > 800:
                raise ValueError("路径过于复杂，请分批进行布尔运算")
            path = base.painted()
            for other in src[1:]:
                b = other.painted()
                path = combine(path, b, mode)
            if path.isEmpty():
                raise ValueError("运算结果为空，已保留原对象")
            result = Shape(path, base.fill or base.stroke, opacity=base.opacity, name="布尔路径")
        self.replace_selection([result], "路径运算")

    def split_parts(self):
        out = []
        total = 0
        for i in self.editable:
            s = self.items[i]
            parts = contours(s.path)
            total += len(parts) - 1
            out.extend(replace(s, path=p.as_path()) for p in parts)
        if total:
            self.replace_selection(out, "拆分子路径")

    def expand_strokes(self):
        out = []
        changed = False
        for i in self.editable:
            s = self.items[i]
            if not s.stroke:
                out.append(s)
                continue
            changed = True
            fill = replace(s, stroke=None, outside=False)
            border = replace(
                s,
                fill=s.stroke,
                stroke=None,
                outside=False,
                path=outline(s.path, s.width * (2 if s.outside and s.fill else 1)),
                name="轮廓",
            )
            if s.fill:
                out.extend((border, fill) if s.outside else (fill, border))
            else:
                out.append(border)
        if changed:
            self.replace_selection(out, "描边转轮廓")

    def simplify(self, tolerance):
        changes = {}
        for i in self.editable:
            s = self.items[i]
            if s.path.elementCount() > 25000:
                raise ValueError("请先拆分特别复杂的路径")
            changes[i] = replace(s, path=simplify(s.path, tolerance))
        self.patch(changes, "简化路径")


def integrate_trace(scene, new, group, replace_previous, local=True):
    """Replace only previous, unlocked trace objects. Never erase manual layers.

    A regional update retains the previous group identity so later refinements
    remain composable. The returned indices refer only to the new patch.
    """
    previous = scene.last_trace if replace_previous else ""
    regional = bool(previous and scene.region and local)
    gid = previous if regional else group
    box = Rect(*scene.region) if regional else None
    cut = fresh()
    if regional:
        cut.addRect(box)
    base = []
    at = None
    for s in scene.shapes:
        if not previous or s.group != previous or s.locked:
            base.append(s)
            continue
        if regional and not box.intersects(s.extents()):
            base.append(s)
        elif regional and not box.contains(s.extents()):
            if not s.painted().intersects(box):
                base.append(s)
            else:
                # Keep cubic spans outside the patch directly editable.
                layers = [(s.path, s.fill)] if s.fill else []
                if s.stroke:
                    layers.insert(
                        0 if s.outside else len(layers),
                        (outline(s.path, s.width * (2 if s.outside and s.fill else 1)), s.stroke),
                    )
                for path, color in layers:
                    remain = combine(path, cut, "minus")
                    if not remain.isEmpty():
                        base.append(replace(s, path=remain, fill=color, stroke=None))
        at = len(base)
    if at is None:
        at = len(base)
    patch = []
    for s in new:
        if regional and not box.contains(s.extents()):
            # Do not let a smooth fit overshoot into neighbouring artwork.
            layers = [(s.path, s.fill)] if s.fill else []
            if s.stroke:
                layers.insert(
                    0 if s.outside else len(layers),
                    (outline(s.path, s.width * (2 if s.outside and s.fill else 1)), s.stroke),
                )
            for path, color in layers:
                clipped = combine(path, cut, "intersect")
                if not clipped.isEmpty():
                    patch.append(replace(s, path=clipped, fill=color, stroke=None))
        else:
            patch.append(s)
    if not patch:
        raise ValueError("框内没有可替换的矢量对象")
    patch = [replace(s, name=f"{s.name} {i + 1}", group=gid) for i, s in enumerate(patch)]
    merged = base[:at] + patch + base[at:]
    return merged, range(at, at + len(patch)), gid
