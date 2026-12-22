"""Bounded rigid seating by clipping mesh projections to local terrain triangles."""
from math import inf

import numpy as np
from shapely import union_all
from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.strtree import STRtree

from . import cli_protocol as cli
from .placement_geometry import _terrain_mesh, terrain_path
from .resources import file_sha256

MAX_TERRAIN_FACES = 32_000
MAX_TERRAIN_WORK = 250_000


class TerrainBudget(ValueError):
    pass


def _coords(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield from geometry.exterior.coords
    elif geometry.geom_type in {"Point", "LineString", "LinearRing"}:
        yield from geometry.coords
    else:
        for member in geometry.geoms:
            yield from _coords(member)


def _plane(triangle):
    origin = triangle[0]
    edges = triangle[1:] - origin
    gradient = np.linalg.solve(edges[:, :2], edges[:, 2])
    return origin, gradient


def _height(plane, xy):
    origin, gradient = plane
    return float(origin[2] + (xy[0] - origin[0]) * gradient[0] + (xy[1] - origin[1]) * gradient[1])


class TerrainSurface:
    """Piecewise-affine intersection over the actual local island triangles."""

    def __init__(self, local, bounds):
        path = terrain_path(local, offline=True)
        self.planes = []
        self.shapes = []
        self.work = 0
        xmin, ymin, xmax, ymax = bounds
        candidates = 0
        for triangles, low, high in _terrain_mesh(path, file_sha256(path)):
            mask = ((low[:, 0] <= xmax) & (high[:, 0] >= xmin)
                    & (low[:, 1] <= ymax) & (high[:, 1] >= ymin))
            candidates += int(mask.sum())
            if candidates > MAX_TERRAIN_FACES:
                raise cli.CliError(cli.INVALID, "scatter_terrain_limit", "The area spans too many terrain faces.",
                                   "Use a smaller polygon.", path=path)
            for triangle in triangles[mask]:
                shape = Polygon(triangle[:, :2])
                if shape.area > 0:
                    self.shapes.append(shape)
                    self.planes.append(_plane(triangle))
        self.tree = STRtree(self.shapes)
        self.coverage = union_all(self.shapes)

    def _charge(self, amount):
        self.work += amount
        if self.work > MAX_TERRAIN_WORK:
            raise TerrainBudget("Terrain face intersection budget exhausted.")

    def _maximum(self, shape, height):
        # The difference of two affine height functions reaches its maximum
        # at a vertex of their projected overlap (or an overlapping segment end).
        overlaps = self.tree.query(shape)
        self._charge(len(overlaps) + 1)
        return max((_height(self.planes[i], point) - height(point)
                    for i in overlaps for point in _coords(shape.intersection(self.shapes[i]))), default=-inf)

    def _line(self, a, b):
        vector = b - a
        dim = int(np.argmax(np.abs(vector[:2])))
        if vector[dim] == 0:
            return self._maximum(Point(a[:2]), lambda xy: min(a[2], b[2]))
        shape = LineString([a[:2], b[:2]])
        return self._maximum(shape, lambda xy: a[2] + (xy[dim] - a[dim]) * vector[2] / vector[dim])

    def seat(self, triangle_sets, footprint):
        """Find one upward/downward shift for all parts, or report uncovered XY."""
        if not self.coverage.covers(footprint):
            return None
        best = -inf
        for triangles in triangle_sets:
            for triangle in triangles:
                shape = MultiPoint(triangle[:, :2]).convex_hull
                if shape.geom_type == "Polygon":
                    plane = _plane(triangle)
                    lift = self._maximum(shape, lambda xy: _height(plane, xy))
                else:
                    # Vertical triangles carry a lower envelope made of their
                    # edges. Requiring all edges covers vertical/open faces too.
                    lift = max(self._line(a, b) for a, b in zip(triangle, np.roll(triangle, -1, axis=0), strict=True))
                best = max(best, lift)
        return float(best) if np.isfinite(best) else None
