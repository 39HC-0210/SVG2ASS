"""Map editable artwork into an ASS script frame, independently of the document."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

from .geometry import Matrix, P


@dataclass(frozen=True, slots=True)
class Placement:
    width: int
    height: int
    x: float = 0.0
    y: float = 0.0
    percent: float = 100.0

    def __post_init__(self):
        if not all(type(v) is int and 1 <= v <= 100000 for v in (self.width, self.height)):
            raise ValueError("字幕分辨率超出范围")
        if (
            not all(
                type(v) in (int, float) and math.isfinite(v) and abs(v) <= 100000
                for v in (self.x, self.y, self.percent)
            )
            or not 0.01 <= self.percent <= 10000
        ):
            raise ValueError("字幕缩放或位置无效")

    @classmethod
    def load(cls, data):
        if isinstance(data, dict):
            try:
                return cls(**data)
            except (ValueError, TypeError, OverflowError):
                return None
        return None

    def save(self):
        return asdict(self)

    @property
    def factor(self):
        return self.percent * 0.01

    @property
    def point(self):
        return P(self.x, self.y)

    def matrix(self, origin=P(), position=True):
        t = Matrix.fromTranslate(self.x, self.y) if position else Matrix()
        return t.scale(self.factor, self.factor).translate(-origin.x(), -origin.y())

    def transform(self, items, origin=P(), position=True, inverse=False):
        m = self.matrix(origin, position)
        ratio = self.factor
        if inverse:
            m = m.inverted()[0]
            ratio = 1 / ratio
        if m.isIdentity():
            return items
        return [replace(s, path=m.map(s.path), width=s.width * ratio) for s in items]
