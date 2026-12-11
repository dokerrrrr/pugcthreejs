"""Test static meshes against the interior of a game-space box."""
from dataclasses import dataclass
from functools import cached_property
from itertools import product

import numpy as np

from .game_space import game_rotation_matrix
from .mesh_library import Geometry
from .ugc_project import xyz


def _clip(polygon, axis, plane, side):
    """Clip a convex polygon to one closed half space."""
    clipped = []
    previous = polygon[-1]
    previous_inside = side * previous[axis] >= side * plane
    for vertex in polygon:
        inside = side * vertex[axis] >= side * plane
        if inside != previous_inside:
            fraction = (plane - previous[axis]) / (vertex[axis] - previous[axis])
            crossing = (1 - fraction) * previous + fraction * vertex
            crossing[axis] = plane
            clipped.append(crossing)
        if inside:
            clipped.append(vertex)
        previous, previous_inside = vertex, inside
    return clipped


def _triangle_enters_box(triangle, lower, upper):
    polygon = triangle
    for axis in range(3):
        polygon = _clip(polygon, axis, lower[axis], 1)
        if not polygon:
            return False
        polygon = _clip(polygon, axis, upper[axis], -1)
        if not polygon:
            return False
    # The mean of the clipped vertices lies strictly inside if every plane
    # has at least one vertex off that plane.
    return bool(np.all(np.min(polygon, axis=0) < upper) and np.all(np.max(polygon, axis=0) > lower))


def _closed_faces(vertices, triangles):
    """Weld coincident vertices and keep only consistently oriented closed shells."""
    _, welded = np.unique(vertices, axis=0, return_inverse=True)
    faces = welded.reshape(-1)[triangles]
    edges = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    _, edge_ids, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    edge_ids = edge_ids.reshape(-1)
    shared = np.flatnonzero(counts[edge_ids] == 2)
    pairs = shared[np.argsort(edge_ids[shared], kind="stable")].reshape(-1, 2)
    partners = np.full(len(edges), -1, dtype=np.intp)
    partners[pairs] = pairs[:, ::-1]
    forward = edges[:, 0] < edges[:, 1]
    winding = np.zeros(len(faces), dtype=np.int8)
    closed_faces = []
    for start in np.flatnonzero((partners.reshape(-1, 3) >= 0).all(axis=1)):
        if winding[start]:
            continue
        winding[start] = 1
        component = [start]
        closed = True
        for face in component:
            for edge in range(face * 3, face * 3 + 3):
                opposite = partners[edge]
                if opposite < 0:
                    closed = False
                    continue
                neighbor = opposite // 3
                direction = -winding[face] if forward[edge] == forward[opposite] else winding[face]
                if not winding[neighbor]:
                    winding[neighbor] = direction
                    component.append(neighbor)
                elif winding[neighbor] != direction:
                    closed = False
        if closed and len(component) >= 4:
            shell = triangles[component].copy()
            signs = winding[component]
            # Keep the predominant original orientation, including inward shells
            # that describe a cavity in an enclosing surface.
            flipped = signs * (1 if signs.sum() >= 0 else -1) < 0
            shell[flipped] = shell[flipped, ::-1]
            closed_faces.append(shell)
    return np.concatenate(closed_faces) if closed_faces else np.empty((0, 3), dtype=np.intp)


def _encloses_point(triangles, point):
    rays = triangles - point
    rays /= np.linalg.norm(rays, axis=2, keepdims=True)
    a, b, c = rays.transpose(1, 0, 2)
    angles = np.arctan2(
        np.einsum("ij,ij->i", a, np.cross(b, c)),
        1 + np.einsum("ij,ij->i", a, b) + np.einsum("ij,ij->i", b, c) + np.einsum("ij,ij->i", c, a),
    )
    # arctan2 returns half the solid angle. A point inside has nonzero winding.
    return abs(angles.sum()) > np.pi


@dataclass
class VolumeMesh:
    mesh: Geometry

    @cached_property
    def corners(self):
        vertices = self.mesh.vertices
        low, high = vertices.min(axis=0), vertices.max(axis=0)
        if not np.isfinite([low, high]).all():
            raise ValueError("Mesh bounds must be finite")
        return np.asarray(list(product(*zip(low, high, strict=True))))

    @cached_property
    def faces(self):
        triangles = self.mesh.vertices[self.mesh.triangles].astype(float)
        normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        return self.mesh.triangles[np.any(normal != 0, axis=1)]

    @cached_property
    def closed_faces(self):
        return _closed_faces(self.mesh.vertices, self.faces)

    def contains(self, transform, point_cm):
        matrix = game_rotation_matrix(transform)
        delta = (np.asarray(point_cm) - xyz(transform["translation"])) / 100
        local = np.linalg.solve(matrix, delta)
        if not np.all((local > self.corners.min(axis=0)) & (local < self.corners.max(axis=0))):
            return False
        return _encloses_point(self.mesh.vertices[self.closed_faces], local)

    def obstruction(self, transform, lower, upper):
        linear = game_rotation_matrix(transform).T
        translation = xyz(transform["translation"])
        corners = (self.corners @ linear) * 100 + translation
        low, high = corners.min(axis=0), corners.max(axis=0)
        if not np.isfinite([low, high]).all():
            raise ValueError("Transformed mesh bounds must be finite")
        # Allow for floating-point error in rotation and translation at a
        # touching face, even when a nominal quarter-turn has a residual.
        lower, upper = np.asarray(lower), np.asarray(upper)
        local_size = np.abs(self.corners).max() * np.abs(linear).max() * 100
        magnitude = np.maximum.reduce([np.abs(low), np.abs(high), np.abs(translation),
                                       np.full(3, local_size)])
        rounding = np.minimum(magnitude * (4 * np.finfo(float).eps), (upper * .5 - lower * .5) * .25)
        lower, upper = lower + rounding, upper - rounding
        if not np.all((low < upper) & (high > lower)):
            return None
        if not len(self.faces):
            raise ValueError("Mesh has no nondegenerate triangles")

        points = (self.mesh.vertices @ linear) * 100 + translation
        triangles = points[self.faces]
        candidates = np.all((triangles.min(axis=1) < upper) & (triangles.max(axis=1) > lower), axis=1)
        if any(_triangle_enters_box(triangle, lower, upper) for triangle in triangles[candidates]):
            return "triangle_intersection"
        # With no surface through the open box, its center classifies the whole box.
        center = lower * .5 + upper * .5
        if np.all((low < center) & (center < high)) and _encloses_point(points[self.closed_faces], center):
            return "encloses_volume"
        return None
