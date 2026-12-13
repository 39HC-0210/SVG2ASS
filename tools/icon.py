"""Build a multiresolution Windows app icon from the same vector glyph as the UI."""

import os
import sys
from pathlib import Path
from struct import pack

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication

from svg2ass.icons import pix
from svg2ass.storage import png_data

app = QApplication.instance() or QApplication(["SVG2ASS"])
sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
pos = 6 + 16 * len(sizes)
tables, images = bytearray(), bytearray()
for size in sizes:
    raster = pix("logo", size).toImage()
    assert raster.width() == raster.height() == size
    b = png_data(raster)
    tables += pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(b), pos)
    images += b
    pos += len(b)
target = ROOT / "build" / "SVG2ASS.ico"
target.parent.mkdir(exist_ok=True)
target.write_bytes(pack("<HHH", 0, 1, len(sizes)) + tables + images)
