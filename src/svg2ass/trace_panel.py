"""Bitmap trace workspace, reactive parameter editing and preview lifecycle."""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from .document import integrate_trace
from .icons import ACCENT, icon, pix
from .profiles import Library, load_profile, portable, save_profile
from .trace_options import PRESETS, SINGLE, SPOT, preset
from .widgets import (
    Combo,
    Range,
    Swatch,
    btn,
    check,
    frame,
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
from .worker import TraceProcess


class TracePanel(QWidget):
    browse = Signal()
    paste = Signal()
    committed = Signal()
    stateChanged = Signal()
    settingsChanged = Signal()
    toast = Signal(str)

    def __init__(self, doc, canvas, profile_path=None):
        super().__init__()
        self.library = Library(profile_path)
        self.doc = doc
        self.canvas = canvas
        self.opts = preset("spot")
        self.image_id = None
        self.palette = []
        self.preview = None
        self.stats = None
        self.proof = None
        self.next_source = None
        self.requested = None
        self.enabled = False
        self.loading = False
        self._last_rect = None
        self.worker = TraceProcess(self)
        self.worker.success.connect(self._done)
        self.worker.progress.connect(self._progress)
        self.worker.failure.connect(self._error)
        self._cache = OrderedDict()
        self._queued = False
        self._status_error = None
        self._busy_delay = QTimer(self, interval=130, singleShot=True)
        self._busy_delay.timeout.connect(self._busy_controls)
        self._supersede = QTimer(self, interval=280, singleShot=True)
        self._supersede.timeout.connect(self._replace_slow)
        self.debounce = QTimer(self, singleShot=True)
        self.debounce.timeout.connect(self.run)
        lay = vbox(self, 0)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self.stack.addWidget(self._empty())
        self.stack.addWidget(self._body())
        for setting in (*self.fields.values(), self.alpha):
            setting.slider.sliderReleased.connect(self._release)
        self._set_opts(self.opts)
        self.refresh_source()
        doc.changed.connect(self._on_change)
        self.canvas.regionSet.connect(self.set_region)
        self.canvas.modeChanged.connect(self.view.choose)
        self.canvas.toolChanged.connect(self._tool_status)

    def _empty(self):
        w = QWidget()
        lay = vbox(w, 13, (19, 28, 19, 24))
        ic = label("")
        ic.setPixmap(pix("trace", 38, ACCENT))
        lay.addWidget(ic)
        lay.addWidget(label("位图转路径", "title"))
        lay.addWidget(label("导入截图或插画，先预览，再把结果转成可编辑的矢量对象。", "muted", True))
        lay.addWidget(btn("导入位图", self.browse.emit, "image", "primary", 37))
        lay.addWidget(btn("粘贴剪贴板图片", self.paste.emit, "duplicate", "", 36))
        lay.addSpacing(12)
        lay.addWidget(separator())
        lay.addWidget(label("支持的图像", "strong"))
        lay.addWidget(label("PNG、JPG、WebP、BMP、TIFF 等。动图只读取首帧。", "tiny", True))
        lay.addStretch()
        return w

    def _body(self):
        root = QWidget()
        outer = vbox(root, 0)
        w = QWidget()
        self.controls = lay = vbox(w, 14, (18, 16, 18, 16))
        self.scroller = scroll(w)
        outer.addWidget(self.scroller, 1)
        self.thumb = label("")
        self.thumb.setFixedSize(43, 43)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.file = label("", "strong")
        self.dims = label("", "tiny")
        block = QWidget()
        info = vbox(block, 2)
        info.addWidget(self.file)
        info.addWidget(self.dims)
        self.file.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.dims.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        browse = tool("folder", "更换底图", self.browse.emit)
        self.crop = tool("region", "框选描摹区域  C", self._crop, check=True)
        lay.addWidget(row(self.thumb, (block, 1), self.crop, browse, gap=6))
        self.region_text = label("", "count")
        self.region_row = row(
            self.region_text, None, btn("清除选区", lambda: self.set_region(None), role="flat", h=26)
        )
        lay.addWidget(self.region_row)
        lay.addWidget(separator())
        self.combo = Combo([(v[0], k) for k, v in PRESETS.items()], 35)
        self.combo.setAccessibleName("描摹预设")
        self.combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo.currentIndexChanged.connect(self._preset)
        self.favorites = tool("more", "预设对比、收藏和重置", self.profiles, 29, px=20)
        lay.addWidget(row(label("描摹方式", "section"), None, self.favorites))
        lay.addWidget(self.combo)
        self.target = Swatch("#ffffff", 31)
        self.target.clicked.connect(self._pick_target)
        self.hex = QLineEdit()
        self.hex.setFixedHeight(31)
        self.hex.setMaxLength(7)
        self.hex.setAccessibleName("目标颜色")
        self.hex.editingFinished.connect(self._hex)
        self.eyedropper = tool("pick", "从原图吸取颜色  I", self._pick, 31, role="", check=True)
        self.color_label = label("目标色", "muted")
        self.color_label.setFixedWidth(52)
        self.color_line = row(self.color_label, self.target, (self.hex, 1), self.eyedropper)
        lay.addWidget(self.color_line)
        self.chips = QWidget()
        self.chiplay = hbox(self.chips, 6)
        lay.addWidget(self.chips)
        self.extra = QWidget()
        adv = vbox(self.extra, 12)
        self.fields = {}

        def field(key, text, lo, hi, tip, suffix=""):
            bar = Range(text, lo, hi, getattr(self.opts, key), suffix, tip)
            bar.change.connect(lambda v, k=key: self._set(k, v))
            self.fields[key] = bar
            (adv if key in ("corners", "noise") else lay).addWidget(bar)

        field("colors", "颜色数", 2, 128, "输出调色板的颜色上限，实际数量取决于原图")
        field("tolerance", "容差", 1, 100, "数值越大，越多相近的像素被选入或去除", "%")
        field("threshold", "阈值", 1, 254, "增大数值可纳入更多浅色像素")
        field("detail", "精细度", 1, 100, "越高越贴合原图，也会生成更多锚点")
        field(
            "smoothness",
            "平滑度",
            0,
            100,
            "减少低分辨率轮廓的锯齿和波动。0 关闭额外平滑，调高后细小转折会变圆。",
        )
        field(
            "deburr",
            "去毛边",
            0,
            100,
            "沿轮廓消除局部台阶。插画可从 65 开始。其他彩色预设调高后也会启用共边分色，设为 0 恢复原算法。",
        )
        field("corners", "保留拐角", 0, 100, "增大数值保留更多尖角，减小则趋于圆滑")
        field("noise", "忽略面积", 0, 200, "忽略小色块的近似面积，单位为处理图的像素平方")
        self.face_cap = spin(0, 30000, 0, width=92, h=29)
        self.node_cap = spin(0, 1500000, 0, width=92, h=29)
        for widget, name, tip in (
            (self.face_cap, "面数上限", "按可独立编辑的色块计面，孔洞不另算。0 表示不限。"),
            (self.node_cap, "锚点上限", "限制所有锚点之和，不含控制柄。0 表示不限。"),
        ):
            widget.setSpecialValueText("不限")
            widget.setAccessibleName(name)
            widget.setToolTip(tip)
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.face_cap.valueChanged.connect(lambda v: self._set("face_limit", v))
        self.node_cap.valueChanged.connect(lambda v: self._set("node_limit", v))
        lay.addWidget(row(label("面数上限", "muted"), None, self.face_cap))
        adv.addWidget(row(label("锚点上限", "muted"), None, self.node_cap))
        self.thickness = spin(0, 200, 0, 1, suffix=" px", width=96)
        self.thickness.setSpecialValueText("自动")
        self.thickness.valueChanged.connect(lambda v: self._set("thickness", v))
        self.thickness_row = row(label("笔画宽度", "muted"), None, self.thickness)
        lay.addWidget(self.thickness_row)
        self.ignore = Combo(
            [("保留背景", "none"), ("去白底", "white"), ("去边缘底色", "edge"), ("去指定颜色", "key")]
        )
        self.ignore.currentIndexChanged.connect(self._ignore)
        self.bg_row = row(label("背景", "muted"), None, self.ignore)
        lay.addWidget(self.bg_row)
        self.checks = {}

        def flag(name, title, tip, layout=adv):
            obj = check(title, lambda v, k=name: self._set(k, v))
            obj.setToolTip(tip)
            self.checks[name] = obj
            layout.addWidget(obj)

        flag("connected", "仅吸管所在的色块", "需用吸管点击要保留的连通区域")
        flag("restore", "还原圆角底板", "尝试填平矩形标签内部文字造成的孔洞")
        flag("detect_outline", "识别黑白外描边", "从色块相邻的像素估计边框颜色与宽度。转为对象后可手动调整。")
        lay.addWidget(separator())
        self.more = btn("高级设置", self._toggle, "right", "flat", 27)
        self.more.setStyleSheet("text-align:left;padding-left:0;")
        lay.addWidget(self.more)
        self.mode = Combo([("平滑曲线", "spline"), ("折线", "polygon"), ("像素边界", "pixel")])
        self.mode.currentIndexChanged.connect(lambda: self._set("mode", self.mode.currentData()))
        adv.addWidget(row(label("拟合方式", "muted"), None, self.mode))
        self.res = Combo(
            [(str(v) + " px", v) for v in (512, 768, 1024, 1536, 1600, 2048, 2400, 2560, 3200, 4096, 6000)]
        )
        self.res.currentIndexChanged.connect(lambda: self._set("resolution", self.res.currentData()))
        self.res.setToolTip("限制处理图最长边，结果自动映射回原始尺寸")
        adv.addWidget(row(label("处理长边", "muted"), None, self.res))
        self.alpha = Range("透明阈值", 1, 255, 100, tip="彩色模式忽略更透明的像素，剪影模式以此为边界")
        self.alpha.change.connect(lambda v: self._set("alpha", v))
        adv.addWidget(self.alpha)
        flag(
            "protect_corners",
            "保护尖角",
            "去毛边时保留两侧走向稳定的尖端和交点。识别灵敏度由保留拐角控制。",
            adv,
        )
        flag("stack", "色块叠放", "取消勾选后，色块相互拼接，不保留重叠底层", adv)
        flag("invert", "反相", "交换明暗或互换选择范围", adv)
        flag("straighten", "校正直边与几何图形", "识别长水平线、垂直线、矩形及椭圆", adv)
        flag("isolate", "排除背景杂色", "仅保留目标实色附近的相近色。渐变或半透明前景可关闭此项。", adv)
        flag(
            "variable_outline",
            "按对象估计描边宽度",
            "适合大边框和小图标的描边粗细不同的情况。可能输出多行 ASS 事件。",
            adv,
        )
        flag("holes", "保留内部孔洞", "取消后所有内环均填实", adv)
        self.extra.hide()
        lay.addWidget(self.extra)
        lay.addStretch(1)
        footer = frame("foot")
        bot = vbox(footer, 9, (14, 11, 14, 14))
        self.view = Combo(
            [
                ("分屏对比", "compare"),
                ("原图", "source"),
                ("矢量图", "preview"),
                ("叠加", "overlay"),
                ("线框", "wire"),
            ],
            30,
        )
        self.view.setFixedWidth(108)
        self.view.setAccessibleName("预览方式")
        self.view.setToolTip("F6 切换分屏对比，按住 Q 暂看原图")
        self.view.currentIndexChanged.connect(lambda: self.canvas.set_mode(self.view.currentData()))
        self.auto = check("自动预览", self._auto, True)
        adv.addWidget(self.auto)
        self.refresh = btn("重新描摹", self._manual, "reload", "flat", 28)
        self.refresh.hide()
        self.replace_trace = check("替换上次描摹的对象", self._replace_status, value=True)
        self.replace_trace.setToolTip("替换上次描摹创建的对象，其他对象不变。可撤销。")
        bot.addWidget(self.replace_trace)
        self.only_inside = check("仅替换框内，保留框外细节", value=True)
        self.only_inside.setToolTip("只切除上次描摹与选区相交的部分。手绘和锁定的对象不会被更改。")
        bot.addWidget(self.only_inside)
        self.status = label("", "tiny", True)
        bot.addWidget(row((self.status, 1), self.refresh, gap=5))
        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.hide()
        bot.addWidget(self.progress)
        self.apply = btn(
            "编辑路径",
            self.commit,
            "node",
            "primary",
            38,
            "将预览转成对象，双击轮廓微调节点。只要代码时可直接在下方复制。",
        )
        self.apply.setEnabled(False)
        bot.addWidget(self.apply)
        outer.addWidget(footer)
        return root

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "controls"):
            height = event.size().height()
            self.controls.setSpacing(6 if height < 535 else 10 if height < 635 else 14)

    def _toggle(self):
        was = not self.extra.isHidden()
        self.extra.setVisible(not was)
        self.more.setIcon(icon("right" if was else "collapse"))
        if not was:
            QTimer.singleShot(
                0,
                lambda: self.scroller.ensureVisible(0, self.more.y(), 0, min(140, self.scroller.height() // 3)),
            )

    def _tool_status(self, which):
        self.crop.setChecked(which == "region")
        self.eyedropper.setChecked(which == "pick")

    def _crop(self):
        self.canvas.switch("select" if self.canvas.tool == "region" else "region")

    def _pick(self):
        self.canvas.switch("select" if self.canvas.tool == "pick" else "pick")

    def _pick_target(self):
        ink = self.opts.preset not in SPOT and self.opts.preset in SINGLE
        color = get_color(self, self.opts.ink if ink else self.opts.target, "描摹颜色")
        if color:
            self.set_target(color)

    def _hex(self):
        color = "#" + self.hex.text().strip().lstrip("#")
        if re.fullmatch("#[a-fA-F0-9]{6}", color):
            if color.lower() != self.target.value:
                self.set_target(color.lower())
            else:
                self.hex.setText(color.upper())
        else:
            self.hex.setText(self.target.value.upper())

    def set_target(self, color, point=None):
        opt = self.opts
        if opt.preset not in SINGLE and opt.ignore != "key":
            opt = preset("spot", opt)
        if opt.preset in SINGLE and opt.preset not in SPOT:
            opt = replace(opt, ink=color)
        else:
            opt = replace(
                opt,
                target=color,
                seed_x=point.x() if point is not None else -1.0,
                seed_y=point.y() if point is not None else -1.0,
            )
        self._set_opts(opt)
        self.schedule()

    def profiles(self):
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction("比较预设…", self.open_gallery)
        menu.addAction("重置当前预设", self.reset_options)
        menu.addSeparator()
        menu.addAction("收藏当前参数…", self.save_favorite)
        entries = self.library.entries
        if entries:
            menu.addSeparator()
            remove = QMenu("移除收藏", menu)
            for key, cfg in entries.items():
                name = key.replace("&", "&&")
                action = menu.addAction(name, lambda checked=False, c=cfg: self.apply_profile(c))
                action.setCheckable(True)
                action.setChecked(cfg == portable(self.opts))
                title = PRESETS[cfg.preset][0]
                action.setToolTip(
                    f"{title}   精度 {cfg.detail}   面数 {cfg.face_limit or '不限'}   锚点 {cfg.node_limit or '不限'}"
                )
                remove.addAction(name, lambda checked=False, k=key: self.remove_favorite(k))
            menu.addSeparator()
            menu.addMenu(remove)
        menu.addSeparator()
        menu.addAction("导入方案文件…", self.import_profile)
        menu.addAction("导出当前方案…", self.export_profile)
        button = self.favorites
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def save_favorite(self):
        default = PRESETS[self.opts.preset][0]
        if self.opts.face_limit:
            default += f" · {self.opts.face_limit} 面"
        name, ok = QInputDialog.getText(self, "收藏描摹方案", "名称（不含框选范围和吸管位置）", text=default)
        if not ok:
            return
        try:
            name = self.library.name(name)
            if (
                name in self.library.entries
                and QMessageBox.question(self, "同名方案", "要替换已有方案吗？")
                != QMessageBox.StandardButton.Yes
            ):
                return
            self.library.edit(name, self.opts)
            self.toast.emit("已收藏方案「" + name + "」")
        except (ValueError, OSError) as e:
            self.toast.emit(str(e))

    def remove_favorite(self, name):
        if QMessageBox.question(self, "移除收藏", "确定移除这个描摹方案吗？") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.library.edit(name, None)
        except (ValueError, OSError) as e:
            self.toast.emit(str(e))

    def apply_profile(self, cfg):
        self._set_opts(portable(cfg))
        self.schedule(instant=True)
        self.toast.emit("已载入描摹方案，可继续调整参数")

    def import_profile(self):
        file, _ = QFileDialog.getOpenFileName(self, "导入描摹方案", "", "SVG2ASS 描摹方案 (*.json)")
        if file:
            try:
                self.apply_profile(load_profile(file))
            except (OSError, ValueError) as e:
                self.toast.emit(str(e))

    def export_profile(self):
        file, _ = QFileDialog.getSaveFileName(
            self, "导出当前方案", PRESETS[self.opts.preset][0] + ".json", "SVG2ASS 描摹方案 (*.json)"
        )
        if file:
            try:
                save_profile(file, self.opts)
                self.toast.emit("已导出方案，可用命令行 --config 复用")
            except (ValueError, OSError) as e:
                self.toast.emit(str(e))

    def open_gallery(self):
        if self.doc.scene.bitmap is None:
            return
        from .gallery import PresetGallery

        dialog = PresetGallery(self)
        if dialog.exec() and dialog.choice in PRESETS:
            self._set_opts(preset(dialog.choice, self.opts))
            self.schedule(instant=True)
            if not self.auto.isChecked():
                self.run()
        dialog.deleteLater()

    def _preset(self):
        if self.loading or self.combo.currentIndex() < 0:
            return
        self._set_opts(preset(self.combo.currentData(), self.opts))
        self.schedule()

    def reset_options(self):
        self._set_opts(preset(self.opts.preset, self.opts))
        self.schedule()

    def _ignore(self):
        if self.loading:
            return
        what = self.ignore.currentData()
        tolerance = 10 if what == "white" else 16 if what == "edge" else 20
        if self.opts.preset == "anime" and what != "key":
            tolerance = preset("anime").tolerance
        self._set_opts(replace(self.opts, ignore=what, tolerance=tolerance))
        self.schedule()

    def _set(self, key, value):
        if self.loading:
            return
        if getattr(self.opts, key) != value:
            self.opts = replace(self.opts, **{key: value})
            if key in ("mode", "detect_outline", "invert", "deburr"):
                self._visible()
            if key == "connected" and value and self.opts.seed_x < 0:
                self.canvas.switch("pick")
            self.schedule()

    def _set_opts(self, opts):
        self.loading = True
        try:
            self.opts = opts
            self.combo.choose(opts.preset)
            self.combo.setToolTip(PRESETS[opts.preset][1])
            defaults = preset(opts.preset)
            self.alpha.set_default(defaults.alpha)
            for k, w in self.fields.items():
                w.set_default(getattr(defaults, k))
                w.set(getattr(opts, k))
            for k, w in self.checks.items():
                w.setChecked(getattr(opts, k))
            self.mode.choose(opts.mode)
            self.ignore.choose(opts.ignore)
            if self.res.findData(opts.resolution) < 0:
                self.res.addItem(str(opts.resolution) + " px", opts.resolution)
            self.res.choose(opts.resolution)
            self.alpha.set(opts.alpha)
            self.thickness.setValue(opts.thickness)
            self.face_cap.setValue(opts.face_limit)
            self.node_cap.setValue(opts.node_limit)
            use_ink = opts.preset in SINGLE and opts.preset not in SPOT
            color = opts.ink if use_ink else opts.target
            self.target.set_color(color)
            self.color_label.setText("输出色" if use_ink else "目标色" if opts.preset in SPOT else "去除色")
            self.hex.setText(color.upper())
            self._visible()
            for i in range(self.chiplay.count()):
                chip = self.chiplay.itemAt(i).widget()
                if isinstance(chip, Swatch):
                    chip.marked = chip.value == color
                    chip.update()
        finally:
            self.loading = False

    def _visible(self):
        key = self.opts.preset
        spot = key in SPOT
        color = key not in SINGLE
        pixels = self.opts.mode == "pixel"
        self.color_line.setVisible(not color or self.opts.ignore == "key")
        self.chips.setVisible(spot or (color and self.opts.ignore == "key"))
        self.bg_row.setVisible(color)
        self.thickness_row.setVisible(key == "center")
        self.fields["colors"].setVisible(color)
        self.fields["tolerance"].setVisible(
            spot or key == "silhouette" or (color and self.opts.ignore != "none")
        )
        self.fields["threshold"].setVisible(key in ("mono", "ink", "center"))
        self.fields["detail"].setVisible(not pixels or key == "center")
        self.fields["smoothness"].setVisible(self.opts.mode == "spline")
        self.fields["deburr"].setVisible(self.opts.mode == "spline")
        self.checks["protect_corners"].setVisible(self.opts.mode == "spline" and self.opts.deburr > 0)
        self.fields["corners"].setVisible(not pixels)
        self.checks["connected"].setVisible(spot)
        self.checks["isolate"].setVisible(spot)
        self.checks["restore"].setVisible(spot and not pixels)
        self.checks["detect_outline"].setVisible(spot and not self.opts.invert)
        self.checks["variable_outline"].setVisible(spot and self.opts.detect_outline and not self.opts.invert)
        self.checks["stack"].setVisible(color)
        self.checks["holes"].setVisible(not color and key != "center" and not pixels)
        self.checks["straighten"].setVisible(
            (not color or (key == "logo" and not self.opts.deburr)) and key != "center" and not pixels
        )
        self.alpha.setVisible(color or key == "silhouette")

    def _on_change(self, label):
        scene = self.doc.scene
        key = scene.bitmap.cacheKey() if scene.bitmap is not None else None
        if key != self.image_id or label == "打开":
            args, self.next_source = self.next_source, None
            self.refresh_source(*(args or ()))
        if scene.region != self._last_rect:
            self._last_rect = scene.region
            self._show_region()
            self.schedule(False)
        self._replace_status()

    def _replace_status(self, *args):
        scene = self.doc.scene
        exists = bool(scene.last_trace and any(s.group == scene.last_trace for s in scene.shapes))
        self.replace_trace.setVisible(exists)
        self.only_inside.setVisible(bool(exists and scene.region and self.replace_trace.isChecked()))

    def _show_region(self):
        region = self.doc.scene.region
        self.region_row.setVisible(region is not None)
        if region:
            x, y, w, h = region
            self.region_text.setText(f"区域  {w} × {h}")
            self.region_text.setToolTip(f"X {x}    Y {y}")

    def refresh_source(self, opts=None, palette=None, start=False):
        self.cancel(quiet=True)
        self._cache.clear()
        self.preview = self.stats = self.proof = None
        self.canvas.set_preview(None)
        self.apply.setEnabled(False)
        scene = self.doc.scene
        im = scene.bitmap
        self.image_id = im.cacheKey() if im is not None else None
        self._last_rect = scene.region
        self.stack.setCurrentIndex(1 if im is not None else 0)
        self.canvas.trace_context = self.enabled and im is not None
        self._show_region()
        self._replace_status()
        if im is None:
            self._set_opts(opts or preset("spot"))
            return
        if self.auto.isChecked() and (self.enabled or start):
            self.worker.warm()
        thumb = im.scaled(
            43, 43, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        self.thumb.setPixmap(QPixmap.fromImage(thumb))
        name = scene.source or "剪贴板图像"
        self.file.setToolTip(name)
        self.file.setText(self.file.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 126))
        self.dims.setText(f"{im.width()} × {im.height()} px")
        if palette is None:
            from .trace import inspect_source

            opts, palette = inspect_source(im, opts)
        self.palette = palette
        while self.chiplay.count():
            old = self.chiplay.takeAt(0)
            if old.widget():
                old.widget().deleteLater()
        for c in self.palette:
            b = Swatch(c, 24)
            b.clicked.connect(lambda checked=False, color=c: self.set_target(color))
            self.chiplay.addWidget(b)
        self.chiplay.addStretch()
        self._set_opts(opts)
        self.schedule(False)

    def set_region(self, r):
        if self.doc.scene.bitmap is None:
            return
        self.doc.update_scene("设置描摹区域", region=r)
        if self.enabled:
            self.canvas.switch("select")

    def signature(self):
        region = self.doc.scene.region
        return self.image_id, self.opts, tuple(region) if region else None

    def activate(self, enabled):
        self.enabled = enabled
        self.canvas.trace_context = enabled and self.doc.scene.bitmap is not None
        if not enabled or self.image_id is None:
            self.cancel(quiet=True)
            self.canvas.set_preview(None)
        elif self.proof == self.signature() and self.preview:
            self.canvas.set_preview(self.preview)
            self.apply.setEnabled(True)
            self._summary()
        else:
            self.schedule(False, instant=True)
        self.canvas.update()
        self.stateChanged.emit()

    def _auto(self, on):
        self.refresh.setVisible(not on or self.worker.active)
        if on and self.enabled:
            self.schedule(False, instant=True)
        if not on:
            self.debounce.stop()
            self._supersede.stop()
            self._queued = False
            if self.worker.active and self.requested != self.signature():
                self.cancel(quiet=True)
            if not self.has_result() and not self.worker.active:
                self._status("点击重新描摹更新预览")

    def _remember(self, key, result, stats):
        # Paths are immutable snapshots. Bound both entry count and geometry,
        # since one photo may be larger than thousands of simple captions.
        weight = stats.get("nodes", 0) + len(result) * 12
        if not result or weight > 60000:
            return
        self._cache[key] = (result, stats, weight)
        self._cache.move_to_end(key)
        while len(self._cache) > 5 or sum(x[2] for x in self._cache.values()) > 100000:
            self._cache.popitem(last=False)

    def _cached(self, key):
        if self.proof == key and self.preview:
            self._present(key, self.preview, self.stats)
            return True
        if key in self._cache:
            self._cache.move_to_end(key)
            result, stats, _ = self._cache[key]
            self._present(key, result, stats)
            return True
        return False

    def _release(self):
        # Stop waiting as soon as the user lifts the mouse.
        if self.enabled and self.debounce.isActive() and self.auto.isChecked():
            self.debounce.start(0)

    def schedule(self, edited=True, instant=False):
        if edited:
            self.settingsChanged.emit()
        if not self.enabled or self.image_id is None:
            return
        self.debounce.stop()
        self._supersede.stop()
        self._queued = False
        auto = self.auto.isChecked()
        key = self.signature()
        if auto and self._cached(key):
            if self.worker.active and key != self.requested:
                self.worker.cancel()
            return
        if self.worker.active and key == self.requested:
            return
        self.apply.setEnabled(False)
        if not self.worker.active:
            self._idle_controls()
        elif not auto:
            self.cancel(quiet=True)
        self._status("参数已调整，点击重新描摹" if not auto else "正在更新预览…")
        self.stateChanged.emit()
        if auto:
            im = self.doc.scene.bitmap
            region = self.doc.scene.region
            area = region[2] * region[3] if region else im.width() * im.height()
            wait = 38 if area <= 160000 else 78 if area <= 1600000 else 135
            self.debounce.start(0 if instant else wait)

    def _manual(self):
        if self.worker.active:
            self.cancel()
        else:
            self.run()

    def run(self):
        self.debounce.stop()
        if not self.enabled or self.image_id is None:
            return
        key = self.signature()
        if self.worker.active:
            # A cheap calculation usually finishes before relaunching a process.
            # Keep only the latest intent and bound waiting for an expensive one.
            if key != self.requested:
                self._queued = True
                self._supersede.start()
            return
        self._queued = False
        self._supersede.stop()
        self.requested = key
        self.apply.setEnabled(False)
        self._busy_delay.start()
        self.worker.start(self.doc.scene.bitmap, self.opts, self.doc.scene.region)

    def _replace_slow(self):
        if self._queued and self.enabled:
            if self.worker.active:
                self.worker.cancel()
            self.run()

    def _busy_controls(self):
        if self.worker.active and self.enabled:
            self.refresh.show()
            self.refresh.setText("停止")
            self.refresh.setIcon(icon("close"))
            self.progress.show()

    def _idle_controls(self):
        self._busy_delay.stop()
        self.progress.hide()
        self.refresh.setVisible(not self.auto.isChecked())
        self.refresh.setText("重新描摹")
        self.refresh.setIcon(icon("reload"))

    def _stale(self):
        if self.enabled and self.requested == self.signature():
            return False
        self._supersede.stop()
        if self._queued and self.enabled:
            self.run()
        else:
            self._idle_controls()
        return True

    def cancel(self, quiet=False):
        self.debounce.stop()
        self._supersede.stop()
        self._queued = False
        self.requested = None
        if self.worker.active:
            self.worker.cancel()
        self._idle_controls()
        if not quiet:
            self.refresh.show()
            self._status("已停止，原图与工程保持不变")
            if self.proof != self.signature():
                self.canvas.set_preview(None)
            self.stateChanged.emit()

    def _status(self, text, error=False):
        if error != self._status_error:
            self._status_error = error
            self.status.setStyleSheet("color:#ffac95;" if error else "color:#b4b4b4;")
        if self.status.text() != text:
            self.status.setText(text)
            self.status.setToolTip(text)

    def _progress(self, value, stage):
        if self.requested == self.signature():
            if not self._busy_delay.isActive():
                self._status(stage + "…")
            self.progress.setValue(value)

    def _error(self, msg):
        if self._stale():
            return
        self.cancel(quiet=True)
        self.canvas.set_preview(None)
        self.proof = None
        self.apply.setEnabled(False)
        self.refresh.show()
        self._status(msg, True)
        self.stateChanged.emit()

    def _summary(self):
        s = self.stats
        if not s:
            return
        size = f" · {s['width']} × {s['height']} 取样" if s["reduced"] else ""
        text = f"{s['faces']:,} 面  ·  {s['nodes']:,} 锚点  ·  {s['colors']} 色  ·  {s['seconds']:.2f} s" + size
        if s["limited"]:
            text += f"\n已精简，原有 {s['original_faces']:,} 面 / {s['original_nodes']:,} 锚点"
        if s["removed_holes"]:
            text += "，部分孔洞已省略"
        if s.get("border_min") != s.get("border_max"):
            text += f"  ·  外描边 {s['border_min']:g}–{s['border_max']:g} px"
        elif s.get("border"):
            text += f"  ·  外描边 {s['border']:.1f} px"
        self._status(text)

    def _done(self, result, stats):
        if self._stale():
            return
        self._remember(self.requested, result, stats)
        self._present(self.requested, result, stats)

    def _present(self, key, result, stats):
        self.preview = result
        self.proof = key
        self.stats = stats
        self.canvas.set_preview(result)
        self._idle_controls()
        self._summary()
        self.apply.setEnabled(bool(result))
        self.stateChanged.emit()

    def has_result(self):
        return self.enabled and self.proof == self.signature() and bool(self.preview) and self.apply.isEnabled()

    def commit(self):
        if not self.has_result():
            self.toast.emit("请先完成描摹预览")
            return
        scene = self.doc.scene
        try:
            merged, ids, gid = integrate_trace(
                scene, self.preview, uuid4().hex, self.replace_trace.isChecked(), self.only_inside.isChecked()
            )
        except ValueError as e:
            self.toast.emit(str(e))
            return
        total = len(ids)
        self.activate(False)
        paper = scene.preview_paper(merged)
        self.doc.set_items(
            merged,
            "局部重描" if scene.region else "位图描摹",
            ids,
            last_trace=gid,
            show_bitmap=False,
            paper=paper,
        )
        self.replace_trace.setChecked(True)
        self.canvas.switch("select")
        self.committed.emit()
        self.toast.emit(f"已添加 {total:,} 个矢量对象，可双击编辑节点")
