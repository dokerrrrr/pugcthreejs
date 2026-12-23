"""Controlled, paired orthographic renderer in game cm; not a PUBG shader.

One geometry and one appearance depth buffer per scene. Unknown front surfaces
are occluders, never replaced by a known surface behind them or by a flat guess.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
import re

import numpy as np


@dataclass(frozen=True, eq=False)
class Texture:
    rgba: np.ndarray
    wrap_s: str = "repeat"
    wrap_t: str = "repeat"
    filter: str = "linear"

    def __post_init__(self):
        a = np.asarray(self.rgba)
        if (a.ndim != 3 or a.shape[-1] != 4 or a.dtype != np.uint8
                or not 1 <= a.shape[0] * a.shape[1] <= 16_777_216):
            raise ValueError("Texture must be a bounded nonempty H×W×4 uint8 array")
        if self.wrap_s not in ("repeat", "clamp", "mirror") or self.wrap_t not in (
            "repeat", "clamp", "mirror"
        ) or self.filter not in ("nearest", "linear"):
            raise ValueError("Unsupported texture wrap/filter")
        object.__setattr__(self, "rgba", a)


@dataclass(frozen=True, eq=False)
class Material:
    label: str
    status: str
    factor: Any = (1., 1., 1., 1.)
    texture: Texture | None = None
    alpha_mode: str | None = "OPAQUE"
    alpha_cutoff: float = 0.5
    double_sided: bool | None = True
    evidence: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.status not in ("textured", "factor_only", "unknown", "unsupported"):
            raise ValueError(f"Invalid surface status: {self.status}")
        if self.status == "textured" and self.texture is None:
            raise ValueError("A textured material requires decoded texture evidence")
        if self.status == "factor_only" and self.texture is not None:
            raise ValueError("A factor-only material cannot override a declared texture")
        if self.factor is not None:
            f = np.asarray(self.factor, dtype=float)
            if f.shape != (4,) or not ((f >= 0) & (f <= 1)).all():
                raise ValueError("Base multiplier must be finite linear RGBA in [0,1]")
            object.__setattr__(self, "factor", f)
        if self.status in ("textured", "factor_only") and self.factor is None:
            raise ValueError("No base multiplier for a known material")
        if self.alpha_mode not in ("OPAQUE", "MASK", "BLEND", None) or not (
            np.isfinite(self.alpha_cutoff) and self.alpha_cutoff >= 0
        ):
            raise ValueError("Invalid alpha mode or cutoff")


@dataclass(frozen=True, eq=False)
class TriangleBatch:
    positions_cm: np.ndarray     # [triangle,corner,xyz]
    material: Material
    uv: np.ndarray | None = None # [triangle,corner,uv], top-left image origin
    vertex_rgba_linear: np.ndarray | None = None
    region: str | None = None

    def __post_init__(self):
        p = np.asarray(self.positions_cm, dtype=float)
        if (p.ndim != 3 or p.shape[1:] != (3,3) or not len(p)
                or not np.isfinite(p).all() or np.abs(p).max() > 1e10):
            raise ValueError("Positions must be nonempty finite T×3×3 game-centimetre triangles")
        object.__setattr__(self, "positions_cm", p)
        # All-NaN corner rows explicitly mean no evidence for that triangle. No partial
        # or infinite UV/vertex data is accepted as a complete interpolation.
        for name, width in (("uv", 2), ("vertex_rgba_linear", 4)):
            values = getattr(self, name)
            if values is None:
                continue
            a = np.asarray(values, dtype=float)
            if a.shape != (*p.shape[:2], width):
                raise ValueError(f"{name} must match the triangle corners")
            known = np.isfinite(a).all(axis=(1, 2))
            if not (known | np.isnan(a).all(axis=(1, 2))).all():
                raise ValueError(f"{name} is incomplete or nonfinite")
            if name == "vertex_rgba_linear" and not ((0 <= a[known]) & (a[known] <= 1)).all():
                raise ValueError("Vertex colors must be unit-range linear RGBA")
            # Normalize huge repeat coordinates before use? Reject instead: their
            # integer conversion and gradients would otherwise be ill-conditioned.
            if known.any() and np.abs(a[known]).max() > 1e9:
                raise ValueError(f"{name} values exceed supported coordinate range")
            object.__setattr__(self, name, a)


@dataclass(frozen=True)
class Scene:
    batches: tuple[TriangleBatch, ...]
    identity: dict = field(default_factory=dict)

    def __post_init__(self):
        batches = tuple(self.batches)
        if not 1 <= sum(len(b.positions_cm) for b in batches) <= 1_500_000:
            raise ValueError("Scene must contain 1–1,500,000 measured triangles")
        object.__setattr__(self, "batches", batches)


@dataclass(frozen=True)
class Camera:
    name: str
    toward: tuple[float, float, float]
    up: tuple[float, float, float]
    target_cm: tuple[float, float, float]
    width_cm: float
    screen_basis: tuple[tuple[float, float, float], ...] | None = None
    depth_interval_cm: tuple[float, float] | None = None
    preview_pose: dict | None = None

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}", self.name):
            raise ValueError("Camera name must be a safe ASCII identifier")
        for name in ("toward", "up", "target_cm"):
            v = np.asarray(getattr(self, name), dtype=float)
            if v.shape != (3,) or not np.isfinite(v).all() or np.abs(v).max() > 1e10:
                raise ValueError(f"Camera {name} must be a finite XYZ triple")
            object.__setattr__(self, name, tuple(float(x) for x in v))
        if not np.isfinite(self.width_cm) or not 1e-5 <= self.width_cm <= 1e11:
            raise ValueError("Camera width_cm out of range")
        self.basis()
        if self.depth_interval_cm is not None:
            d = np.asarray(self.depth_interval_cm,dtype=float)
            if d.shape != (2,) or not np.isfinite(d).all() or d[0]>=d[1]:
                raise ValueError("Camera depth interval must be increasing and finite")
            object.__setattr__(self,"depth_interval_cm",tuple(float(x) for x in d))

    def basis(self):
        if self.screen_basis is not None:
            axes = np.asarray(self.screen_basis,dtype=float)
            z = np.asarray(self.toward,dtype=float)
            norm = np.linalg.norm(z)
            if (axes.shape != (3,3) or not np.isfinite(axes).all() or norm < 1e-12
                    or not np.allclose(axes @ axes.T,np.eye(3),atol=1e-9,rtol=0)
                    or not np.allclose(axes[2],z/norm,atol=1e-9,rtol=0)):
                raise ValueError("Camera screen basis is not orthonormal and toward-aligned")
            return axes
        z = np.array(self.toward)
        norm = np.linalg.norm(z)
        if norm < 1e-12:
            raise ValueError("Camera toward vector cannot be zero")
        z /= norm
        x = np.cross(self.up, z)
        norm = np.linalg.norm(x)
        if norm < 1e-12:
            raise ValueError("Camera up is parallel to toward")
        x /= norm
        return np.array([x, -np.cross(z, x), z])  # right, down, toward camera

    def json(self, width, height):
        return {**asdict(self), "projection": "orthographic", "resolution": [width, height],
                "cm_per_px": self.width_cm / width, "basis_right_down_toward": self.basis().tolist()}


DEFAULT_DIRECTIONS = {
    "front-oblique": ((1.2, -2, 0.8), (0, 0, 1)),
    "rear-oblique": ((-1.2, 2, 0.8), (0, 0, 1)),
    "side-low-east": ((2, 1, 0.22), (0, 0, 1)),
    "side-low-west": ((-2, -1, 0.22), (0, 0, 1)),
    "plan": ((0, 0, 1), (0, 1, 0)),
}


def fit_cameras(scenes, width, height):
    """Fit the union of both subjects; every camera is identical between the arms."""
    cameras = []
    for name, (toward, up) in DEFAULT_DIRECTIONS.items():
        basis = Camera(name, toward, up, (0, 0, 0), 1).basis()
        lo = np.full(3, np.inf)
        hi = -lo
        for scene in scenes:
            for batch in scene.batches:
                xyz = batch.positions_cm.reshape(-1, 3) @ basis.T
                lo = np.minimum(lo, xyz.min(0))
                hi = np.maximum(hi, xyz.max(0))
        span = hi - lo
        width_cm = 1.12 * max(float(span[0]), float(span[1]) * width / height, 1.)
        target = ((lo + hi) * .5) @ basis
        cameras.append(Camera(name, toward, up, tuple(target), width_cm))
    return tuple(cameras)


def srgb_to_linear(x):
    x = np.asarray(x)
    return np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)


def linear_to_srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= .0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - .055)


def _indices(i, n, wrap):
    if wrap == "repeat":
        return i % n
    if wrap == "clamp":
        return np.clip(i, 0, n - 1)
    j = i % (2 * n)
    return np.where(j < n, j, 2 * n - j - 1)


def _sample(image, uv, ws, wt, filt):
    h, w = image.shape[:2]
    xy = uv * (w, h)
    if filt == "nearest":
        ij = np.floor(xy).astype(np.int64)
        return image[_indices(ij[:, 1], h, wt), _indices(ij[:, 0], w, ws)]
    xy -= .5
    a = np.floor(xy).astype(np.int64)
    f = xy - a
    i0, i1 = _indices(a[:, 0], w, ws), _indices(a[:, 0] + 1, w, ws)
    j0, j1 = _indices(a[:, 1], h, wt), _indices(a[:, 1] + 1, h, wt)
    fx, fy = f[:, 0:1], f[:, 1:2]
    top = image[j0, i0] * (1 - fx) + image[j0, i1] * fx
    bottom = image[j1, i0] * (1 - fx) + image[j1, i1] * fx
    return top * (1 - fy) + bottom * fy


class Sampler:
    """Same linear-RGB mip filter for both arms; no game/driver shader emulation."""

    def __init__(self, texture):
        self.texture = texture
        rgba = texture.rgba.astype(np.float32) / 255
        rgba[:, :, :3] = srgb_to_linear(rgba[:, :, :3])
        self.levels = [rgba]

    def sample(self, uv, footprint):
        h, w = self.levels[0].shape[:2]
        level = float(np.clip(np.log2(max(1., footprint)), 0., np.ceil(np.log2(max(w,h)))))
        lo = int(level)
        hi = min(lo + 1, int(np.ceil(np.log2(max(w,h)))))
        while len(self.levels) <= hi:
            a = self.levels[-1]
            ph, pw = a.shape[0] % 2, a.shape[1] % 2
            a = np.pad(a, ((0, ph), (0, pw), (0, 0)), mode="edge") if ph or pw else a
            self.levels.append((a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) * .25)
        t = self.texture
        p = _sample(self.levels[lo], uv, t.wrap_s, t.wrap_t, t.filter)
        if hi == lo or level == lo:
            return p
        q = _sample(self.levels[hi], uv, t.wrap_s, t.wrap_t, t.filter)
        return p * (hi - level) + q * (level - lo)


SUPPORTED, COLOR_UNKNOWN, ALPHA_UNKNOWN, BLENDED, COINCIDENT = 1, 2, 3, 4, 5
DEPTH_EPS_CM = 1e-5
SUN_DIRECTION = np.array([.3, -.5, .8124])
SUN_DIRECTION /= np.linalg.norm(SUN_DIRECTION)
MAX_SAMPLER_BYTES = 384 * 1024 * 1024


@dataclass
class Frame:
    mesh_depth: np.ndarray
    depth: np.ndarray
    rgb_linear: np.ndarray
    normals: np.ndarray
    state: np.ndarray
    face: np.ndarray
    batch: np.ndarray
    framing: dict


def _paint_triangle(batch, i, u, v, edge, other, det, sampler):
    m = batch.material
    weights = np.stack((1 - u - v, u, v), axis=-1)
    rgba = None
    if m.status in ("textured", "factor_only"):
        factor = m.factor
        if batch.vertex_rgba_linear is not None:
            vc = batch.vertex_rgba_linear[i]
            if np.isfinite(vc).all():
                factor = factor * (weights @ vc)
            else:
                factor = None
        if factor is not None and m.status == "factor_only":
            rgba = np.broadcast_to(factor, (len(u), 4))
        elif factor is not None and batch.uv is not None and np.isfinite(batch.uv[i]).all():
            uv = batch.uv[i]
            d1, d2 = uv[1] - uv[0], uv[2] - uv[0]
            duv_dx = (other[1] * d1 - edge[1] * d2) / det
            duv_dy = (edge[0] * d2 - other[0] * d1) / det
            h, w = m.texture.rgba.shape[:2]
            footprint = max(np.linalg.norm(duv_dx * (w,h)), np.linalg.norm(duv_dy * (w,h)))
            rgba = factor * sampler.sample(weights @ uv, footprint)
    state = np.full(len(u), SUPPORTED if rgba is not None else COLOR_UNKNOWN, dtype=np.uint8)
    if m.alpha_mode is None or (rgba is None and m.alpha_mode in ("MASK","BLEND")):
        state[:] = ALPHA_UNKNOWN
    elif m.alpha_mode == "MASK":
        state[rgba[:, 3] < m.alpha_cutoff] = 0
    elif m.alpha_mode == "BLEND":
        alpha = rgba[:, 3]
        state[(alpha > 1e-6) & (alpha < 1 - 1e-6)] = BLENDED
        state[alpha <= 1e-6] = 0
    return state, (rgba[:, :3] if rgba is not None else None)


def raster(scene, camera, width, height, *, samplers=None):
    """Draw full subject, then report provisional visibility and conservative abstentions."""
    shape = (height, width)
    mesh_depth = np.full(shape, -np.inf)
    depth = mesh_depth.copy()
    rgb = np.zeros((*shape, 3), np.float32)
    normal = np.zeros((*shape, 3), np.float32)
    state = np.zeros(shape, np.uint8)
    face = np.full(shape, -1, np.int32)
    batch_idx = np.full(shape, -1, np.int32)
    off, clipped, outside, projected, clip_depth, outside_depth = 0, 0, 0, 0, 0, 0
    cache = {} if samplers is None else samplers
    basis = camera.basis()
    target = np.asarray(camera.target_cm)
    for batch_id, batch in enumerate(scene.batches):
        q = (batch.positions_cm - target) @ basis.T
        q[:, :, :2] *= width / camera.width_cm
        q[:, :, :2] += (width / 2, height / 2)
        mn, mx = q[:, :, :2].min(1), q[:, :, :2].max(1)
        clipped += int(((mn < (0., 0.)) | (mx > (width, height))).any(1).sum())
        outside += int(((mx < (0., 0.)) | (mn > (width, height))).any(1).sum())
        # Clamp before integer conversion (malicious extreme-but-finite views).
        lo = np.clip(np.ceil(mn - .5), [0,0], [width,height]).astype(int)
        hi = np.clip(np.floor(mx - .5), [-1,-1], [width-1,height-1]).astype(int)
        start = q[:,0]
        e, f = q[:,1] - start, q[:,2] - start
        det = e[:,0] * f[:,1] - e[:,1] * f[:,0]
        hit = (lo <= hi).all(1) & (abs(det) > 1e-10)
        if camera.depth_interval_cm is not None:
            zmin,zmax = q[:,:,2].min(1), q[:,:,2].max(1)
            far,near = camera.depth_interval_cm
            clip_depth += int(((zmin < far) | (zmax > near)).sum())
            reject = (zmax < far) | (zmin > near)
            outside_depth += int(reject.sum())
            hit &= ~reject
        projected += int(hit.sum())
        m = batch.material
        sampler = None
        if m.status == "textured":
            key = id(m.texture)
            if key not in cache:
                # Bound the decoded/mip memory retained across materials and views.
                if cache and sum(
                    p.texture.rgba.shape[0] * p.texture.rgba.shape[1] * 24 for p in cache.values()
                ) + m.texture.rgba.shape[0] * m.texture.rgba.shape[1] * 24 > MAX_SAMPLER_BYTES:
                    cache.clear()
                cache[key] = Sampler(m.texture)
            sampler = cache[key]
        n = np.cross(batch.positions_cm[:, 1] - batch.positions_cm[:, 0],
                     batch.positions_cm[:, 2] - batch.positions_cm[:, 0])
        length = np.linalg.norm(n, axis=1)
        toward = n @ basis[2]
        for i in np.flatnonzero(hit):
            x0,y0 = lo[i]
            x1,y1 = hi[i]
            dx = np.arange(x0, x1 + 1)[None,:] + .5 - start[i,0]
            dy = np.arange(y0, y1 + 1)[:,None] + .5 - start[i,1]
            u = (dx * f[i,1] - dy * f[i,0]) / det[i]
            v = (dy * e[i,0] - dx * e[i,1]) / det[i]
            z = start[i,2] + u * e[i,2] + v * f[i,2]
            inside = (u >= -1e-8) & (v >= -1e-8) & (u+v <= 1+1e-8)
            if camera.depth_interval_cm is not None:
                inside &= (z >= camera.depth_interval_cm[0]) & (z <= camera.depth_interval_cm[1])
            s = np.s_[y0:y1+1, x0:x1+1]
            np.maximum(mesh_depth[s], z, where=inside, out=mesh_depth[s])
            if m.double_sided is False and toward[i] < 0:
                continue
            nearer_or_equal = inside & (z >= depth[s] - DEPTH_EPS_CM)
            jj, kk = np.nonzero(nearer_or_equal)
            if not jj.size:
                continue
            ps, col = _paint_triangle(batch, i, u[jj,kk], v[jj,kk], e[i], f[i], det[i], sampler)
            if m.double_sided is None and toward[i] < 0:
                ps[ps != 0] = ALPHA_UNKNOWN
            yy, xx = y0 + jj, x0 + kk
            zs = z[jj,kk]
            closer = (ps != 0) & (zs > depth[yy,xx] + DEPTH_EPS_CM)
            tie = (ps != 0) & ~closer
            if tie.any():
                equal = (state[yy[tie],xx[tie]] == ps[tie]) & (
                    ps[tie] != COINCIDENT
                )
                if col is not None:
                    equal &= (ps[tie] != SUPPORTED) | (
                        np.max(abs(rgb[yy[tie],xx[tie]] - col[tie]), axis=1) < 1e-5
                    )
                state[yy[tie][~equal],xx[tie][~equal]] = COINCIDENT
            if closer.any():
                j, k = yy[closer], xx[closer]
                depth[j,k] = zs[closer]
                state[j,k] = ps[closer]
                face[j,k] = off + i
                batch_idx[j,k] = batch_id
                vec = n[i] / max(length[i], 1e-24)
                normal[j,k] = vec if toward[i] >= 0 else -vec
                if col is not None:
                    rgb[j,k] = col[closer]
                else:
                    rgb[j,k] = 0
        off += len(batch.positions_cm)
    framing = {"triangles_total": off, "triangles_candidate_screen_footprints": projected,
               "triangles_intersecting_or_outside_image_edge": clipped,
               "triangles_definitely_outside_image": outside,
               "triangles_intersecting_or_outside_depth_clip": clip_depth,
               "triangles_definitely_outside_depth_clip": outside_depth,
               "one_sample_visible_triangles": int(len(np.unique(face[face >= 0]))),
               "completely_framed": clipped == 0 and clip_depth == 0}
    return Frame(mesh_depth, depth, rgb, normal, state, face, batch_idx, framing)


def preview_rgb(frame, *, shaded=False):
    color = frame.rgb_linear
    if shaded:
        light = .47 + .53 * np.maximum(0., frame.normals @ SUN_DIRECTION)
        color = color * light[:,:,None]
    img = np.round(255 * linear_to_srgb(color)).astype(np.uint8)
    img[frame.state == 0] = (207, 207, 207)
    unknown = frame.state > SUPPORTED
    yy, xx = np.indices(frame.state.shape)
    img[unknown & ((xx + yy) % 12 < 6)] = (119, 91, 135)
    img[unknown & ((xx + yy) % 12 >= 6)] = (182, 163, 195)
    return img
