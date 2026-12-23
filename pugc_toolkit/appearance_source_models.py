"""In-memory read-only surface evidence; not a PUGC payload."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import ndarray

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
RGBA = tuple[float, float, float, float]


def srgb_to_linear(x: float) -> float:
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def _wrapped(i: int, n: int, mode: str) -> int:
    if mode == "clamp":
        return max(0, min(n - 1, i))
    if mode == "mirror":
        i %= 2 * n
        return i if i < n else 2 * n - i - 1
    return i % n


@dataclass(frozen=True, slots=True)
class SurfaceTexture:
    """Static base-level texels. RGB is sRGB, alpha is linear, origin is upper-left."""

    rgba: ndarray = field(repr=False, compare=False)
    sha256: str
    origin: str
    name: str
    wrap_s: str = "repeat"
    wrap_t: str = "repeat"
    filter: str = "linear"
    min_filter: int | None = None
    mag_filter: int | None = None

    def sample_linear(self, uv: Vec2) -> RGBA:
        """Sample level 0 only; decode RGB before linear filtering, never alpha."""

        h, w, _ = self.rgba.shape

        def work(u, mode):
            # Reduce coordinates first so even huge finite UV values cannot overflow.
            return max(0.0, min(1.0, u)) if mode == "clamp" else u % (2 if mode == "mirror" else 1)

        u, v = work(uv[0], self.wrap_s) * w, work(uv[1], self.wrap_t) * h

        def texel(x, y):
            raw = self.rgba[_wrapped(y, h, self.wrap_t), _wrapped(x, w, self.wrap_s)]
            return tuple(srgb_to_linear(int(c) / 255) for c in raw[:3]) + (int(raw[3]) / 255,)

        if self.filter == "nearest":
            return texel(math.floor(u), math.floor(v))
        x, y = math.floor(u - 0.5), math.floor(v - 0.5)
        s, t = u - 0.5 - x, v - 0.5 - y
        a, b, c, d = (texel(x, y), texel(x + 1, y), texel(x, y + 1), texel(x + 1, y + 1))
        return tuple((1 - t) * ((1 - s) * aa + s * bb) + t * ((1 - s) * cc + s * dd)
                     for aa, bb, cc, dd in zip(a, b, c, d))


@dataclass(frozen=True, slots=True)
class SurfaceMaterial:
    id: str
    name: str
    status: str
    base_color_factor_linear: RGBA | None = None
    texture: SurfaceTexture | None = None
    alpha_mode: str | None = None
    alpha_cutoff: float | None = None
    double_sided: bool | None = None
    reason: str | None = None
    hints: dict = field(default_factory=dict)
    uv_set: int = 0
    # Native UV transform, applied before conversion to the texture image convention.
    uv_transform: tuple[Vec2, Vec2, float] = ((0., 0.), (1., 1.), 0.)


@dataclass(frozen=True, slots=True)
class SurfaceTriangle:
    vertices_cm: tuple[Vec3, Vec3, Vec3]
    role_key: str
    material_id: str
    uv: tuple[Vec2, Vec2, Vec2] | None = None
    vertex_rgba_linear: tuple[RGBA, RGBA, RGBA] | None = None


@dataclass(frozen=True, slots=True)
class SurfaceScene:
    triangles: tuple[SurfaceTriangle, ...]
    materials: dict[str, SurfaceMaterial]
    geometry_sha256: str
    geometry_ref: dict = field(repr=False)
    evidence: dict

    def sample_base_color_linear(self, triangle: SurfaceTriangle, barycentric: Vec3) -> RGBA | None:
        """Return known unlit albedo/alpha, before alpha testing/compositing; otherwise None."""
        mat = self.materials[triangle.material_id]
        if (mat.status not in {"textured", "factor_only"} or mat.base_color_factor_linear is None
                or (mat.status == "textured" and (mat.texture is None or triangle.uv is None))):
            return None
        if (len(barycentric) != 3 or not all(math.isfinite(a) and -1e-9 <= a <= 1 + 1e-9
                                             for a in barycentric)
                or abs(sum(barycentric) - 1) > 1e-8):
            raise ValueError("Use three barycentric weights inside the triangle that sum to 1.")

        def interp(values, size):
            return tuple(sum(a * row[k] for a, row in zip(barycentric, values)) for k in range(size))

        result = mat.base_color_factor_linear
        if mat.texture is not None and triangle.uv is not None:
            result = tuple(x * y for x, y in zip(result, mat.texture.sample_linear(interp(triangle.uv, 2))))
        if triangle.vertex_rgba_linear is not None:
            result = tuple(x * y for x, y in zip(result, interp(triangle.vertex_rgba_linear, 4)))
        if mat.alpha_mode == "OPAQUE":
            return (*result[:3], 1.)
        return result
