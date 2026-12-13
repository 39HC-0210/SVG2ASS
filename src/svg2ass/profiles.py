"""Local, human-readable tracing recipes shared by the GUI and the CLI."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from .storage import read_text, save_text
from .trace_options import Options

FORMAT = "svg2ass-trace"
LIMIT = 32


def portable(options):
    # Pixel coordinates, region and connected component IDs are image-specific.
    return replace(options, connected=False, seed_x=-1.0, seed_y=-1.0)


def decode(data):
    if not isinstance(data, dict) or data.get("type") != FORMAT or data.get("version") != 1:
        raise ValueError("请选择由 SVG2ASS 导出的描摹方案 JSON")
    values = data.get("options")
    if not isinstance(values, dict) or "preset" not in values:
        raise ValueError("描摹方案中缺少参数")
    template = Options().save()
    for key, value in values.items():
        if key not in template:
            raise ValueError("描摹方案中有未知参数 " + str(key)[:32])
        t = type(template[key])
        if type(value) is not t and not (t is float and type(value) is int):
            raise ValueError("描摹参数类型错误 " + key)
    try:
        return portable(Options.load(values))
    except OverflowError as exc:
        raise ValueError("描摹方案中有无效数值") from exc


def encode(options):
    return {"type": FORMAT, "version": 1, "options": portable(options).save()}


def load_profile(path):
    try:
        return decode(json.loads(read_text(path, 65536)))
    except (RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("无法解析描摹方案 JSON") from exc


def save_profile(path, options):
    save_text(path, json.dumps(encode(options), ensure_ascii=False, allow_nan=False, indent=2) + "\n")


class Library:
    def __init__(self, path):
        self.path = Path(path) if path else None
        self.entries = {}
        self.read_error = False
        if self.path and self.path.exists():
            try:
                data = json.loads(read_text(self.path, 2**20))
                if not isinstance(data, dict) or len(data) > LIMIT:
                    raise ValueError("方案列表格式无效")
                self.entries = {self.name(key): decode(value) for key, value in data.items()}
            except (OSError, ValueError, RecursionError):
                self.read_error = True

    @staticmethod
    def name(text):
        name = " ".join(text.split())
        if not 1 <= len(name) <= 36:
            raise ValueError("请输入 1 至 36 个字符的方案名")
        return name

    def edit(self, name, options=None):
        name = self.name(name)
        entries = self.entries.copy()
        if options is None:
            entries.pop(name, None)
        else:
            entries[name] = portable(options)
        if len(entries) > LIMIT:
            raise ValueError("可收藏 32 个方案，请先移除不常用的方案")
        if self.path:
            if self.read_error:
                raise ValueError("本地方案文件无法读取，为保护数据已停止写入，可先导出当前方案。")
            data = {k: encode(opt) for k, opt in entries.items()}
            save_text(self.path, json.dumps(data, allow_nan=False, ensure_ascii=False, indent=2))
        self.entries = entries
