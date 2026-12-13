"""Shape-aware de-staircasing and tangent-continuous cubic fitting.

Distances are in sampling pixels, never tied to the orientation of an edge.
The filter approximates the inverse of I + s^4 D2.T D2. Odd reflections
supply natural end conditions at locked corners (no rounding across a tip).
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from .geometry import fresh


def _norm(v):
    return np.hypot(v[..., 0], v[..., 1])


def _unit(v):
    return v / max(1e-10, math.hypot(v[0], v[1]))


def _arclength(points, closed):
    seq = np.concatenate((points, points[:1])) if closed else points
    distance = _norm(np.diff(seq, axis=0))
    keep = distance > 1e-5
    if not keep.all():
        seq = seq[np.r_[True, keep]]
        distance = distance[keep]
    if not distance.size:
        return seq, 0.0
    lengths = np.empty(len(seq))
    lengths[0] = 0
    np.cumsum(distance, out=lengths[1:])
    total = lengths[-1]
    # Near-uniform sampling gives the same filter radius on diagonals as on axes.
    n = max(3 if closed else 1, min(2 * len(seq), int(total / 0.82 + 0.5)))
    t = np.arange(n + int(not closed)) * (total / n)
    if not closed:
        t[-1] = total
    return np.column_stack([np.interp(t, lengths, seq[:, k]) for k in (0, 1)]), total / n


def _turn(v, d):
    before = v - np.roll(v, d, axis=0)
    after = np.roll(v, -d, axis=0) - v
    return np.arctan2(
        before[:, 0] * after[:, 1] - before[:, 1] * after[:, 0],
        before[:, 0] * after[:, 0] + before[:, 1] * after[:, 1],
    )


def _corners(p, closed, sensitivity, radius):
    n = len(p)
    if n < 8:
        return []
    short = min(max(3, round(radius * 1.55)), n // 3, 9)
    long = min(n // 3, max(short + 1, round(short * 2.15)))
    a, b = _turn(p, short), _turn(p, long)
    angle = math.radians(91 - 0.58 * sensitivity)
    # A true kink turns rapidly at the same location over two scales. A smooth
    # arc accumulates turn with length, a pixel tooth often reverses direction.
    aa, bb = np.abs(a), np.abs(b)
    score = 0.67 * aa + 0.33 * bb
    ok = (a * b > 0) & (aa > angle) & (bb > angle * 0.74) & ((aa > 0.67 * bb) | (aa > 2.03))
    if short >= 5 and np.any(ok):
        near = np.abs(_turn(p, 3))
        ok &= (near >= angle * 0.79) | (aa > 2.16)
    if not closed:
        ok[:short] = False
        ok[n - short :] = False
        if n > 2 * long:
            ok[:long] &= aa[:long] > angle * 1.35
            ok[-long:] &= aa[-long:] > angle * 1.35
    if not np.any(ok):
        return []
    mask = np.where(ok, score, -1)
    keep = ok.copy()
    for r in range(1, max(2, short // 2 + 1)):
        keep &= (mask >= np.roll(mask, r)) & (mask > np.roll(mask, -r))
    return np.flatnonzero(keep).tolist()


@lru_cache(maxsize=128)
def _weights(s):
    # Truncate the impulse response, preserving constants after truncation.
    r = max(3, math.ceil(7.8 * s))
    length = 1 << (max(64, r * 5) - 1).bit_length()
    w = 2 * np.pi * np.arange(length // 2 + 1) / length
    response = 1 / (1 + (s * 2 * np.sin(0.5 * w)) ** 4)
    a = np.fft.irfft(response, n=length)
    weights = np.r_[a[r:0:-1], a[: r + 1]]
    return weights / weights.sum()


def _filter(p, radius, loop):
    n = len(p)
    if n < 4 or radius < 0.16:
        return p
    radius = min(radius, n / (8 if loop else 4))
    coeff = _weights(max(0.125, round(radius * 8) / 8))
    r = len(coeff) // 2
    if loop:
        ext = p[np.arange(-r, n + r) % n]
    else:
        # Reflect around the actual endpoints, including very short arms.
        t = np.arange(-r, n + r)
        block, rem = np.divmod(t, n - 1)
        odd = (block % 2) != 0
        ext = p[rem]
        ext[odd] = 2 * p[-1] - p[n - 1 - rem[odd]]
        ext += (block - block % 2)[:, None] * (p[-1] - p[0])
    out = np.column_stack((np.convolve(ext[:, 0], coeff, "valid"), np.convolve(ext[:, 1], coeff, "valid")))
    if not loop:
        out[[0, -1]] = p[[0, -1]]
    return out


def fair(points, strength, protect=True, corners=56, closed=True, scale=1.0, smoothness=0):
    """Return arc samples and indices of actual breaks in the tangent field."""
    p, step = _arclength(np.asarray(points, dtype=float), closed)
    n = len(p)
    if n < 3 or step == 0:
        return p, []
    a = strength * 0.01
    # Gentle regularization from ordinary smoothing, and a separate scale for
    # repeated steps. Large sources can have steps several pixels across.
    base = smoothness / 100.0
    sigma = (0.35 + base * 0.76 if smoothness else 0) + a**1.55 * (1.85 + 1.65 * scale)
    radius = min(18.0, sigma / step)
    locked = _corners(p, closed, corners, min(radius, 5.5)) if protect or not strength else []
    if radius < 0.16 or n < 5:
        return p, locked
    if closed and not locked:
        q = _filter(p, radius, True)
    elif not closed and not locked:
        q = _filter(p, radius, False)
    else:
        ends = [0, *locked, n - 1] if not closed else [*locked, locked[0] + n]
        q = p.copy()
        for i, j in zip(ends, ends[1:]):
            if j - i < 3:
                continue
            index = np.arange(i, j + 1) % n
            q[index] = _filter(p[index], radius, False)
    # Limit movement of the entire span coherently. Clipping each point
    # individually re-introduces the staircase on the strongest outliers.
    limit = 0.28 + base * 0.45 + a * (0.74 + 0.58 * scale)
    drift = _norm(q - p)
    if drift.max() > limit:
        # Bound local gain by the largest displacement within a neighborhood.
        peak = drift.copy()
        for k in (1, 2, 4, 8, 16):
            if k > radius * 2 + 1:
                break
            previous = np.roll(peak, k)
            r = np.roll(peak, -k)
            if not closed:
                previous[:k] = 0
                r[-k:] = 0
            peak = np.maximum(np.maximum(previous, r), peak)
        q = p + (q - p) * np.minimum(1, limit / np.maximum(peak, 1e-8))[:, None]
    return q, locked


@lru_cache(maxsize=768)
def _basis(n):
    t = np.linspace(0.0, 1.0, n)
    u = 1 - t
    return t, 3 * u * u * t, 3 * u * t * t, (3 - 2 * t) * t * t


def _arc(path, p, eps, t0=None, t1=None):
    """Adaptive constrained LS with a shared tangent at every soft split."""
    n = len(p)
    if n < 2:
        return
    tangents = np.empty_like(p)
    if n >= 3:
        tangents[1:-1] = p[2:] - p[:-2]
        tangents[0] = 4 * p[1] - 3 * p[0] - p[2]
        tangents[-1] = 3 * p[-1] + p[-3] - 4 * p[-2]
    else:
        tangents[:] = p[1] - p[0]
    if t0 is not None:
        tangents[0] = t0
    if t1 is not None:
        tangents[-1] = t1
    tangents /= np.maximum(1e-8, _norm(tangents))[:, None]
    step = _norm(np.diff(p, axis=0)).mean()
    todo = [(0, n - 1, 0)]
    while todo:
        i, j, depth = todo.pop()
        a, b = p[i], p[j]
        size = j - i
        if size <= 1 or depth > 20:
            path.lineTo(*b)
            continue
        delta = b - a
        chord = math.hypot(*delta)
        cloud = p[i : j + 1] - a
        if chord > 1e-7:
            distance = np.abs(cloud[:, 1] * delta[0] - cloud[:, 0] * delta[1])
            if distance.max() <= eps * 0.68 * chord and (size < 5 or chord > size * step * 0.85):
                # Only join a line to a curve when their tangents agree.
                if (i == 0 or tangents[i] @ delta > chord * 0.989) and (
                    j == n - 1 or tangents[j] @ delta > chord * 0.989
                ):
                    path.lineTo(*b)
                    continue
        t0, t1 = tangents[i], -tangents[j]
        t, b1, b2, base = _basis(size + 1)
        length = max(chord, size * step)
        for iteration in range(3):
            target = cloud - base[:, None] * delta
            u, v, z = b1 @ b1, b2 @ b2, (b1 @ b2) * (t0 @ t1)
            det = u * v - z * z
            first_length = r = length / 3
            if det > 1e-10:
                one, two = (b1 @ target) @ t0, (b2 @ target) @ t1
                first_length, r = (v * one - z * two) / det, (u * two - z * one) / det
                if min(first_length, r) < length * 0.025 or max(first_length, r) > length * 0.8:
                    first_length = r = length / 3
            left, right = t0 * first_length, t1 * r
            residual = target - b1[:, None] * left - b2[:, None] * right
            err = residual[:, 0] ** 2 + residual[:, 1] ** 2
            k = int(err.argmax())
            if iteration >= 2 or size <= 4 or err[k] <= eps * eps or err[k] > (eps * 4) ** 2:
                break
            # Reparameterize along the curve before spending another anchor.
            velocity = (
                ((1 - t) * (1 - 3 * t))[:, None] * left
                + (t * (2 - 3 * t))[:, None] * right
                + (2 * t * (1 - t))[:, None] * delta
            )
            change = np.einsum("ij,ij->i", velocity, residual) / (
                3 * np.einsum("ij,ij->i", velocity, velocity) + 1e-14
            )
            new = t + np.clip(change, -0.08, 0.08)
            if np.any(new[1:] <= new[:-1]):
                break
            t = new
            b1 = 3 * (1 - t) ** 2 * t
            b2 = 3 * (1 - t) * t * t
            base = (3 - 2 * t) * t * t
        if err[k] <= eps * eps or size < 3:
            path.cubicTo(*(a + left), *(b + right), *b)
            continue
        margin = max(1, min(5, size // 5))
        k = i + min(size - margin, max(margin, k))
        todo.extend(((k, j, depth + 1), (i, k, depth + 1)))


def curve(
    points,
    strength=65,
    protect=True,
    corners=56,
    smoothness=50,
    tolerance=0.45,
    closed=True,
    scale=1.0,
    ends=(None, None),
):
    """Fit a directed open boundary or loop. Opposite faces reuse its reversal."""
    path = fresh()
    p, hard = fair(points, strength, protect, corners, closed, scale, smoothness)
    n = len(p)
    if n < (3 if closed else 2):
        return path
    eps = (
        min(tolerance, max(0.09, 0.105 * n))
        if not closed
        else min(tolerance, max(0.09, np.ptp(p, axis=0).min() * 0.106))
    )
    if not closed:
        indices = [0, *hard, n - 1]
        path.moveTo(*p[0])
        for i, j in zip(indices, indices[1:]):
            _arc(path, p[i : j + 1], eps, ends[0] if i == 0 else None, ends[1] if j == n - 1 else None)
        return path
    artificial = {}
    if len(hard) < 2:
        start = hard[0] if hard else int(((p - p.mean(axis=0)) ** 2).sum(1).argmax())
        far = int(((p - p[start]) ** 2).sum(1).argmax())
        for k in (start, far):
            if k not in hard:
                artificial[k] = p[(k + 1) % n] - p[k - 1]
        hard = sorted({start, far, *hard})
    path.moveTo(*p[hard[0]])
    for i, j in zip(hard, hard[1:] + [hard[0]]):
        part = p[i : j + 1] if j > i else np.concatenate((p[i:], p[: j + 1]))
        _arc(path, part, eps, artificial.get(i), artificial.get(j))
    path.closeSubpath()
    return path
