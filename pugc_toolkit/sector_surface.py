"""Stable metric plane bases and polygon components for source measurements."""
from __future__ import annotations

import numpy as np


def unit(v):
    v = np.asarray(v, dtype=float)
    return v / max(float(np.linalg.norm(v)), 1e-12)


def basis(n):
    if abs(n[2]) < .75:
        u = unit(np.cross([0, 0, 1], n))
    else:
        u = unit(np.array([1., 0., 0.]) - n * n[0])
    return u, unit(np.cross(n, u))


def polygons(s):
    if s.is_empty:
        return []
    if s.geom_type == "Polygon":
        return [s]
    return [p for g in getattr(s, "geoms", ()) for p in polygons(g)]
