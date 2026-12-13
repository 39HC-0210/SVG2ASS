"""Serial batch conversion off the UI thread, using one reusable process."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .storage import PROJECT, RASTER

EXTENSIONS = frozenset((*RASTER, PROJECT, ".svg", ".txt", ".ass", ".ssa"))


def expand_inputs(paths):
    """Top-level only: never recurse into a previous result directory."""
    seen = set()
    for entry in paths:
        path = Path(entry).absolute()
        for source in sorted(path.iterdir()) if path.is_dir() else [path]:
            if source.suffix.lower() not in EXTENSIONS or not source.is_file():
                continue
            real = source.resolve()
            if real not in seen:
                yield source
                seen.add(real)


def convert_one(source, flags):
    """Write a full set to private staging before publishing its files."""
    from .cli import SUFFIXES, convert, parser

    args = parser().parse_args([str(source), *flags])
    if not args.out or args.overwrite or args.report:
        raise ValueError("批处理需要独立的输出目录并禁止覆盖")
    output = args.out
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output, prefix=".svg2ass-") as tmp:
        args.out = Path(tmp)
        result = convert(source, args)
        for n in range(1, 100001):
            stem = source.stem if n == 1 else f"{source.stem}-{n:02d}"
            dest = {k: output / (stem + SUFFIXES[k]) for k in result["outputs"]}
            if not any(path.exists() or path.is_symlink() for path in dest.values()):
                break
        else:
            raise FileExistsError("同名输出过多，请另选目录")
        for key, item in result["outputs"].items():
            # Win32 rename refuses to replace a race winner. On POSIX create
            # a hard link on this same disk, also requiring a new filename.
            if os.name == "nt":
                os.rename(item, dest[key])
            else:
                os.link(item, dest[key])
        result["outputs"] = {k: str(v) for k, v in dest.items()}
        result["renamed"] = stem != source.stem
        return result


def batch_main():
    from PySide6.QtCore import QCoreApplication

    _app = QCoreApplication.instance() or QCoreApplication(["SVG2ASS"])
    for line in sys.stdin.buffer:
        try:
            job = json.loads(line)
            result = convert_one(Path(job["source"]), job["flags"])
            raw = json.dumps(result, ensure_ascii=True, allow_nan=False)
        except (KeyboardInterrupt, SystemExit) as exc:
            if isinstance(exc, KeyboardInterrupt):
                return 1
            raw = json.dumps({"ok": False, "error": "参数错误，请检查设置"})
        except BaseException as exc:
            raw = json.dumps({"ok": False, "error": str(exc)[:600] or "转换失败"})
        sys.stdout.buffer.write(raw.encode("ascii") + b"\n")
        sys.stdout.buffer.flush()
    return 0


class BatchRunner(QObject):
    """Submit a single job at a time. A failed input cannot block later ones."""

    starting = Signal(int)
    converted = Signal(int, object)
    done = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None
        self.running = False
        self.stop_pending = False
        self.paused = False
        self.waiting = False
        self.results = []
        self.timeout = QTimer(self, singleShot=True, interval=240000)
        self.timeout.timeout.connect(self._timeout)

    def start(self, paths, flags):
        if self.running:
            return
        self.files = list(paths)
        self.flags = list(flags)
        self.results = []
        self.running = True
        self.stop_pending = self.paused = self.waiting = False
        self._dispatch()

    def _dispatch(self):
        if not self.running or self.waiting:
            return
        i = len(self.results)
        if self.stop_pending or i >= len(self.files):
            self._finish()
            return
        if self.paused:
            return
        self.waiting = True
        self.starting.emit(i)
        if self.process is None:
            proc = self.process = QProcess(self)
            args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).with_name("__main__.py"))]
            proc.readyReadStandardOutput.connect(lambda: self._receive(proc))
            proc.readyReadStandardError.connect(lambda: self._log(proc))
            proc.finished.connect(lambda *a: self._exited(proc))
            proc.errorOccurred.connect(lambda e: self._failed(proc, e))
            self.log = ""
            proc.start(sys.executable, [*args, "--batch-worker"])
        data = json.dumps({"source": str(self.files[i]), "flags": self.flags}, ensure_ascii=True)
        if not self.running or self.process is None:
            return
        self.timeout.start()
        if self.process.write(data.encode("ascii") + b"\n") < 0:
            self._abort("任务发送失败")

    def pause(self, value):
        self.paused = value
        if not value:
            self._dispatch()

    def stop(self):
        # Allow the worker to leave TemporaryDirectory and publish any
        # completed output before signalling completion to the dialog.
        self.stop_pending = True
        if not self.waiting:
            self._finish()

    def _receive(self, proc):
        if proc is not self.process or not self.waiting or not proc.canReadLine():
            return
        try:
            result = json.loads(bytes(proc.readLine()))
            if not isinstance(result, dict) or "ok" not in result:
                raise ValueError()
        except (ValueError, TypeError):
            self._abort("批处理返回数据异常")
            return
        self._record(result)

    def _log(self, proc):
        data = bytes(proc.readAllStandardError()).decode("utf8", "replace")
        if proc is self.process:
            self.log = (self.log + data)[-300:]

    def _record(self, result):
        if not self.waiting:
            return
        self.timeout.stop()
        i = len(self.results)
        self.waiting = False
        result["source"] = str(self.files[i])
        self.results.append(result)
        self.converted.emit(i, result)
        QTimer.singleShot(0, self._dispatch)

    def _abort(self, reason):
        self._retire()
        self._record({"ok": False, "error": reason})

    def _timeout(self):
        self._abort("单项转换超过 240 秒，请降低采样或限制精度")

    def _exited(self, proc):
        if self.process is proc:
            self.process = None
            if self.waiting:
                self._record({"ok": False, "error": "转换进程退出。" + self.log})
        proc.deleteLater()

    def _failed(self, proc, error):
        if proc is self.process and error == QProcess.ProcessError.FailedToStart:
            self.stop_pending = True
            self._abort("转换引擎无法启动。" + proc.errorString())

    def _retire(self):
        proc, self.process = self.process, None
        if proc is not None:
            proc.closeWriteChannel()
            if proc.state() != QProcess.ProcessState.NotRunning and not proc.waitForFinished(400):
                proc.kill()
                proc.waitForFinished(1500)
            proc.deleteLater()

    def _finish(self):
        if not self.running:
            return
        self.running = False
        self.timeout.stop()
        self._retire()
        self.done.emit()
