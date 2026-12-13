"""Keep the operating system's caption, snap gestures and window controls.

Windows uses the small icon for the caption and the large one for the task
switcher. Only request a caption without an icon, keeping EXE/taskbar identity.
No frame workarounds are needed on other Qt platforms.
"""

from __future__ import annotations

import atexit
import ctypes as ct
import logging
import sys
from functools import lru_cache

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QMainWindow


class CaptionStyle(QObject):
    def eventFilter(self, target, event):
        if (
            event.type() == QEvent.Type.Show
            and isinstance(target, (QMainWindow, QDialog))
            and not isinstance(target, QFileDialog)
            and target.isWindow()
            and not (target.windowFlags() & Qt.WindowType.FramelessWindowHint)
        ):
            if isinstance(target, QDialog) and target.screen() and not target.isMaximized():
                fit_dialog(target, target.screen().availableGeometry())
            try:
                apply_caption(int(target.winId()))
            except (OSError, AttributeError, ValueError):
                logging.debug("Native caption not available", exc_info=True)
        return False


def fit_dialog(dialog, area):
    """Keep utility-window action buttons reachable at high Windows DPI."""
    size = dialog.size().boundedTo(area.adjusted(12, 32, -12, -14).size())
    if size != dialog.size():
        dialog.resize(size)
        dialog.move(area.center().x() - dialog.width() // 2, area.center().y() - dialog.height() // 2 - 14)


def install(app):
    if sys.platform == "win32" and app.platformName() == "windows" and not hasattr(app, "_caption_style"):
        app._caption_style = CaptionStyle(app)
        app.installEventFilter(app._caption_style)


@lru_cache(maxsize=1)
def caption_icon():
    # NULL makes Windows fall back to the EXE icon or the generic window
    # symbol. A transparent, process-lifetime HICON avoids both fallbacks.
    user = ct.windll.user32
    user.CreateIcon.restype = ct.c_void_p
    icon = ct.c_void_p(
        user.CreateIcon(
            None, 16, 16, 1, 1, ct.create_string_buffer(bytes([255]) * 32), ct.create_string_buffer(32)
        )
    )
    if not icon:
        raise OSError("CreateIcon failed")
    atexit.register(user.DestroyIcon, icon)
    return icon


def apply_caption(handle):
    hwnd = ct.c_void_p(handle)
    user = ct.windll.user32
    user.SendMessageW(hwnd, 0x0080, 0, caption_icon())
    dwm = ct.windll.dwmapi
    # Unsupported attributes simply return E_INVALIDARG on older systems.
    for attribute, number in ((20, 1), (35, 0x1B1B1B), (36, 0xDCDCDC)):
        value = ct.c_int(number)
        rc = dwm.DwmSetWindowAttribute(hwnd, attribute, ct.byref(value), ct.sizeof(value))
        if rc and attribute == 20:
            dwm.DwmSetWindowAttribute(hwnd, 19, ct.byref(value), ct.sizeof(value))
    # SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)
