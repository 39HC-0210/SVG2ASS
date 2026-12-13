"""Noninteractive conversions via SVG2ASS-CLI.exe or python src/main.py --trace."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from . import VERSION, ass
from .budget import constrain
from .dialogs import export_file
from .geometry import Rect, union_rects
from .placement import Placement
from .storage import PROJECT, RASTER, imported_scene, save_project, save_text
from .trace import PRESETS, Options, pixels, preset, recommend, swatches, trace_image

SUFFIXES = {
    "ass": ".ass",
    "svg": ".svg",
    "txt": ".txt",
    "clip": ".clip.txt",
    "iclip": ".iclip.txt",
    "tags": ".tags.txt",
    "events": ".events.txt",
    "png": ".png",
    "pdf": ".pdf",
    "s2a": ".s2a",
}


def parser():
    p = argparse.ArgumentParser(
        prog="SVG2ASS-CLI", description="Offline bitmap, SVG and drawing-code conversion"
    )
    p.add_argument("--version", action="version", version="SVG2ASS " + VERSION)
    p.add_argument("input", nargs="+", type=Path, help="file(s) or input directory")
    p.add_argument("-o", "--out", type=Path, help="output directory (default: SVG2ASS-output beside input)")
    p.add_argument(
        "-f",
        "--formats",
        nargs="+",
        choices=SUFFIXES,
        default=["ass"],
        metavar="FORMAT",
        help=" ".join(SUFFIXES),
    )
    config = p.add_mutually_exclusive_group()
    config.add_argument(
        "--preset", choices=("auto", *PRESETS), help="raster trace preset (default: auto or saved setting)"
    )
    config.add_argument("--config", type=Path, help="tracing profile JSON exported by the GUI")
    p.add_argument(
        "--gradient-steps", type=int, default=24, metavar="N", help="2 to 96 bands for SVG gradients"
    )
    p.add_argument("--target", help="target colour: #rrggbb or auto")
    p.add_argument("--ink", help="monochrome ink: #rrggbb")
    p.add_argument("--mode", choices=("spline", "polygon", "pixel"))
    p.add_argument("--ignore", choices=("none", "white", "edge", "key"))
    p.add_argument("--faces", type=int, help="maximum independent objects, 0 for unlimited")
    p.add_argument("--nodes", type=int, help="maximum anchors, 0 for unlimited")
    p.add_argument("--region", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
    for key in (
        "detail",
        "smoothness",
        "deburr",
        "corners",
        "noise",
        "colors",
        "threshold",
        "tolerance",
        "resolution",
        "alpha",
    ):
        p.add_argument("--" + key, type=int)
    for key in (
        "stack",
        "restore",
        "invert",
        "holes",
        "straighten",
        "detect-outline",
        "variable-outline",
        "protect-corners",
        "isolate",
    ):
        p.add_argument("--" + key, action=argparse.BooleanOptionalAction)
    p.add_argument(
        "--p", type=int, choices=range(1, 9), help="ASS precision (default: 4 for events, 1 for paths)"
    )
    p.add_argument("--start", help="start time H:MM:SS.cc (default: saved or 0:00:00.00)")
    p.add_argument("--end", help="end time H:MM:SS.cc (default: saved or 0:00:05.00)")
    p.add_argument("--style", help="ASS style name (default: saved or SVG2ASS)")
    p.add_argument("--layer", type=int, help="ASS layer (default: saved or 0)")
    p.add_argument("--matrix", choices=("None", "TV.709", "TV.601", "PC.709", "PC.601"), default="None")
    p.add_argument("--playres", type=int, nargs=2, metavar=("W", "H"), help="target ASS script resolution")
    p.add_argument(
        "--offset", type=float, nargs=2, metavar=("X", "Y"), help="absolute ASS position in script pixels"
    )
    p.add_argument("--scale-percent", type=float, metavar="PCT", help="uniform output size in percent")
    p.add_argument(
        "--compact",
        action=argparse.BooleanOptionalAction,
        help="merge adjacent non-overlapping same-colour events",
    )
    p.add_argument("--ignore-placement", action="store_true", help="ignore project output placement")
    p.add_argument("--tight", action="store_true", help="use content bounds, normalize origin")
    p.add_argument("--retrace", action="store_true", help="trace embedded reference instead of saved objects")
    p.add_argument("--overwrite", action="store_true", help="replace existing outputs, never the input")
    p.add_argument("--report", type=Path, help="save a JSON conversion report")
    return p


def options(args, stored, scene):
    if args.config:
        from .profiles import load_profile

        stored = load_profile(args.config)
    opt = stored or preset("six")
    if args.preset and args.preset != "auto":
        opt = preset(args.preset, opt)
    elif scene.bitmap is not None and (not stored or args.preset == "auto"):
        im = scene.bitmap
        if max(im.width(), im.height()) > 768:
            from PySide6.QtCore import Qt

            im = im.scaled(768, 768, Qt.AspectRatioMode.KeepAspectRatio)
        opt = recommend(pixels(im))
    settings = opt.save()
    for k in settings:
        v = getattr(args, k, None)
        if v is not None and k != "preset":
            settings[k] = v
    if args.faces is not None:
        settings["face_limit"] = args.faces
    if args.nodes is not None:
        settings["node_limit"] = args.nodes
    if (args.target == "auto" or (args.target is None and not stored)) and scene.bitmap is not None:
        im = scene.bitmap
        if max(im.width(), im.height()) > 768:
            from PySide6.QtCore import Qt

            im = im.scaled(768, 768, Qt.AspectRatioMode.KeepAspectRatio)
        settings["target"] = swatches(pixels(im))[0]
    elif args.target == "auto":
        settings["target"] = opt.target
    for c in ("ink", "target"):
        settings[c] = "#" + settings[c].strip().lstrip("#").lower()
    return Options.load(settings)


def convert(source, args):
    t = perf_counter()
    output_dir = args.out or source.parent / "SVG2ASS-output"
    dest = {k: output_dir / (source.stem + SUFFIXES[k]) for k in args.formats}
    for path in dest.values():
        if path.resolve() == source.resolve():
            raise ValueError("输出与输入为同一文件，已阻止覆盖")
        if path.exists() and not args.overwrite:
            raise FileExistsError(str(path) + " 已存在，请修改输出目录或使用 --overwrite")
    if not 2 <= args.gradient_steps <= 96:
        raise ValueError("渐变色阶须在 2 到 96 之间")
    scene, stored, extra, warnings = imported_scene(source, gradient_steps=args.gradient_steps)
    cfg = options(args, stored, scene)
    region = tuple(args.region) if args.region else scene.region
    if scene.bitmap is not None and (not scene.shapes or args.retrace):
        items, stats = trace_image(scene.bitmap, cfg, region)
        stats["preset"] = cfg.preset
        items = [replace(s, group="trace", name=f"{s.name} {i + 1}") for i, s in enumerate(items)]
        scene = replace(
            scene,
            shapes=tuple(items),
            last_trace="trace",
            show_bitmap=False,
            region=region,
            paper=scene.preview_paper(items),
        )
    else:
        items = [s for s in scene.shapes if s.visible and s.opacity > 0]
        items, stats = constrain(items, args.faces or 0, args.nodes or 0)
        scene = replace(scene, shapes=tuple(items))
    if not items:
        raise ValueError("没有可见内容")
    extra = extra if isinstance(extra, dict) else {}
    a, b, style, layer = extra.get("timing", [0, 500, "SVG2ASS", 0])
    if args.start is not None:
        a = ass.parse_time(args.start)
    if args.end is not None:
        b = ass.parse_time(args.end)
    if args.style is not None:
        style = args.style
    if args.layer is not None:
        layer = args.layer
    compact = bool(extra.get("compact", True)) if args.compact is None else args.compact
    ass.events([], 1, a, b, style, layer)
    placement = None if args.ignore_placement else Placement.load(extra.get("placement"))
    relative = args.tight or (not args.ignore_placement and extra.get("relative", False))
    if args.playres or args.offset or args.scale_percent is not None:
        init = placement or Placement(scene.width, scene.height)
        placement = Placement(
            *(args.playres or (init.width, init.height)),
            *(args.offset or (init.x, init.y)),
            args.scale_percent if args.scale_percent is not None else init.percent,
        )
    rect = Rect(union_rects(s.extents() for s in items).toAlignedRect()) if args.tight else scene.artboard()
    ass_rect = Rect(rect)
    if relative and not args.tight:
        ass_rect.moveTopLeft(union_rects(s.extents() for s in items).topLeft())
    output_dir.mkdir(parents=True, exist_ok=True)
    selected_level = args.p or extra.get("output_level")
    if type(selected_level) is not int or not 1 <= selected_level <= 8:
        selected_level = None
    for kind, target in dest.items():
        level = selected_level or (1 if kind in ("txt", "clip", "iclip") else 4)
        if kind == "s2a":
            save_project(
                target,
                scene,
                cfg,
                {
                    "timing": [a, b, style, layer],
                    "compact": compact,
                    "placement": placement.save() if placement else None,
                    "relative": bool(relative),
                    "output_level": selected_level,
                    "output_format": extra.get("output_format", "auto"),
                },
            )
        elif kind == "tags":
            save_text(target, "\r\n".join(ass.tags(items, level, ass_rect.topLeft(), compact, placement)))
        elif kind == "events":
            save_text(
                target, ass.events(items, level, a, b, style, layer, ass_rect.topLeft(), compact, placement)
            )
        elif kind in ("clip", "iclip"):
            save_text(target, ass.as_clip(items, level, kind == "iclip", ass_rect.topLeft(), placement))
        else:
            export_file(
                target,
                kind,
                items,
                ass_rect if kind in ("txt", "ass") else rect,
                level=level,
                start=a,
                end=b,
                style=style,
                layer=layer,
                compact=compact,
                placement=placement,
                matrix=args.matrix,
            )
    return dict(
        source=str(source),
        outputs={k: str(v) for k, v in dest.items()},
        stats=stats,
        elapsed=round(perf_counter() - t, 4),
        warnings=warnings,
        ok=True,
    )


def cli(argv=None):
    from PySide6.QtCore import QCoreApplication

    _app = QCoreApplication.instance() or QCoreApplication(["SVG2ASS-CLI"])
    args = parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    files = []
    extensions = set(RASTER) | {".svg", ".ass", ".ssa", ".txt", PROJECT}
    for item in args.input:
        if item.is_dir():
            files.extend(sorted(f for f in item.iterdir() if f.is_file() and f.suffix.lower() in extensions))
        else:
            files.append(item)
    if not files:
        parser().error("No matching input files")
    protected = {p.resolve() for p in files}
    if args.config:
        protected.add(args.config.resolve())
    if args.report and (args.report.resolve() in protected or args.report.exists() and not args.overwrite):
        parser().error("Report path is an input or already exists")
    results, claimed = [], set()
    for source in files:
        try:
            folder = args.out or source.parent / "SVG2ASS-output"
            requested = {(folder / (source.stem + SUFFIXES[k])).resolve() for k in args.formats}
            if requested & (protected | claimed) or args.report and args.report.resolve() in requested:
                raise ValueError("批次中的目标文件重名或与输入冲突，请分开输出")
            claimed.update(requested)
            record = convert(source, args)
        except (Exception, BaseException) as e:
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            record = dict(source=str(source), error=str(e), ok=False)
        results.append(record)
        if sys.stdout is not None:
            print(json.dumps(record, ensure_ascii=False), flush=True)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        save_text(args.report, json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(x["ok"] for x in results) else 1
