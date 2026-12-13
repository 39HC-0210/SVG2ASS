"""Order-preserving broad phase for immutable shapes and editable node geometry."""

from __future__ import annotations

from math import floor, sqrt


class Grid:
    """Uniform cells with a bounded list of large or off-board objects.

    Binning uses integer cell coordinates, including negative ones. Neither a
    very large path nor a zoom far beyond the page can allocate a huge grid.
    The exact fill, stroke and distance tests still use the source paths.
    """

    def __init__(self, boxes, count, width, height):
        self.cell = max(1.0, max(width, height) * 1.4 / max(1, sqrt(count)))
        self.cells = {}
        self.broad = []
        self.all = range(count)
        for i, box in enumerate(boxes):
            left, top, right, bottom = self._limits(box)
            if (right - left + 1) * (bottom - top + 1) > 24:
                self.broad.append(i)
                continue
            for y in range(top, bottom + 1):
                for x in range(left, right + 1):
                    self.cells.setdefault((x, y), []).append(i)

    def _limits(self, box):
        step = self.cell
        return (
            floor(box.left() / step),
            floor(box.top() / step),
            floor(box.right() / step),
            floor(box.bottom() / step),
        )

    def query(self, box):
        left, top, right, bottom = self._limits(box)
        count = (right - left + 1) * (bottom - top + 1)
        if count > min(4096, max(24, len(self.all) // 4)):
            return self.all
        if not self.broad and count == 1:
            return self.cells.get((left, top), ())
        result = set(self.broad)
        for y in range(top, bottom + 1):
            for x in range(left, right + 1):
                result.update(self.cells.get((x, y), ()))
        return sorted(result)
