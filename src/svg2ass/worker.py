"""Isolated, reusable tracing process with hard cancellation.

No local service, shell, pickle or network endpoint. The process exchanges
only job metadata over stdio and raw image data in a private temporary folder.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path as File

from PySide6.QtCore import (
    QDataStream,
    QFile,
    QIODevice,
    QObject,
    QProcess,
    QRunnable,
    Qt,
    QTemporaryDir,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QImage
from shiboken6 import isValid

from .geometry import Shape, fresh
from .trace_options import Options


def _write(path, items):
    f = QFile(str(path))
    if not f.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(f.errorString())
    stream = QDataStream(f)
    stream.writeUInt32(len(items))
    for s in items:
        stream.writeQString(s.fill or "")
        stream.writeQString(s.stroke or "")
        stream.writeDouble(s.width)
        stream.writeBool(s.outside)
        stream.writeQString(s.name)
        stream << s.path
    f.close()
    if stream.status() != QDataStream.Status.Ok:
        raise OSError("无法写入描摹缓存")


def _read(path):
    f = QFile(str(path))
    if not f.open(QIODevice.OpenModeFlag.ReadOnly):
        raise OSError(f.errorString())
    stream = QDataStream(f)
    count = stream.readUInt32()
    if count > 30000:
        raise ValueError("描摹对象过多")
    items = []
    for _ in range(count):
        fill = stream.readQString() or None
        stroke = stream.readQString() or None
        width = stream.readDouble()
        outside = stream.readBool()
        name = stream.readQString()
        path = fresh()
        stream >> path
        items.append(Shape(path, fill, stroke, width, name=name, outside=outside))
    f.close()
    if stream.status() != QDataStream.Status.Ok:
        raise OSError("描摹结果不完整，请重试")
    return items


def worker_main(folder):
    from .trace import trace_image

    base = File(folder)
    raw = source = last = None
    cache = {}

    def send(record):
        sys.stdout.buffer.write((json.dumps(record, ensure_ascii=True) + "\n").encode("ascii"))
        sys.stdout.buffer.flush()

    for line in sys.stdin.buffer:
        try:
            job = json.loads(line)
            if job.get("exit"):
                return 0
            w, h = job["size"]
            if not 0 < w * h <= 55_000_000:
                raise ValueError("无法读取位图尺寸")
            if job["id"] != last:
                raw = (base / "in.rgba").read_bytes()
                if len(raw) != w * h * 4:
                    raise ValueError("位图缓存已失效")
                source = QImage(raw, w, h, w * 4, QImage.Format.Format_RGBA8888)
                last = job["id"]
                cache.clear()
            work, stats = trace_image(
                source,
                Options.load(job["opts"]),
                job.get("region"),
                lambda n, s: send({"pct": n, "stage": s}),
                _cache=cache,
            )
            _write(base / "out.bin", work)
            send({"done": stats})
            del work
        except (KeyboardInterrupt, SystemExit):
            return 0
        except BaseException as e:
            send({"error": str(e)[:360] or "描摹失败"})
    return 0


def _write_source(path, image):
    data = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if data.isNull():
        raise ValueError("无法分配位图缓存")
    if data.bytesPerLine() != data.width() * 4:
        data = data.copy()
    with path.open("wb") as f:
        f.write(data.constBits())


class TransferSignals(QObject):
    done = Signal(object, object, str)


class Transfer(QRunnable):
    """Retain the private directory until even a cancelled I/O finishes."""

    def __init__(self, folder, image=None):
        super().__init__()
        self.token = object()
        self.folder = folder
        self.image = QImage(image) if image is not None else None
        self.signals = TransferSignals()

    def run(self):
        try:
            base = File(self.folder.path())
            if self.image is None:
                result = _read(base / "out.bin")
            else:
                _write_source(base / "in.rgba", self.image)
                result = None
        except Exception as exc:
            self.signals.done.emit(self.token, None, str(exc) or "无法读写描摹缓存")
        else:
            self.signals.done.emit(self.token, result, "")


class TraceProcess(QObject):
    success = Signal(object, object)
    progress = Signal(int, str)
    failure = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scratch = None
        self.key = None
        self.process = None
        self.active = False
        self.buffer = bytearray()
        self.error_text = ""
        # Each retired process keeps its own temporary directory until Qt
        # confirms that all handles have been released.
        self.retired = {}
        self._io_pool = None
        self._transfer = None
        self.idle = QTimer(self, singleShot=True, interval=90000)
        self.idle.timeout.connect(self._idle_stop)
        self.guard = QTimer(self, singleShot=True, interval=150000)
        self.guard.timeout.connect(self._timeout)

    def _timeout(self):
        if self.active:
            self.cancel()
            self.failure.emit("描摹时间超过 150 秒。请降低分辨率或缩小范围。")

    def warm(self):
        """Prepare an isolated engine asynchronously. No image data is sent."""
        if self.process is not None:
            return True
        if self.scratch is None or not self.scratch.isValid():
            self.scratch = QTemporaryDir()
            self.key = None
        if not self.scratch.isValid():
            return False
        proc = QProcess(self)
        self.process = proc
        self.buffer.clear()
        self.error_text = ""
        args = [] if getattr(sys, "frozen", False) else [str(File(__file__).resolve().with_name("__main__.py"))]
        args.extend(["--trace-worker", self.scratch.path()])
        proc.readyReadStandardOutput.connect(lambda: self._consume(proc))
        proc.readyReadStandardError.connect(lambda: self._error_data(proc))
        proc.finished.connect(lambda *args: self._ended(proc))
        proc.errorOccurred.connect(lambda kind: self._failed(proc, kind))
        proc.start(sys.executable, args)
        if self.process is proc and not self.active:
            self.idle.start()
        return self.process is proc

    def _idle_stop(self):
        if not self.active and self.process is not None:
            self._retire(graceful=True)

    def start(self, image, options, region=None):
        if self.active:
            self.cancel()
        if not self.warm():
            self.failure.emit("无法准备描摹引擎或临时目录")
            return
        self.idle.stop()
        try:
            key = str(image.cacheKey())
            job = {"opts": options.save(), "region": region, "id": key, "size": [image.width(), image.height()]}
            msg = (json.dumps(job, ensure_ascii=True) + "\n").encode("ascii")
            self.active = True
            self.progress.emit(1, "准备描摹")
            self.guard.start()
            if key != self.key:
                if image.width() * image.height() >= 800000:
                    self._submit(Transfer(self.scratch, image), (key, msg))
                    return
                _write_source(File(self.scratch.path()) / "in.rgba", image)
            self._send(key, msg)
        except (ValueError, OSError, RuntimeError) as e:
            self.cancel()
            self.failure.emit(str(e))

    def _send(self, key, msg):
        self.key = key
        if self.process.write(msg) < 0:
            raise RuntimeError("无法发送描摹任务")

    def _submit(self, task, meta):
        if self._io_pool is None:
            self._io_pool = QThreadPool(self)
            self._io_pool.setMaxThreadCount(1)
        self._transfer = (task.token, meta)
        task.signals.done.connect(self._transferred, Qt.ConnectionType.QueuedConnection)
        self._io_pool.start(task)

    def _transferred(self, token, result, error):
        if self._transfer is None or self._transfer[0] is not token or not self.active:
            return
        meta = self._transfer[1]
        self._transfer = None
        if error:
            self.cancel()
            self.failure.emit(error)
        elif result is not None:
            self.guard.stop()
            self.active = False
            self.idle.start()
            self.success.emit(result, meta)
        else:
            try:
                self._send(*meta)
            except RuntimeError as exc:
                self.cancel()
                self.failure.emit(str(exc))

    def _reset_transfer(self):
        if self._io_pool is not None:
            self._io_pool.clear()
        self._transfer = None
        self.key = None
        self.scratch = None

    def _error_data(self, proc):
        line = bytes(proc.readAllStandardError()).decode("utf-8", "replace")
        if proc is self.process:
            self.error_text = (self.error_text + line)[-500:]

    def _failed(self, proc, kind):
        if kind != QProcess.ProcessError.FailedToStart:
            return
        if proc is self.process:
            self.process = None
            self._reset_transfer()
            was_active, self.active = self.active, False
            self.guard.stop()
            self.idle.stop()
            if was_active:
                self.failure.emit("无法启动描摹引擎。" + proc.errorString())
        self.retired.pop(proc, None)
        proc.deleteLater()

    def _ended(self, proc):
        # QProcess may emit finished while its parent is being destroyed.
        if not isValid(self) or not isValid(self.guard):
            return
        self.retired.pop(proc, None)
        if proc is self.process:
            self.process = None
            self._reset_transfer()
            self.guard.stop()
            if self.active:
                self.active = False
                self.failure.emit("描摹引擎已退出，请尝试较小的区域。" + self.error_text[-120:])
        proc.deleteLater()

    def _consume(self, proc):
        if proc is not self.process:
            return
        self.buffer.extend(bytes(proc.readAllStandardOutput()))
        while proc is self.process and b"\n" in self.buffer:
            raw, _, self.buffer = self.buffer.partition(b"\n")
            try:
                data = json.loads(raw)
                if "pct" in data:
                    self.progress.emit(data["pct"], data["stage"])
                    continue
                if "done" in data and (File(self.scratch.path()) / "out.bin").stat().st_size >= 400000:
                    self._submit(Transfer(self.scratch), data["done"])
                    continue
                self.guard.stop()
                self.active = False
                self.idle.start()
                if "error" in data:
                    self.failure.emit(data["error"])
                elif "done" in data:
                    result = _read(File(self.scratch.path()) / "out.bin")
                    self.success.emit(result, data["done"])
            except (ValueError, OSError, KeyError, RuntimeError) as e:
                self.cancel()
                self.failure.emit(str(e))
                return

    def _retire(self, graceful=False):
        self.guard.stop()
        self.idle.stop()
        self.active = False
        old, self.process = self.process, None
        if old is not None:
            self.retired[old] = self.scratch
            self._reset_transfer()
            if graceful:
                old.closeWriteChannel()
            else:
                old.kill()

    def cancel(self):
        # Never wait for a worker on the interactive path.
        self._retire()

    def close(self):
        self._retire(graceful=not self.active)
        for proc in tuple(self.retired):
            if isValid(proc) and proc.state() != QProcess.ProcessState.NotRunning:
                if not proc.waitForFinished(450) and isValid(proc):
                    proc.kill()
                    proc.waitForFinished(450)
        self.retired.clear()
        if self._io_pool is not None:
            self._io_pool.waitForDone()
        if self.scratch is not None:
            self.scratch.remove()
