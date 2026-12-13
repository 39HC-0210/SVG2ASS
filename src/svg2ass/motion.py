"""Follow the user's Windows client-area animation preference."""

import os
import sys

from PySide6.QtWidgets import QApplication


def motion_enabled():
    if os.environ.get("SVG2ASS_REDUCED_MOTION", "").lower() in {"1", "true", "yes"}:
        return False
    app = QApplication.instance()
    if app is None or app.platformName() in {"offscreen", "minimal"}:
        return False
    if sys.platform == "win32":
        import ctypes

        try:
            value = ctypes.c_int()
            # SPI_GETCLIENTAREAANIMATION
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0):
                return bool(value.value)
        except (AttributeError, OSError):
            pass
    return True
