"""Bounded, two-sided render-mesh observations for a selected sector."""
from dataclasses import dataclass
from itertools import product

import numpy as np

_EPS = 1e-7
MAX_TRIANGLES = 500_000
MAX_RASTER_PAIRS = 20_000_000
MAX_HITS = 1_000_000


def corners(lo, hi):
    return np.asarray(list(product(*zip(lo, hi))), float)


@dataclass(frozen=True)
class Frame:
    origin: np.ndarray
    basis: np.ndarray
    low: np.ndarray
    high: np.ndarray
    alignment: dict

    def local(self, world):
        return (np.asarray(world) - self.origin) @ self.basis

    def game(self, local):
        return np.asarray(local) @ self.basis.T + self.origin

    def source_to_game(self, source):
        a = self.alignment
        up = {
            "X": [[0., 1., 0.], [0., 0., 1.], [1., 0., 0.]],
            "Y": [[1., 0., 0.], [0., 0., -1.], [0., 1., 0.]],
            "Z": np.eye(3),
        }[a["up"]]
        up = np.array(up)
        if a["mirror_x"]:
            up[0] *= -1
        return self.game_from_pre_yaw((np.asarray(source) - a["source_origin"]) @ up.T * a["unit_cm"])

    def game_from_pre_yaw(self, xyz):
        yaw = np.deg2rad(self.alignment["yaw_deg"])
        c, s = np.cos(yaw), np.sin(yaw)
        return np.asarray(xyz) @ np.array([[c, s, 0.], [-s, c, 0.], [0., 0., 1.]]) + self.alignment["origin_cm"]


def make_frame(ref, bounds, space):
    low, high = bounds
    alignment = ref.get("alignment", {})
    if space == "game":
        return Frame(np.zeros(3), np.eye(3), low, high, alignment)
    if space != "source":
        raise ValueError("space must be game or source.")
    try:
        origin = np.asarray(alignment["origin_cm"], float)
        yaw = np.deg2rad(alignment["yaw_deg"])
        c, s = np.cos(yaw), np.sin(yaw)
        basis = np.array([[c, -s, 0.], [s, c, 0.], [0., 0., 1.]])
        frame = Frame(origin, basis, low, high, alignment)
        transformed = frame.local(frame.source_to_game(corners(low, high)))
        if not np.isfinite(transformed).all():
            raise ValueError("nonfinite transformed bounds")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Source-space bounds require the imported reference alignment.") from exc
    return Frame(origin, basis, transformed.min(0), transformed.max(0), alignment)


def cut(triangles, low, high):
    """Keep overlaps conservatively; actual sampling clips to the exact sector."""
    use = np.all((triangles.min(1) <= high + _EPS) & (triangles.max(1) >= low - _EPS), axis=1)
    return triangles[use]


@dataclass(frozen=True)
class Surfaces:
    triangles: np.ndarray
    labels: tuple
    owners: np.ndarray
    normals: np.ndarray

    @classmethod
    def build(cls, chunks):
        labels, lists, owners = [], [], []
        count = 0
        for label, tri in chunks:
            if not len(tri):
                continue
            norm = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
            tri = tri[norm > 1e-10]
            if not len(tri):
                continue
            count += len(tri)
            if count > MAX_TRIANGLES:
                raise ValueError(f"Sector intersects more than {MAX_TRIANGLES:,} triangles per side; choose a smaller region.")
            lists.append(tri)
            owners.append(np.full(len(tri), len(labels), np.int32))
            labels.append(label)
        tri = np.concatenate(lists) if lists else np.empty((0, 3, 3), float)
        norm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        norm /= np.linalg.norm(norm, axis=1)[:, None]
        return cls(tri, tuple(labels), np.concatenate(owners) if owners else np.empty(0, np.int32), norm)

    def index(self):
        from .triangle_index import TriangleIndex
        return TriangleIndex(self.triangles.reshape(-1, 3), np.arange(3 * len(self.triangles)).reshape(-1, 3))


def sample_axes(low, high, step, phase):
    # Smaller final intervals are included; spacing never exceeds the declared step.
    count = np.ceil((high - low) / step).astype(np.int64)
    if np.max(count) > 1200 or sum(int(count[i]) * int(count[j]) for i, j in [(0, 1), (0, 2), (1, 2)]) > 180_000:
        raise ValueError("Requested pitch creates more than 180,000 lines or 1,200 steps on an axis; narrow the region or increase step_cm.")
    steps = (high - low) / count
    return [low[i] + (np.arange(count[i]) + phase) * steps[i] for i in range(3)], steps


def axis_hits(mesh, frame, axes, steps, axis, normal_z):
    """All intersections, deterministically depth-sorted per parallel line.

    Work is tile-free and vectorized over triangle projected bounding rectangles;
    pair budget is checked before allocating candidates.
    """
    uv = [i for i in range(3) if i != axis]
    tri_ids = np.flatnonzero(np.abs(mesh.normals[:, 2]) >= normal_z) if axis == 2 else np.flatnonzero(np.abs(mesh.normals[:, 2]) < normal_z)
    tri = mesh.triangles[tri_ids]
    uc, vc = (len(axes[j]) for j in uv)
    start = np.array([axes[j][0] for j in uv])
    p = (tri[:, :, uv] - start) / steps[uv]
    lo = np.maximum(0, np.ceil(p.min(1) - _EPS)).astype(np.int64)
    hi = np.minimum([uc - 1, vc - 1], np.floor(p.max(1) + _EPS)).astype(np.int64)
    a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    den = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    width, height = (hi - lo + 1).T
    valid = (width > 0) & (height > 0) & (np.abs(den) > 1e-12)
    ti = np.flatnonzero(valid)
    pairs = width[ti] * height[ti]
    cum = np.cumsum(pairs)
    if len(cum) and cum[-1] > MAX_RASTER_PAIRS:
        raise ValueError("Projected triangle sampling exceeds the 20M triangle/line budget; narrow the region or increase pitch.")
    depths, owners, line_ids = [], [], []
    ttl = 0
    pos = 0
    while pos < len(ti):
        last = max(pos + 1, int(np.searchsorted(cum, cum[pos] + 65_536, side="right")))
        subset, n = ti[pos:last], pairs[pos:last]
        tri_at = np.repeat(subset, n)
        stride = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
        u = lo[tri_at, 0] + stride % width[tri_at]
        v = lo[tri_at, 1] + stride // width[tri_at]
        x, y = (np.column_stack((u, v)) - p[tri_at, 0]).T
        f = (x * b[tri_at, 1] - y * b[tri_at, 0]) / den[tri_at]
        g = (a[tri_at, 0] * y - a[tri_at, 1] * x) / den[tri_at]
        keep = (f >= -_EPS) & (g >= -_EPS) & (f + g <= 1 + _EPS)
        t = tri_at[keep]
        d = tri[t, 0, axis] + f[keep] * (tri[t, 1, axis] - tri[t, 0, axis]) + g[keep] * (tri[t, 2, axis] - tri[t, 0, axis])
        clip = (d >= frame.low[axis] - _EPS) & (d <= frame.high[axis] + _EPS)
        depths.append(d[clip]); line_ids.append((v[keep] * uc + u[keep])[clip]); owners.append(tri_ids[t[clip]])
        ttl += np.count_nonzero(clip)
        if ttl > MAX_HITS:
            raise ValueError("More than 1M raw mesh intersections on one sampling axis; narrow the region or increase pitch.")
        pos = last
    if not ttl:
        return np.zeros(uc * vc + 1, np.int64), np.empty(0, float), np.empty(0, np.int64)
    lines, d, own = np.concatenate(line_ids), np.concatenate(depths), np.concatenate(owners)
    sort = np.lexsort((own, d, lines))
    lines, d, own = lines[sort], d[sort], own[sort]
    # Triangulation and coincident material seams are not distinct depth layers.
    distinct = np.r_[True, (lines[1:] != lines[:-1]) | (np.diff(d) > .10)]
    lines, d, own = lines[distinct], d[distinct], own[distinct]
    counts = np.bincount(lines, minlength=uc * vc)
    if np.max(counts) > 256:
        raise ValueError("A sample line crossed more than 256 distinct layers; narrow the sector or exclude non-playable geometry.")
    return np.r_[0, np.cumsum(counts)], d, own


def clip_rays(eye, dirs, low, high, near, far):
    nonparallel = np.abs(dirs) >= 1e-12
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (low - eye) / dirs, (high - eye) / dirs
    enter = np.maximum(near, np.where(nonparallel, np.minimum(a, b), -np.inf).max(axis=1))
    leave = np.minimum(far, np.where(nonparallel, np.maximum(a, b), np.inf).min(axis=1))
    allowed = ~np.any(~nonparallel & ((eye < low - _EPS) | (eye > high + _EPS)), axis=1)
    return enter, leave, allowed & (enter <= leave + _EPS)


def packet_hits(index, eye, dirs, start, stop, allowed, *, max_pairs=25_000_000):
    """Shared-origin ray packets over the existing toolkit BVH; returns depth and triangle IDs."""
    out, own = np.full(len(dirs), np.inf), np.full(len(dirs), -1, np.int64)
    if index.root is None:
        return out, own
    pairs = 0
    stack = [(index.root, np.flatnonzero(allowed))]
    while stack:
        node, keys = stack.pop()
        if not len(keys):
            continue
        dr = dirs[keys]
        _, _, hits = clip_rays(eye, dr, node.low - _EPS, node.high + _EPS, start[keys], np.minimum(out[keys], stop[keys]))
        keys = keys[hits]
        if not len(keys):
            continue
        if node.children:
            child = sorted(node.children, key=lambda n: float(np.linalg.norm(np.maximum(0, np.maximum(n.low - eye, eye - n.high)))), reverse=True)
            stack.extend((n, keys) for n in child)
            continue
        idx = node.indices
        pairs += len(keys) * len(idx)
        if pairs > max_pairs:
            raise ValueError("Perspective query exceeded its ray/triangle budget; reduce camera resolution, distance or sector size.")
        a, b = index.edge_a[idx], index.edge_b[idx]
        offset = eye - index.vertices[idx, 0]
        second = np.cross(offset, a)
        tn = np.einsum("ij,ij->i", b, second)
        for group in np.array_split(keys, max(1, (len(keys) + 255) // 256)):
            cross = np.cross(dirs[group, None, :], b[None, :, :])
            det = np.einsum("ijk,jk->ij", cross, a)
            ok = np.abs(det) > 1e-12
            inv = np.divide(1., det, out=np.zeros_like(det), where=ok)
            u = np.einsum("ijk,jk->ij", cross, offset) * inv
            v = (dirs[group] @ second.T) * inv
            t = tn * inv
            valid = ok & (u >= -_EPS) & (v >= -_EPS) & (u + v <= 1 + _EPS) & (t >= start[group, None] - _EPS) & (t <= stop[group, None] + _EPS)
            t = np.where(valid, t, np.inf)
            which = np.argmin(t, axis=1)
            best = t[np.arange(len(group)), which]
            improved = best < out[group]
            out[group[improved]] = best[improved]
            own[group[improved]] = idx[which[improved]]
    return out, own
