"""Hybrid bitmap tracer for masks, linework, shared paint edges and photo stacks."""

from __future__ import annotations

import math
import time
from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from .fit import smooth_samples, trace_field
from .geometry import Matrix, P, Shape, from_polyline
from .svg import read_svg
from .trace_options import PRESETS as PRESETS
from .trace_options import RANGES as RANGES
from .trace_options import SINGLE as SINGLE
from .trace_options import SPOT as SPOT
from .trace_options import Options as Options
from .trace_options import preset as preset


def pixels(image):
    """Return a detached RGBA buffer. Respect Qt's per-scanline padding."""
    q = image.convertToFormat(QImage.Format.Format_RGBA8888)
    rows = np.frombuffer(q.constBits(), np.uint8).reshape(q.height(), q.bytesPerLine())
    return rows[:, : 4 * q.width()].reshape(q.height(), q.width(), 4).copy()


def rgb(hexvalue):
    return np.array(list(bytes.fromhex(hexvalue[1:])), dtype=np.float32)


def hexcolor(triplet):
    return "#" + np.clip(np.rint(triplet), 0, 255).astype(np.uint8).tobytes().hex()


def edge_color(rgba):
    band = max(1, min(rgba.shape[:2]) // 50)
    edge = np.concatenate(
        [p.reshape(-1, 4) for p in (rgba[:band], rgba[-band:], rgba[:, :band], rgba[:, -band:])]
    )
    edge = edge[edge[:, 3] > 127, :3]
    if not len(edge):
        return np.array([255.0, 255.0, 255.0], np.float32)
    return np.median(edge, axis=0).astype(np.float32)


def inspect_source(image, options=None):
    """Sample once per opened bitmap. Safe to run on an image-loading thread."""
    longest = max(image.width(), image.height())
    small = image if longest <= 768 else image.scaled(768, 768, Qt.AspectRatioMode.KeepAspectRatio)
    sample = pixels(small)
    palette = swatches(sample)
    return options or recommend(sample, palette), palette


def swatches(rgba, limit=8):
    """Frequent stable colours weighted by chroma and border contrast."""
    stride = max(1, int(math.sqrt(rgba.shape[0] * rgba.shape[1] / 120000)))
    sample = rgba[::stride, ::stride].reshape(-1, 4)
    opaque = sample[:, 3] > 128
    sample = (sample[:, :3] if opaque.all() else sample[opaque, :3]).astype(np.int32)
    if not len(sample):
        return ["#202020"]
    quant = sample >> 4
    code = quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2]
    counts = np.bincount(code, minlength=4096)
    ids = counts.argsort()[::-1][:96]
    ids = ids[counts[ids] > 0]
    means = np.column_stack(
        [np.bincount(code, weights=sample[:, k], minlength=4096)[ids] / counts[ids] for k in range(3)]
    )
    chroma = np.ptp(means, axis=1) / 255.0
    contrast = np.max(np.abs(means - edge_color(rgba)), axis=1) / 255.0
    score = np.sqrt(counts[ids]) * (0.28 + chroma * 2.45) * (0.19 + contrast)
    chosen = []
    for idx in score.argsort()[::-1]:
        c = means[idx]
        if any(np.linalg.norm(c - q) < 39 for q in chosen):
            continue
        chosen.append(c)
        if len(chosen) == limit:
            break
    return [hexcolor(c) for c in chosen]


def recommend(rgba, palette=None):
    """Return an editable starting point based on flatness and ink dominance."""
    palette = palette or swatches(rgba)
    target = palette[0] if palette else "#151a22"
    valid = rgba[:, :, 3] > 110
    x = rgba[:, :, :3].astype(np.int16)
    tiny = max(rgba.shape[:2]) <= 192

    def start(key):
        opt = preset(key)
        if not tiny or key == "anime":
            return opt
        return replace(opt, smoothness=62, noise=min(opt.noise, 2))

    if not valid.any():
        return replace(start("silhouette"), target=target)
    # The channel count is fixed. Pairwise ufuncs avoid strided reductions
    # across hundreds of thousands of three-element rows.
    r, g, b = (x[:, :, i] for i in range(3))
    high = np.maximum(np.maximum(r, g), b)
    spread = high - np.minimum(np.minimum(r, g), b)
    color = x.reshape(-1, 3) if valid.all() else x[valid]
    if min(x.shape[:2]) > 2:

        def flat_channel(v):
            return (np.abs(v[1:, 1:] - v[:-1, :-1]) < 5) & (np.abs(v[1:, :-1] - v[:-1, 1:]) < 5)

        flat = flat_channel(r) & flat_channel(g) & flat_channel(b)
        steady = float(np.mean(flat[valid[1:, 1:]])) if np.any(valid[1:, 1:]) else 1.0
    else:
        steady = 1.0
    if np.count_nonzero((spread > 26) & valid) < max(3, valid.sum() * 0.005):
        if valid.mean() < 0.96 and np.ptp(color.astype(np.int32)) < 35:
            key = "silhouette"
            return replace(start(key), ink=target, target=target)
        key = "mono" if steady > 0.64 else "gray"
    elif max(x.shape[:2]) <= 48 and len(np.unique(color, axis=0)) <= 64:
        # A small, flat icon often needs smooth curves. Pixel-art mode is still explicit.
        key = "logo"
    else:
        accent = (spread > 125) & (high > 145) & valid
        c = color.astype(np.int32)
        hist = np.bincount(((c[:, 0] >> 3) << 10) | ((c[:, 1] >> 3) << 5) | (c[:, 2] >> 3))
        dense = np.sort(hist)[-32:].sum() / len(c)
        key = "logo" if steady > 0.74 and dense > 0.83 else ("poster" if dense < 0.72 else "six")
        # Detailed drawings have substantial runs of flat colour as well as
        # repeated ink transitions. A single colourful accessory should not
        # turn a whole character into a one-colour extraction.
        if 0.31 < steady < 0.9 and dense > 0.45 and min(x.shape[:2]) >= 64 and len(palette) >= 5:
            occupied = np.count_nonzero(hist > len(c) * 0.001)
            strong = (np.abs(high[1:] - high[:-1]) > 32) & valid[1:] & valid[:-1]
            if occupied >= 20 and np.count_nonzero(strong) > 0.009 * len(c):
                key = "anime"
        if accent.sum() >= max(4, valid.sum() * 0.01):
            ratio = float((np.abs(x[accent] - rgb(target)).max(1) < 100).mean())
            if ratio > 0.74:
                cfg = replace(preset("sign"), target=target)
                field = mask_for(rgba, cfg)
                if detect_border(rgba, field):
                    key = "sign"
                elif key != "anime" and steady < 0.76 and field.mean() < 0.34 and ratio > 0.92:
                    key = "spot"
    return replace(start(key), target=target)


def _distance(a, ref):
    # Use max-channel error to separate pale antialiasing from saturated fills.
    r, g, b = (np.abs(a[:, :, i].astype(np.float32) - ref[i]) for i in range(3))
    return np.maximum(np.maximum(r, g), b) * 0.78 + ((r + g + b) / 3.0) * 0.22


def _gray(rgba):
    a = rgba[:, :, :3].astype(np.float32)
    return a[:, :, 0] * 0.2126 + a[:, :, 1] * 0.7152 + a[:, :, 2] * 0.0722


def _mean(a, radius):
    stride = 2 * radius + 1
    x = np.pad(a, radius, mode="edge")
    s = np.pad(x, ((1, 0), (1, 0))).cumsum(0, dtype=np.float64).cumsum(1)
    return (
        (s[stride:, stride:] - s[:-stride, stride:] - s[stride:, :-stride] + s[:-stride, :-stride])
        / (stride**2)
    ).astype(np.float32)


def mask_for(rgba, cfg):
    src = rgba[:, :, :3]
    alpha = rgba[:, :, 3].astype(np.float32) / 255
    tol = cfg.tolerance * 2.55
    if cfg.preset in SPOT:
        distance = _distance(src, rgb(cfg.target))
        if cfg.isolate:
            # A sign is usually flat paint. Keep weak antialiasing samples near
            # the confident colour, rejecting unrelated, low-chroma scenery.
            # Two one-dimensional dilations avoid a per-pixel 7x7 window.
            core = (distance < tol * 0.52) & (alpha >= 0.5)
            if core.any():
                for axis in (0, 1):
                    field = core.swapaxes(0, axis)
                    near = field.copy()
                    for k in (1, 2, 3):
                        near[k:] |= field[:-k]
                        near[:-k] |= field[k:]
                    core = near.swapaxes(0, axis)
                distance[~core] = 512.0
        signal = 0.5 + (tol - distance) / max(22.0, min(240.0, tol * 1.75))
        if cfg.invert:
            signal = 1.0 - signal
    elif cfg.preset == "silhouette":
        if np.count_nonzero(alpha < 0.5) > rgba.shape[0] * rgba.shape[1] * 0.002:
            signal = 0.5 + (alpha * 255 - cfg.alpha) / 220.0
            alpha = 1.0
        else:
            signal = 0.5 + (_distance(src, edge_color(rgba)) - tol) / max(22.0, tol * 1.5)
        if cfg.invert:
            signal = 1.0 - signal
    else:
        gray = _gray(rgba)
        if cfg.invert:
            gray = 255.0 - gray
        if cfg.preset == "ink":
            mean = _mean(gray, max(5, min(55, int(min(gray.shape) * 0.037))))
            level = np.maximum(mean - (255 - cfg.threshold) * 0.29, cfg.threshold * 0.45)
            signal = 0.5 + (level - gray) / 105.0
        else:
            signal = 0.5 + (cfg.threshold - gray) / 195.0
    return np.clip(np.minimum(signal, alpha), 0.0, 1.0)


def skeleton(mask, max_passes=160):
    """Zhang–Suen thinning, with precomputed 8-neighbour decisions."""
    h, w = mask.shape
    m = np.pad(mask.astype(np.uint8), 1)
    table = np.arange(256)
    neighbours = [(table >> k) & 1 for k in range(8)]
    top, _, right, _, bottom, _, left, _ = neighbours
    count = sum(neighbours)
    trans = sum((neighbours[k - 1] == 0) & (neighbours[k] == 1) for k in range(8))
    base = (count >= 2) & (count <= 6) & (trans == 1)
    delete = (
        base & (top * right * bottom == 0) & (right * bottom * left == 0),
        base & (top * right * left == 0) & (top * bottom * left == 0),
    )
    for _ in range(max_passes):
        changed = False
        for lut in delete:
            state = (
                m[:-2, 1:-1]
                | (m[:-2, 2:] << 1)
                | (m[1:-1, 2:] << 2)
                | (m[2:, 2:] << 3)
                | (m[2:, 1:-1] << 4)
                | (m[2:, :-2] << 5)
                | (m[1:-1, :-2] << 6)
                | (m[:-2, :-2] << 7)
            )
            drop = lut[state] & (m[1:-1, 1:-1] != 0)
            if drop.any():
                m[1:-1, 1:-1][drop] = 0
                changed = True
        if not changed:
            break
    return m[1:-1, 1:-1].astype(bool)


def centerlines(mask, cfg):
    if mask.mean() > 0.48:
        raise ValueError("中心线适合稀疏笔画。请调整阈值、反相或框选更小的线稿区域。")
    graph = np.pad(skeleton(mask), 1)
    stride = graph.shape[1]
    active = np.flatnonzero(graph)
    if len(active) > 220000:
        raise ValueError("笔画过密，请改用手绘线稿或降低分辨率")
    flat = graph.ravel()
    dirs = (1, -1, stride, -stride)

    def near(i):
        for d in dirs:
            if flat[i + d]:
                yield i + d
        for dx in (-1, 1):
            for dy in (-stride, stride):
                if flat[i + dx + dy] and not (flat[i + dx] or flat[i + dy]):
                    yield i + dx + dy

    edges = {int(i): list(near(int(i))) for i in active}
    done = set()

    def pair(a, b):
        return (min(a, b), max(a, b))

    width = cfg.thickness or max(1.0, min(80.0, float(mask.sum()) / max(1, len(active)) * 0.92))
    out = []
    for i in sorted(edges, key=lambda v: len(edges[v]) == 2):
        for v in edges[i]:
            if pair(i, v) in done:
                continue
            chain = [i]
            a, b = i, v
            while pair(a, b) not in done:
                done.add(pair(a, b))
                chain.append(b)
                if len(edges[b]) != 2 or b == i:
                    break
                a, b = b, next(x for x in edges[b] if x != a)
            if len(chain) < max(2, math.sqrt(cfg.noise)):
                continue
            pts = [P(k % stride - 0.5, k // stride - 0.5) for k in chain]
            smooth = 0 if cfg.mode != "spline" else 0.93
            if smooth and cfg.deburr and len(pts) >= 8:
                from .contour_fit import curve

                closed = chain[0] == chain[-1]
                path = curve(
                    np.asarray([(p.x(), p.y()) for p in (pts[:-1] if closed else pts)]),
                    cfg.deburr,
                    cfg.protect_corners,
                    cfg.corners,
                    cfg.smoothness,
                    0.19 + (100 - cfg.detail) * 0.012,
                    closed,
                    min(6.0, max(1.0, max(mask.shape) / 320, width / 8)),
                )
                if not path.isEmpty():
                    out.append(Shape(path, None, cfg.ink, width, name="中心线"))
                continue
            if smooth and cfg.smoothness and len(pts) >= 9:
                closed = chain[0] == chain[-1]
                data = np.asarray([(p.x(), p.y()) for p in (pts[:-1] if closed else pts)])
                pts = [P(*xy) for xy in smooth_samples(data, cfg.smoothness, closed=closed)]
                if closed:
                    pts.append(pts[0])
            path = from_polyline(
                pts,
                max(0.32, (104 - cfg.detail) * 0.027),
                smooth,
                chain[0] == chain[-1],
                98 - cfg.corners * 0.7,
            )
            if not path.isEmpty():
                out.append(Shape(path, None, cfg.ink, width, name="中心线"))
    return out


def _vtrace(rgba, cfg, mono_fill=None):
    import vtracer

    h, w = rgba.shape[:2]
    if not np.any(rgba[:, :, 3]):
        return []
    # Padding isolates edge-touching transparent shapes and 1 px artwork.
    pad = 2
    rgba = np.pad(rgba, ((pad, pad), (pad, pad), (0, 0)), constant_values=0)
    pixel = cfg.mode == "pixel"
    speck = max(0, round(math.sqrt(cfg.noise)))
    opts = dict(
        mode=cfg.mode,
        hierarchical="stacked" if cfg.stack else "cutout",
        filter_speckle=speck,
        color_precision=8 if pixel else min(8, max(4, 3 + round(cfg.detail * 0.05))),
        layer_difference=1 if pixel else max(3, round(32 - cfg.detail * 0.295)),
        corner_threshold=max(10, round(112 - cfg.corners * 0.93)),
        length_threshold=max(2.2, 6.0 - cfg.detail * 0.037),
        splice_threshold=45,
        path_precision=3,
        optimize=1,
        max_iterations=10,
    )
    # Pre-quantize every multi-colour mode. Letting a local neighbour merge
    # choose colour regions can collapse an entire smooth gradient to one ink.
    opts["color_precision"] = 8
    opts["layer_difference"] = 1
    if not mono_fill:
        flat = rgba[rgba[:, :, 3] > 0, :3].astype(np.uint32)
        keys = np.unique((flat[:, 0] << 16) | (flat[:, 1] << 8) | flat[:, 2])
        if len(keys):
            opts["palette"] = [f"#{int(k):06x}" for k in keys]
        del flat, keys
    if not pixel and cfg.detail < 95:
        opts["simplify"] = max(0.1, (100 - cfg.detail) * 0.014)
    if cfg.mode == "spline" and cfg.smoothness:
        amount = cfg.smoothness / 100.0
        opts["corner_threshold"] = min(112, opts["corner_threshold"] + round(amount * 18))
        opts["splice_threshold"] += round(amount * 25)
        opts["length_threshold"] += 1.8 * amount
        opts["simplify"] = max(opts.get("simplify", 0), 0.12 + 0.65 * amount)
    engine = vtracer.Config(**opts)
    text = engine.convert_pixels(rgba.tobytes(), w + 2 * pad, h + 2 * pad)
    _, _, items, _ = read_svg(text, trusted=True)
    return [replace(s, path=s.path.translated(-pad, -pad), fill=mono_fill or s.fill) for s in items]


def _background(a, cfg):
    background = None
    if cfg.ignore != "none":
        background = {
            "white": np.array([255.0, 255.0, 255.0], np.float32),
            "edge": edge_color(a),
            "key": rgb(cfg.target),
        }[cfg.ignore]
    return background


def _use_mesh(cfg):
    return cfg.mode == "spline" and cfg.preset not in SINGLE and (cfg.preset == "anime" or cfg.deburr > 0)


def _mesh_colour(a, cfg, progress, cache):
    from .ink_mesh import build, draw
    from .ink_regions import separate

    # Only the reusable worker owns a cache, capped at one source and one
    # segmentation. The parent clears it on every new input or crop.
    key = (a.shape, cfg.preset, cfg.alpha, cfg.colors, cfg.noise, cfg.ignore, cfg.tolerance, cfg.target)
    if cache.get("split") != key:
        for keyname in ("mesh", "model", "split", "full", "drawing", "reduced"):
            cache.pop(keyname, None)
        progress(24, "分析平涂色与边缘混色")
        regions = separate(a, cfg, _background(a, cfg))
        progress(47, "连接相邻色块的公共边界")
        mesh = build(regions)
        cache.update(split=key, mesh=mesh, model=regions)
    progress(60, "保护尖角并拟合贝塞尔曲线")
    drawing = (cfg.stack, cfg.detail, cfg.smoothness, cfg.deburr, cfg.protect_corners, cfg.corners, cfg.invert)
    if cache.get("drawing") != drawing:
        cache["full"] = draw(cache["mesh"], cache["model"], cfg)
        cache["drawing"] = drawing
    return list(cache["full"])


def _colour(rgba, cfg):
    a = rgba.copy()
    background = _background(a, cfg)
    if cfg.preset == "logo" and cfg.colors <= 32 and cfg.mode != "pixel":
        from .flats import trace_flats

        result = trace_flats(a, cfg, background)
        if result is not None:
            return result
    if background is not None:
        err = _distance(a[:, :, :3], background)
        a[err <= cfg.tolerance * 2.55, 3] = 0
    if cfg.preset == "gray":
        gray = np.rint(_gray(a))
        levels = cfg.colors - 1
        val = np.rint(np.rint(gray * levels / 255.0) * 255.0 / levels).astype(np.uint8)
        a[:, :, :3] = val[:, :, None]
    if cfg.invert:
        a[:, :, :3] = 255 - a[:, :, :3]
    a[a[:, :, 3] < cfg.alpha] = 0
    a[a[:, :, 3] >= cfg.alpha, 3] = 255
    if cfg.mode == "pixel" and a.shape[0] * a.shape[1] > 1_000_000:
        raise ValueError("像素模式请使用 100 万像素以内的素材或降低分辨率")
    if cfg.preset != "gray":
        from .palette import reduce_colors

        reduce_colors(a, cfg.colors, exact=cfg.preset == "pixel")
    items = _vtrace(a, cfg)
    return items


def trace_array(a, cfg: Options, progress=lambda v, s: None, *, _state=None):
    if a.ndim != 3 or a.shape[2] != 4 or a.dtype != np.uint8:
        raise ValueError("需要 RGBA8 图像")
    progress(15, "分析颜色与透明度")
    if _use_mesh(cfg):
        items = _mesh_colour(a, cfg, progress, {} if _state is None else _state)
    elif cfg.preset not in SINGLE:
        progress(33, "聚类与分层描摹")
        items = _colour(a, cfg)
    else:
        field = mask_for(a, cfg)
        color = cfg.target if cfg.preset in SPOT else cfg.ink
        progress(35, "定位轮廓与孔洞")
        if cfg.preset == "center":
            items = centerlines(field >= 0.5, cfg)
        elif cfg.mode == "pixel":
            if cfg.connected and cfg.preset in SPOT and (cfg.seed_x < 0 or cfg.seed_y < 0):
                raise ValueError("请用吸管在描摹区域内选择一个起点")
            src = np.zeros_like(a)
            src[field >= 0.5] = [*map(int, rgb(color)), 255]
            items = _vtrace(src, cfg, mono_fill=color)
            if cfg.connected and cfg.preset in SPOT and cfg.seed_x >= 0:
                items = [item for item in items if item.path.contains(P(cfg.seed_x, cfg.seed_y))]
        else:
            seed = None
            if cfg.preset in SPOT and cfg.connected:
                if cfg.seed_x < 0 or cfg.seed_y < 0:
                    raise ValueError("请用吸管在描摹区域内选择一个起点")
                seed = (cfg.seed_x, cfg.seed_y)
            items = trace_field(
                field,
                color,
                cfg.noise,
                0.13 + (100 - cfg.detail) * 0.021,
                102 - cfg.corners * 0.8,
                cfg.mode,
                cfg.straighten,
                cfg.holes,
                PRESETS[cfg.preset][0],
                seed,
                cfg.restore,
                cfg.smoothness,
                cfg.deburr,
                cfg.protect_corners,
            )
        if cfg.preset in SPOT and cfg.detect_outline and not cfg.invert:
            from .edges import border_model

            progress(73, "测量外轮廓描边")
            model = border_model(a, field, items, detect_border(a, field), cfg.variable_outline)
            if model:
                edge, widths = model
                items = [replace(s, stroke=edge, width=width, outside=True) for s, width in zip(items, widths)]
    progress(85, "构建可编辑路径")
    if len(items) > 30000 or sum(s.path.elementCount() for s in items) > 1_500_000:
        raise ValueError("生成的路径过多，请增大忽略面积、缩小区域或降低精度")
    if not items:
        raise ValueError("没有匹配到图形，请调整容差、阈值、去底或忽略面积")
    return items


def _fit_colour_budget(items, source, cfg, ox, oy, w, h, progress):
    """Select a reduction by comparing rasterized candidates to the full trace.

    The reference is the vector artwork, so that colour removal, inversion
    and posterization are respected. Avoid repeat fits on large photo scenes.
    """
    from .budget import constrain, counts, raster_error

    faces, nodes = cfg.face_limit, cfg.node_limit
    smooth = cfg.mode == "spline"
    start_faces, start_nodes, _ = counts(items)
    fr = start_faces / faces if faces else 1.0
    nr = start_nodes / nodes if nodes else 1.0
    pressure = max(fr, nr)
    if pressure <= 1:
        return *constrain(items, faces, nodes, smooth), source

    # Flat icons often have many small adjoining shapes and just a few
    # expensive outlines. Reducing the palette too early loses the inlays.
    choices = []
    measure = None
    if start_nodes <= 12000 and start_faces <= 1800 and pressure <= 36:
        measure = raster_error(items, P(ox, oy), w, h)

    def propose(candidate, bitmap, share):
        result, info = constrain(candidate, faces, nodes, smooth, layer_share=share)
        error = measure(result) if measure else 0.0
        choices.append((error, result, info, bitmap))

    if measure is not None or pressure <= 1.55:
        propose(items, source, 0.1 if cfg.preset == "logo" else 0.23)
        if measure is not None and nr > 1 and choices[0][0] > 2.8 and start_nodes <= 5800:
            # If a dense layer fit distorts a main silhouette, also test a
            # more conservative allocation before accepting the result.
            propose(items, source, 0.36 if cfg.preset == "logo" else 0.48)

    if pressure > 1.55 and (not choices or min(x[0] for x in choices) > 2.8):
        progress(95, "比较分色与轮廓精度")
        k = min(1.0, max(0.12, pressure**-0.38, 112 / max(source.width(), source.height())))
        extra = round(min(1200, max(1, cfg.noise) * max(1.0, fr**0.78, nr**0.62) * k**0.75))
        colors = max(min(8, cfg.colors), round(cfg.colors * pressure**-0.345))
        if faces:
            colors = max(2, min(colors, faces))
        alt = replace(
            cfg, noise=extra, detail=max(22, cfg.detail - round(12 * math.log2(pressure))), colors=colors
        )
        reduced = source.scaled(
            max(1, round(source.width() * k)),
            max(1, round(source.height() * k)),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        try:
            alternate = trace_array(pixels(reduced), alt)
        except ValueError:
            alternate = []
        if alternate and len(alternate) <= len(items):
            mx, my = w / reduced.width(), h / reduced.height()
            matrix = Matrix().translate(ox, oy).scale(mx, my)
            alternate = [replace(s, path=matrix.map(s.path), width=s.width * mx) for s in alternate]
            propose(alternate, reduced, 0.27 if measure else 0.55)
    if not choices:
        propose(items, source, None)
    _, result, report, chosen = min(choices, key=lambda row: row[0])
    report.update(
        original_faces=start_faces,
        original_nodes=start_nodes,
        limited=True,
        dropped=start_faces - len(result),
    )
    return result, report, chosen


def _mesh_budget(items, cache, cfg, m, progress):
    """Merge low-value touching regions before spending anchors on the rest."""
    from .budget import constrain, counts
    from .ink_mesh import build, draw
    from .ink_regions import with_budget

    total, points, _ = counts(items)
    f, n = cfg.face_limit, cfg.node_limit
    target = min(f or total, total)
    if n and n < points * 0.78:
        target = min(target, max(1, round(total * (n / points) ** 1.08)))
    if target < total:
        progress(94, "按轮廓与色差合并相邻色块")
        if cache.get("reduced", (None,))[0] != target:
            model = with_budget(cache["model"], target)
            cache["reduced"] = (target, model, build(model))
        _, model, mesh = cache["reduced"]
        if model is not cache["model"]:
            draw_cfg = cfg
            if n and n < points:
                draw_cfg = replace(cfg, detail=max(1, round(cfg.detail * (0.6 + 0.4 * n / points))))
            items = draw(mesh, model, draw_cfg)
            if not m.isIdentity():
                items = [s.transform(m) for s in items]
    final, report = constrain(items, f, n, True, layer_share=0.22)
    report.update(
        original_faces=total,
        original_nodes=points,
        dropped=total - len(final),
        limited=report["limited"] or target < total,
    )
    return final, report


def trace_image(source: QImage, cfg: Options, region=None, progress=lambda v, s: None, *, _cache=None):
    start = time.perf_counter()
    if source.isNull():
        raise ValueError("请先导入位图")
    progress(4, "读取位图")
    state = {} if _cache is None else _cache
    source_id = source.cacheKey()
    ox = oy = 0
    if region:
        x, y, w, h = map(int, region)
        rect = source.rect().intersected(type(source.rect())(x, y, w, h))
        if rect.isEmpty():
            raise ValueError("区域在图像之外")
        source = source.copy(rect)
        ox, oy = rect.x(), rect.y()
    w, h = source.width(), source.height()
    cap = 8_500_000 if cfg.preset != "center" else 3_200_000
    # Keep working memory bounded, and always map results to original units.
    ratio = min(1.0, cfg.resolution / max(w, h), math.sqrt(cap / (w * h)))
    if ratio < 1.0:
        source = source.scaled(
            max(1, round(w * ratio)),
            max(1, round(h * ratio)),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation
            if cfg.mode == "pixel"
            else Qt.TransformationMode.SmoothTransformation,
        )
    for attempt in range(4):
        sx, sy = w / source.width(), h / source.height()
        local = replace(
            cfg,
            seed_x=(cfg.seed_x - ox) / sx,
            seed_y=(cfg.seed_y - oy) / sy,
            thickness=cfg.thickness / sx if cfg.thickness else 0,
        )
        try:
            key = (source_id, ox, oy, w, h, source.width(), source.height())
            if state.get("source") != key or not _use_mesh(local):
                state.clear()
                state["source"] = key
            items = trace_array(pixels(source), local, progress, _state=state)
            break
        except ValueError as e:
            if (
                attempt == 3
                or not (cfg.face_limit or cfg.node_limit)
                or not any(
                    s in str(e)
                    for s in ("过多", "过于密集", "过于复杂", "超过 30000", "100 万像素", "大于 48 MB")
                )
            ):
                raise
            progress(11, "按复杂度限制调整采样")
            source = source.scaled(
                max(1, round(source.width() * 0.58)),
                max(1, round(source.height() * 0.58)),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation
                if cfg.mode == "pixel"
                else Qt.TransformationMode.SmoothTransformation,
            )
            ratio *= 0.58
    m = Matrix().translate(ox, oy).scale(sx, sy)
    if not m.isIdentity():
        items = [replace(s, path=m.map(s.path), width=s.width * sx) for s in items]
    progress(91, "分配面数与锚点")
    from .budget import constrain

    if (cfg.face_limit or cfg.node_limit) and _use_mesh(local):
        items, report = _mesh_budget(items, state, local, m, progress)
    elif (cfg.face_limit or cfg.node_limit) and cfg.preset not in SINGLE and cfg.mode != "pixel":
        items, report, chosen = _fit_colour_budget(items, source, local, ox, oy, w, h, progress)
        if chosen is not source:
            ratio *= chosen.width() / source.width()
            source = chosen
    else:
        items, report = constrain(items, cfg.face_limit, cfg.node_limit, cfg.mode == "spline")
    stats = dict(
        **report,
        seconds=round(time.perf_counter() - start, 4),
        count=len(items),
        colors=len({c for s in items for c in (s.fill, s.stroke) if c}),
        border=(items[0].width if items[0].outside else 0.0),
        elements=sum(s.path.elementCount() for s in items),
        width=source.width(),
        height=source.height(),
        reduced=ratio < 1,
    )
    if cfg.variable_outline and stats["border"]:
        widths = sorted({round(s.width, 2) for s in items if s.outside})
        stats.update(border_min=widths[0], border_max=widths[-1])
    progress(100, "描摹完成")
    return items, stats


def detect_border(rgba, mask):
    """Estimate a repeated light/dark keyline outside a selected colour field.

    Look for *bounded* runs terminating in another colour. Unbounded paper
    around a logo must not be mistaken for an outline.
    """
    if min(mask.shape) < 12:
        return None
    series = {"#ffffff": [], "#000000": []}
    total = 0
    on = mask >= 0.5
    for _ in range(4):
        depth = min(26, max(7, rgba.shape[1] // 7))
        ys, xs = np.nonzero(on[:, : -depth - 1] & on[:, 1:-depth] & ~on[:, 2 : -depth + 1])
        skip = max(1, len(ys) // 18000)
        ys, xs = ys[::skip], xs[::skip]
        if len(xs):
            total += len(xs)
            band = rgba[ys[:, None], xs[:, None] + np.arange(2, depth + 2)]
            visible = band[:, :, 3] >= 170
            r, g, b = (band[:, :, i] for i in range(3))
            lo = np.minimum(np.minimum(r, g), b)
            hi = np.maximum(np.maximum(r, g), b)
            candidates = {
                "#ffffff": (lo >= 160) & (hi >= 207) & visible,
                "#000000": (hi <= 61) & (lo <= 39) & visible,
            }
            for color, active in candidates.items():
                # Permit one partly covered transition pixel at the boundary.
                first = active[:, 0].copy()
                active[:, 0] |= active[:, 1]
                runs = active.astype(np.uint8).cumprod(1).sum(1).astype(np.int32)
                runs[~first & (runs > 0)] -= 1
                runs = runs[(runs >= 1) & (runs < depth - 1)]
                series[color].extend(runs.tolist())
        on, rgba = np.rot90(on), np.rot90(rgba)
    if total < 16:
        return None
    color = max(series, key=lambda c: len(series[c]))
    lengths = series[color]
    if len(lengths) < 0.35 * total:
        return None
    hist = np.bincount(lengths)
    # Shared dividers between two red bands can be twice as wide as a
    # single keyline. The median is less biased than the most common run.
    width = max(1, int(round(float(np.median(lengths)))))
    # Widely varying runs usually indicate a textured background.
    if hist[max(1, width - 1) : width + 2].sum() < len(lengths) * 0.38:
        return None
    return color, float(width)
