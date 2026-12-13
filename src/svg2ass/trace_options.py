"""Small, dependency-free tracing settings shared by the editor and workers."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields, replace


@dataclass(frozen=True, slots=True)
class Options:
    preset: str = "spot"
    mode: str = "spline"
    detail: int = 75
    corners: int = 57
    noise: int = 4
    colors: int = 6
    threshold: int = 136
    tolerance: int = 43
    target: str = "#e34e33"
    ink: str = "#151a22"
    ignore: str = "none"
    stack: bool = True
    invert: bool = False
    straighten: bool = True
    holes: bool = True
    restore: bool = False
    detect_outline: bool = False
    variable_outline: bool = False
    isolate: bool = False
    connected: bool = False
    seed_x: float = -1.0
    seed_y: float = -1.0
    resolution: int = 2048
    thickness: float = 0.0
    alpha: int = 100
    face_limit: int = 0
    node_limit: int = 0
    smoothness: int = 42
    deburr: int = 0
    protect_corners: bool = True

    def save(self):
        return asdict(self)

    @classmethod
    def load(cls, data):
        defaults = cls()
        kw = {}
        for entry in fields(cls):
            d = getattr(defaults, entry.name)
            value = data.get(entry.name, d)
            if type(d) in (int, float) and type(value) in (int, float):
                if not -55_000_000 <= value <= 55_000_000:
                    raise ValueError("无效描摹数值 " + entry.name)
                kw[entry.name] = type(d)(value)
            elif type(d) is type(value):
                kw[entry.name] = value
        # Legacy project files keep their original tracing geometry.
        if "smoothness" not in data and "preset" in data:
            kw["smoothness"] = 0
        cfg = cls(**kw)
        if cfg.preset not in PRESETS or cfg.mode not in ("spline", "polygon", "pixel"):
            raise ValueError("未知描摹预设")
        if cfg.ignore not in ("none", "white", "edge", "key"):
            raise ValueError("未知去底方式")
        for s in (cfg.target, cfg.ink):
            if not re.fullmatch("#[0-9a-fA-F]{6}", s):
                raise ValueError("取色格式无效")
        for key, (low, high) in RANGES.items():
            if not low <= getattr(cfg, key) <= high:
                raise ValueError("描摹参数超出范围 " + key)
        return cfg


RANGES = {
    "colors": (2, 128),
    "detail": (1, 100),
    "corners": (0, 100),
    "smoothness": (0, 100),
    "deburr": (0, 100),
    "noise": (0, 200),
    "threshold": (1, 254),
    "tolerance": (1, 100),
    "resolution": (128, 6000),
    "thickness": (0, 200),
    "alpha": (1, 255),
    "face_limit": (0, 30000),
    "node_limit": (0, 1500000),
}
# Values are starting points. A preset never prevents a manual override.
PRESETS = {
    "spot": ("单色提取", "吸取目标颜色，保留同色区域与内部镂空。", dict(detail=76, corners=48)),
    "sign": (
        "字幕底板",
        "提取标牌色块，修直长边并填平矩形底板内的字孔。",
        dict(detail=74, corners=46, restore=True, noise=8, detect_outline=True, isolate=True),
    ),
    "mono": (
        "黑白标志",
        "用亮度阈值分离黑白图形，适合印章和图标。",
        dict(detail=79, corners=60, noise=3, threshold=142),
    ),
    "ink": (
        "手绘线稿",
        "按局部亮度消除纸张阴影，提取墨迹的外轮廓。",
        dict(detail=87, corners=54, noise=2, threshold=157, straighten=False),
    ),
    "silhouette": (
        "剪影",
        "优先读取透明通道，实底图按边缘底色提取。",
        dict(detail=73, corners=44, noise=12, tolerance=18, holes=False, straighten=False),
    ),
    "center": (
        "中心线",
        "把笔画还原成可改线宽的开放路径，适合干净的线图。",
        dict(detail=75, corners=43, noise=4, threshold=150, straighten=False, resolution=1536),
    ),
    "anime": (
        "动漫插画",
        "优先保留线稿与高光，合并杂色，共用相邻色块的边界。适合低清头像与赛璐璐插画。",
        dict(
            colors=18,
            tolerance=5,
            detail=80,
            corners=56,
            noise=8,
            smoothness=50,
            deburr=65,
            resolution=1600,
            straighten=False,
        ),
    ),
    "logo": (
        "原色图标",
        "寻找稳定的平涂色，分解抗锯齿边缘并拟合曲线。适合图标和多色标志。",
        dict(colors=20, detail=74, corners=53, noise=6, resolution=1600),
    ),
    "three": ("三色海报", "用三个主色概括光影和大形。", dict(colors=3, detail=52, corners=42, noise=32)),
    "six": ("六色插画", "有限色调，适合平涂插画和图标。", dict(colors=6, detail=68, corners=59, noise=12)),
    "sixteen": ("十六色插画", "保留中间色阶和较小的装饰。", dict(colors=16, detail=76, corners=52, noise=8)),
    "gray": (
        "灰度层次",
        "按亮度分级，转换成可分层的灰阶色块。",
        dict(colors=8, detail=70, corners=45, noise=10),
    ),
    "poster": (
        "低保真照片",
        "简化色块与纹理，适合海报化处理。",
        dict(colors=24, detail=49, corners=33, noise=36, resolution=1600),
    ),
    "photo": (
        "高保真照片",
        "保留更多颜色与细节，复杂图片会产生大量路径。",
        dict(colors=96, detail=90, corners=49, noise=6, resolution=2400),
    ),
    "pixel": (
        "像素画",
        "按像素边界还原硬边，无平滑。适合小尺寸原图。",
        dict(colors=48, detail=100, corners=100, noise=0, mode="pixel", resolution=1024),
    ),
}
SPOT = ("spot", "sign")
SINGLE = SPOT + ("mono", "ink", "silhouette", "center")


def preset(key, previous=None):
    cfg = Options(preset=key, **PRESETS[key][2])
    if previous is not None:
        cfg = replace(
            cfg,
            target=previous.target,
            ink=previous.ink,
            seed_x=previous.seed_x,
            seed_y=previous.seed_y,
            face_limit=previous.face_limit,
            node_limit=previous.node_limit,
        )
    return cfg
