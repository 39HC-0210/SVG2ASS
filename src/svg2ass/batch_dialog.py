"""A local, opt-in queue for recurring subtitle assets."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, QTemporaryDir, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHeaderView,
    QLineEdit,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from . import ass
from .batch_engine import EXTENSIONS, BatchRunner, expand_inputs
from .icons import ACCENT, LIGHT, MUTED
from .profiles import load_profile, save_profile
from .storage import save_text
from .trace_options import PRESETS
from .widgets import Combo, btn, check, frame, hbox, label, row, scroll, separator, spin, tool, vbox

FORMATS = (
    ("ass", "ASS 字幕"),
    ("svg", "SVG 图形"),
    ("s2a", "可编辑工程"),
    ("png", "透明 PNG"),
    ("events", "分层事件"),
    ("tags", "绘图标签"),
    ("txt", "纯路径"),
    ("pdf", "PDF"),
    ("clip", "裁剪"),
    ("iclip", "反向裁剪"),
)


class BatchDialog(QDialog):
    def __init__(self, window, paths=()):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("批量转换")
        self.setMinimumSize(846, 526)
        self.resize(997, 606)
        self.setAcceptDrops(True)
        self.sources = []
        self.entries = {}
        self.previous = []
        self.runner = BatchRunner(self)
        self.runner.starting.connect(self._new_item)
        self.runner.converted.connect(self._result)
        self.runner.done.connect(self._done)
        self.scratch = QTemporaryDir()
        base = vbox(self, 0)
        work = hbox(gap=0)
        base.addLayout(work, 1)
        queue = QWidget()
        left = vbox(queue, 11, (17, 14, 16, 15))
        work.addWidget(queue, 1)
        work.addWidget(separator(True))
        settings = frame("panel")
        settings.setFixedWidth(307)
        self.settings = settings
        work.addWidget(settings)
        self.actions = row(
            btn("添加文件", self.browse, "plus", h=29),
            btn("文件夹", self.folder, "folder", h=29),
            None,
            btn("移除所选", self.remove, role="flat", h=27),
            tool("clear", "清空列表，不会删除文件", self.clear, 27, px=16),
        )
        self.count = label("转换队列", "section")
        self.summary = label("", "tiny")
        left.addWidget(row(self.count, None, self.summary))
        left.addWidget(self.actions)
        self.stack = QStackedWidget()
        empty = frame("well")
        hint = vbox(empty, 10, 20)
        hint.addStretch()
        for s, role in (
            ("拖入一组图片或文件夹", "strong"),
            ("位图、SVG、ASS、绘图文本与 S2A 工程", "muted"),
            ("只处理文件夹第一层。同名结果自动加序号。", "tiny"),
        ):
            b = label(s, role)
            b.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hint.addWidget(b)
        hint.addStretch()
        self.stack.addWidget(empty)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setHeaderLabels(["文件", "状态", "面 / 锚点", "用时"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for n, size in ((1, 82), (2, 104), (3, 69)):
            self.tree.header().resizeSection(n, size)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.setAccessibleName("转换队列")
        self.tree.itemSelectionChanged.connect(self._details)
        self.stack.addWidget(self.tree)
        left.addWidget(self.stack, 1)
        self.details = label("选中文件查看完整路径或错误信息。", "tiny")
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        left.addWidget(self.details)
        self.dest = QLineEdit()
        self.dest.setPlaceholderText("选择输出文件夹")
        self.dest.setFixedHeight(31)
        self.dest.setAccessibleName("批量输出目录")
        self.dest.textChanged.connect(self._sync)
        self.choose = tool("folder", "更改输出目录", self.choose_target, 30)
        left.addWidget(row(label("输出到", "muted"), (self.dest, 1), self.choose))
        self._make_options(settings)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        base.addWidget(self.progress)
        footer = frame("foot")
        bottom = hbox(footer, 9, (17, 9, 16, 9))
        self.status = label("", "tiny")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.report = btn("保存报告", self.save_report, "save", "flat", 30)
        self.show_files = btn("打开输出目录", self.show_output, "folder", "flat", 30)
        self.cancel = btn("关闭", self.reject, role="flat")
        self.go = btn("开始转换", self.start, "play", "primary", 32)
        self.go.setMinimumWidth(105)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.report)
        bottom.addWidget(self.show_files)
        bottom.addWidget(separator(True, 17))
        bottom.addWidget(self.cancel)
        bottom.addWidget(self.go)
        base.addWidget(footer)
        self.results_dir = None
        self._notice("同名结果自动加序号，保留已有文件。")
        self.add_paths(paths)
        self._sync()

    def _make_options(self, box):
        panel = QWidget()
        vbox(box, 0).addWidget(scroll(panel))
        lay = vbox(panel, 11, (16, 16, 16, 16))
        lay.addWidget(
            row(
                label("位图描摹", "section"),
                None,
                tool("folder", "载入描摹方案 JSON", self.config_file, 26, px=16),
            )
        )
        trace = self.window.trace
        opts = trace.opts
        self.combo = Combo([("逐张自动推荐", "auto"), ("当前参数  ·  " + PRESETS[opts.preset][0], "current")])
        self.entries["current"] = opts
        for key, title in PRESETS.items():
            self.combo.addItem(title[0], key)
        for name, cfg in trace.library.entries.items():
            self.add_profile("收藏  ·  " + name, cfg)
        self.combo.setAccessibleName("批处理描摹预设")
        if trace.enabled and self.window.doc.scene.bitmap is not None:
            self.combo.choose("current")
        lay.addWidget(self.combo)
        lay.addWidget(label("方案会保留目标色。输入已有矢量时直接使用可见对象。", "tiny", True))
        self.faces = spin(0, 30000)
        self.nodes = spin(0, 1500000)
        for widget, title in ((self.faces, "面数上限"), (self.nodes, "锚点上限")):
            widget.setSpecialValueText("不限")
            widget.setAccessibleName(title)
        lay.addWidget(row(label("面数", "muted"), (self.faces, 1), label("锚点", "muted"), (self.nodes, 1)))
        self.combo.currentIndexChanged.connect(self.option_changed)
        self.option_changed()
        lay.addWidget(separator())
        lay.addWidget(label("输出格式", "section"))
        self.formats = {}
        grid = QGridLayout()
        grid.setVerticalSpacing(7)
        grid.setHorizontalSpacing(9)
        for i, (key, title) in enumerate(FORMATS):
            item = check(title, value=key == "ass")
            item.toggled.connect(self._sync)
            grid.addWidget(item, i // 2, i % 2)
            self.formats[key] = item
        lay.addLayout(grid)
        lay.addWidget(separator())
        self.level = Combo([("自动", None)] + [("\\p" + str(i), i) for i in range(1, 9)], 28)
        self.level.setMinimumWidth(104)
        self.level.setAccessibleName("批处理绘图精度")
        lay.addWidget(row(label("绘图精度", "muted"), None, self.level))
        self.reuse = check("使用当前事件时间、样式与定位")
        code = self.window.code
        self.reuse.setToolTip(
            f"{code.event_style}   {ass.time_string(code.start)} – {ass.time_string(code.end)}\n"
            "复用当前层级及合并规则，覆盖各工程原有的 ASS 输出设置。"
        )
        self.tight = check("按内容裁切并归零")
        self.tight.setToolTip("按图案外接框导出。工程仍会保留原始画板。")
        lay.addWidget(self.reuse)
        lay.addWidget(self.tight)
        lay.addStretch(1)

    def add_profile(self, title, cfg):
        key = f"recipe-{len(self.entries)}"
        self.entries[key] = cfg
        self.combo.addItem(title, key)
        return key

    def option_changed(self):
        opts = self.entries.get(self.combo.currentData())
        self.faces.setValue(opts.face_limit if opts else 0)
        self.nodes.setValue(opts.node_limit if opts else 0)

    def config_file(self):
        filename, _ = QFileDialog.getOpenFileName(self, "载入描摹方案", self.window.folder, "描摹方案 (*.json)")
        if not filename:
            return
        try:
            key = self.add_profile(Path(filename).stem, load_profile(filename))
            self.combo.setCurrentIndex(self.combo.findData(key))
        except (ValueError, OSError) as e:
            self._notice(str(e), True)

    def browse(self):
        filt = "可转换文件 (" + " ".join("*" + x for x in sorted(EXTENSIONS)) + ");;所有文件 (*)"
        names, _ = QFileDialog.getOpenFileNames(self, "添加待转换文件", self.window.folder, filt)
        if names:
            self.add_paths(names)

    def folder(self):
        name = QFileDialog.getExistingDirectory(self, "添加文件夹", self.window.folder)
        if name:
            self.add_paths([name])

    def choose_target(self):
        name = QFileDialog.getExistingDirectory(self, "选择输出目录", self.dest.text() or self.window.folder)
        if name:
            self.dest.setText(name)

    def add_paths(self, paths):
        if self.runner.running:
            return
        seen = {file.resolve() for file in self.sources}
        count = len(seen)
        try:
            for file in expand_inputs(paths):
                if file.resolve() in seen:
                    continue
                seen.add(file.resolve())
                self.sources.append(file)
                node = QTreeWidgetItem([file.name, "等待", "—", "—"])
                node.setToolTip(0, str(file))
                node.setForeground(1, QBrush(QColor(MUTED)))
                self.tree.addTopLevelItem(node)
            if self.sources and not self.dest.text():
                self.dest.setText(str(self.sources[0].parent / "SVG2ASS-output"))
            if paths and count == len(seen):
                self._notice("没有找到新的可转换文件。", True)
        except OSError as e:
            self._notice(str(e), True)
        self._sync()

    def remove(self):
        if not self.runner.running:
            for item in reversed(sorted(self.tree.selectedItems(), key=self.tree.indexOfTopLevelItem)):
                i = self.tree.indexOfTopLevelItem(item)
                self.sources.pop(i)
                self.tree.takeTopLevelItem(i)
            self._sync()

    def clear(self):
        if not self.runner.running:
            self.tree.clear()
            self.sources = []
            self.progress.setValue(0)
            self.summary.clear()
            self._sync()

    def _notice(self, text, bad=False):
        self.status.setToolTip(text)
        self.status.setText(
            self.status.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, max(260, self.status.width())
            )
        )
        self.status.setStyleSheet("color:#ffa587" if bad else "")

    def _details(self):
        items = self.tree.selectedItems()
        text = items[0].toolTip(1) or items[0].toolTip(0) if items else "选中文件查看完整路径或错误信息。"
        self.details.setToolTip(text)
        plain = "  ·  ".join(text.splitlines())
        self.details.setText(
            self.details.fontMetrics().elidedText(
                plain, Qt.TextElideMode.ElideMiddle, max(260, self.details.width())
            )
        )

    def _sync(self):
        running = self.runner.running
        self.stack.setCurrentIndex(int(bool(self.sources)))
        self.count.setText("转换队列  ·  " + str(len(self.sources)))
        for w in (self.actions, self.dest, self.choose, self.settings):
            w.setEnabled(not running)
        self.setAcceptDrops(not running)
        self.report.setVisible(bool(self.previous) and not running)
        self.show_files.setVisible(bool(self.results_dir) and not running)
        self.cancel.setText("停止" if running else "关闭")
        self.go.setText(("继续" if self.runner.paused else "暂停") if running else "开始转换")
        ready = bool(
            self.sources and self.dest.text().strip() and any(f.isChecked() for f in self.formats.values())
        )
        self.go.setEnabled(not self.runner.stop_pending if running else ready)

    def arguments(self, output):
        flags = ["--out", str(output), "--formats"]
        flags.extend(name for name, w in self.formats.items() if w.isChecked())
        key = self.combo.currentData()
        if key in self.entries:
            if not self.scratch.isValid():
                raise OSError("无法创建临时方案")
            cfg = Path(self.scratch.path()) / "batch.json"
            save_profile(cfg, self.entries[key])
            flags += ["--config", str(cfg)]
        elif key != "auto":
            flags += ["--preset", key]
        flags += ["--faces", str(self.faces.value()), "--nodes", str(self.nodes.value())]
        if self.level.currentData() is not None:
            flags += ["--p", str(self.level.currentData())]
        if self.tight.isChecked():
            flags.append("--tight")
        if self.reuse.isChecked():
            code = self.window.code
            flags += [
                "--start",
                ass.time_string(code.start),
                "--end",
                ass.time_string(code.end),
                "--style=" + code.event_style,
                "--layer",
                str(code.layer),
                "--compact" if code.compact else "--no-compact",
                "--ignore-placement",
            ]
            if code.placement:
                pl = code.placement
                flags += [
                    "--playres",
                    str(pl.width),
                    str(pl.height),
                    "--offset",
                    str(pl.x),
                    str(pl.y),
                    "--scale-percent",
                    str(pl.percent),
                ]
        return flags

    def start(self):
        if self.runner.running:
            self.runner.pause(not self.runner.paused)
            self._sync()
            self._notice(
                ("当前文件完成后暂停。" if self.runner.waiting else "已暂停。")
                if self.runner.paused
                else "正在转换…"
            )
            return
        if (
            not self.sources
            or not self.dest.text().strip()
            or not any(x.isChecked() for x in self.formats.values())
        ):
            self._notice("请添加文件、设置输出目录并勾选至少一种格式。", True)
            return
        try:
            output = Path(self.dest.text().strip()).expanduser()
            if not output.is_absolute():
                raise ValueError("请指定输出目录的完整路径")
            if output.exists() and not output.is_dir():
                raise ValueError("请选择输出文件夹")
            flags = self.arguments(output)
            output.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError, RuntimeError) as exc:
            self._notice(str(exc), True)
            return
        self.results_dir = output
        self.progress.setRange(0, len(self.sources))
        self.progress.setValue(0)
        self.errors = 0
        self.renamed = 0
        self.previous = []
        self.summary.setText(f"0 / {len(self.sources)}")
        for i in range(len(self.sources)):
            item = self.tree.topLevelItem(i)
            item.setText(1, "等待")
            item.setText(2, "—")
            item.setText(3, "—")
            item.setToolTip(1, "")
            item.setForeground(1, QBrush(QColor(MUTED)))
        self.runner.start(self.sources, flags)
        self._sync()

    def _new_item(self, i):
        item = self.tree.topLevelItem(i)
        self.tree.scrollToItem(item)
        item.setText(1, "转换中")
        item.setForeground(1, QBrush(QColor(ACCENT)))
        self._notice("正在转换    " + self.sources[i].name)

    def _result(self, i, result):
        item = self.tree.topLevelItem(i)
        if result["ok"]:
            stats = result["stats"]
            changed = result.get("renamed", False)
            self.renamed += int(changed)
            warnings = result.get("warnings", [])
            item.setText(1, "有提示" if warnings else "已改名" if changed else "完成")
            item.setForeground(1, QBrush(QColor("#ffbd85" if warnings else LIGHT)))
            item.setText(2, f"{stats['faces']:,} / {stats['nodes']:,}")
            item.setText(3, f"{result['elapsed']:.2f} s")
            notes = list(warnings) + list(result["outputs"].values())
            item.setToolTip(1, "\n".join(notes))
        else:
            self.errors += 1
            item.setText(1, "失败")
            item.setForeground(1, QBrush(QColor("#ff9676")))
            item.setToolTip(1, result.get("error") or "请检查输入文件")
        self.progress.setValue(i + 1)
        self.summary.setText(f"{i + 1} / {len(self.sources)}   ·   失败 {self.errors}")
        if self.runner.paused:
            self._notice("已暂停。")
        self._details()

    def _done(self):
        self.previous = list(self.runner.results)
        total = len(self.previous)
        for i in range(total, len(self.sources)):
            self.tree.topLevelItem(i).setText(1, "已停止")
        final = "已停止" if total < len(self.sources) else "转换结束"
        self._sync()
        suffix = f"   ·   {self.renamed} 个同名项已加序号" if self.renamed else ""
        self._notice(
            f"{final}    成功 {total - self.errors}   ·   失败 {self.errors}" + suffix, self.errors > 0
        )

    def save_report(self):
        if not self.previous:
            return
        name, _ = QFileDialog.getSaveFileName(
            self, "保存上一批转换报告", str(self.results_dir / "转换报告.json"), "JSON (*.json)"
        )
        if not name:
            return
        try:
            protected = {Path(r["source"]).resolve() for r in self.previous}
            protected.update(Path(p).resolve() for r in self.previous for p in r.get("outputs", {}).values())
            if Path(name).resolve() in protected:
                raise ValueError("报告不能覆盖素材或转换结果")
            save_text(name, json.dumps(self.previous, ensure_ascii=False, indent=2))
            self._notice("已保存报告。")
        except (OSError, ValueError) as exc:
            self._notice(str(exc), True)

    def show_output(self):
        if self.results_dir and self.results_dir.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.results_dir)))

    def reject(self):
        if self.runner.running:
            self._notice("当前文件完成后停止，已完成的结果保留。")
            self.runner.stop()
            self._sync()
            return
        super().reject()

    def closeEvent(self, event):
        if self.runner.running:
            self.reject()
            event.ignore()
            return
        super().closeEvent(event)

    def dragEnterEvent(self, event):
        if not self.runner.running and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_paths([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        event.acceptProposedAction()
