"""Check sampled support and swept clearance in game space."""
from math import ceil, cos, radians

import numpy as np

from . import cli_protocol as cli
from .game_space import TRANSFORM
from .placement_geometry import _terrain_mesh, projected_heights, terrain_height, terrain_path, world_vertices
from .resources import file_sha256
from .triangle_index import TriangleIndex
from .volume_geometry import VolumeMesh, _triangle_enters_box


def _stations(points, step, width):
    deltas = np.diff(points, axis=0)
    lengths = np.linalg.norm(deltas[:, :2], axis=1)
    if not np.all(np.isfinite(lengths)) or np.any(lengths <= 0):
        raise ValueError("Route legs must have distinct XY points and finite lengths.")
    cross_intervals = max(2, 2 * ceil(width / (2 * step)))
    legs = [ceil(length / step) for length in lengths]
    if (cross_intervals + 1) * sum(count + 1 for count in legs) > 4096:
        raise ValueError("Route exceeds 4096 support samples. Split it into shorter checks or increase step_cm.")
    offsets = np.linspace(-width / 2, width / 2, cross_intervals + 1)
    distance = 0.
    for leg, (start, delta, length, count) in enumerate(zip(points[:-1], deltas, lengths, legs, strict=True)):
        along = delta[:2] / length
        across = np.array([-along[1], along[0]])
        spacing = length / count
        for index in range(count + 1):
            point = start + delta * (index / count)
            lower = 0 if index == 0 else -spacing / 2
            upper = 0 if index == count else spacing / 2
            yield leg, distance + index * spacing, point, along, across, lower, upper, offsets
        distance += length


def _surfaces(placements, geometry, *, include_terrain, lower, upper):
    chunks, face_sources, volumes, missing = [], [], [], []
    native_volumes = {}

    def add(triangles, item):
        if len(triangles):
            hits = np.all((triangles.min(axis=1) <= upper) & (triangles.max(axis=1) >= lower), axis=1)
            if hits.any():
                chunks.append(triangles[hits])
                face_sources.extend([item] * int(np.count_nonzero(hits)))

    for item in placements:
        try:
            mesh = geometry.mesh(item)
            vertices = world_vertices(mesh, item[TRANSFORM])
            if not np.isfinite(vertices).all():
                raise ValueError("Mesh coordinates must be finite.")
        except (*cli.INPUT_ERRORS, EOFError, RuntimeError) as exc:
            missing.append({"instance_id": item["id"], "object_id": item["objectId"],
                            "source_ref": item["source_ref"], "detail": str(exc)})
            continue
        lo, hi = vertices.min(0), vertices.max(0)
        if np.all((lo <= upper) & (hi >= lower)):
            identity = {"instance_id": item["id"], "object_id": item["objectId"], "source_ref": item["source_ref"]}
            add(vertices[mesh.triangles], identity)
            volume = native_volumes.setdefault(item["objectId"], VolumeMesh(mesh))
            volumes.append((lo, hi, volume, item[TRANSFORM], identity))
    if include_terrain:
        island = terrain_path(geometry.base_level)
        for triangles, lo, hi in _terrain_mesh(island, file_sha256(island)):
            hits = np.all((lo <= upper[:2]) & (hi >= lower[:2]), axis=1)
            add(triangles[hits], {"surface": "terrain"})

    points = np.concatenate(chunks).reshape(-1, 3) if chunks else np.empty((0, 3))
    return TriangleIndex(points, np.arange(len(points)).reshape(-1, 3)), face_sources, volumes, missing


def _support(tree, xy, expected, band, min_cos):
    lower, upper = [*xy, expected - band], [*xy, expected + band]
    faces = tree.box_faces(lower, upper)
    z = projected_heights(tree.vertices[faces], xy)
    normals = tree.normals[faces]
    slope = np.abs(normals[:, 2]) >= min_cos * np.linalg.norm(normals, axis=1)
    valid = np.flatnonzero(np.isfinite(z) & (z >= lower[2]) & (z <= upper[2]) & slope)
    if not len(valid):
        return None, None
    nearest = min(valid, key=lambda index: (abs(z[index] - expected), z[index]))
    return float(z[nearest]), faces[nearest]


def _blocker(tree, point, along, across, start, end, radius, floor, height):
    lower, upper = np.array([start, -radius, floor]), np.array([end, radius, floor + height])
    corners = [point[:2] + x * along + y * across for x in (start, end) for y in (-radius, radius)]
    broad_lower = [*np.min(corners, axis=0), floor]
    broad_upper = [*np.max(corners, axis=0), floor + height]
    indices = tree.box_faces(broad_lower, broad_upper)
    for face in indices:
        triangle = tree.vertices[face]
        delta = triangle[:, :2] - point[:2]
        local = np.column_stack((delta @ along, delta @ across, triangle[:, 2]))
        if _triangle_enters_box(local, lower, upper):
            return face
    return None


def walkable_route(check, placements, geometry):
    points = np.asarray(check["points_cm"], dtype=float)
    width, height, max_step = check["width_cm"], check["height_cm"], check["max_step_cm"]
    band = check.get("support_band_cm", max(50, 2 * max_step))
    step = check.get("step_cm", min(50, width / 2))
    max_slope = check.get("max_slope_deg", 45)
    tolerance = check.get("tolerance_cm", 1)
    stations = list(_stations(points, step, width))
    radius = width / 2
    tree, sources, volumes, missing = _surfaces(placements, geometry, include_terrain=check.get("terrain", False),
                                                lower=points.min(0) - [radius, radius, band],
                                                upper=points.max(0) + [radius, radius, band + height + tolerance])
    samples, issues = [], []
    min_cos = cos(radians(max_slope))
    previous = None
    for leg, distance, point, along, across, start, end, offsets in stations:
        supports = [_support(tree, point[:2] + across * offset, point[2], band, min_cos) for offset in offsets]
        center, source = supports[len(supports) // 2]
        row = {"leg": leg, "distance_cm": float(distance), "at_cm": point.tolist(), "support_cm": center}
        samples.append(row)
        if source is not None:
            row["support"] = sources[source]
        if any(z is None for z, _ in supports):
            issues.append({**row, "reason": "no_support",
                           "unsupported_offsets_cm": [float(offset) for offset, (z, _) in zip(offsets, supports, strict=True)
                                                      if z is None]})
        else:
            levels = [z for z, _ in supports]
            if max(levels) - min(levels) > max_step + tolerance:
                issues.append({**row, "reason": "uneven_support", "range_cm": max(levels) - min(levels)})
            if previous is not None and distance > previous[0] and abs(center - previous[1]) > max_step + tolerance:
                issues.append({**row, "reason": "step_too_high", "step_cm": abs(center - previous[1])})
            base_z = max(levels)
            blocker = _blocker(tree, point, along, across, start, end, radius,
                               base_z + max_step + tolerance, height - max_step - tolerance)
            if blocker is not None:
                obstacle = sources[blocker]
            else:
                middle = np.array([*point[:2], base_z + (height + max_step + tolerance) / 2])
                obstacle = next((identity for low, high, volume, transform, identity in volumes
                                 if np.all((middle > low) & (middle < high)) and volume.contains(transform, middle)), None)
            if obstacle:
                issues.append({**row, "reason": "blocked", "obstacle": obstacle})
        previous = (distance, center) if center is not None else None
    return {"samples": samples, "issues": issues, "missing_geometry": missing,
            "coverage": "partial" if missing else "complete",
            "status": "unavailable" if missing else "fail" if issues else "pass",
            "geometry_source": "render_mesh", "client_collision": "unknown"}


def footprint_support(check, item, geometry):
    mesh = geometry.mesh(item)
    points = world_vertices(mesh, item[TRANSFORM])
    lower, upper = points.min(0), points.max(0)
    tree = TriangleIndex(points, mesh.triangles)
    count = check.get("samples", 7)
    x, y = [np.linspace(lo, hi, count) for lo, hi in zip(lower[:2], upper[:2], strict=True)]
    island = terrain_path(geometry.base_level)
    samples, uncovered = [], []
    for xp in x:
        for yp in y:
            xy = [float(xp), float(yp)]
            faces = tree.box_faces([*xy, lower[2]], [*xy, upper[2]])
            z = projected_heights(tree.vertices[faces], xy)
            levels = z[np.isfinite(z)]
            if not len(levels):
                continue
            try:
                ground = terrain_height(island, *xy)
            except cli.CliError as exc:
                if exc.diagnostic["code"] != "terrain_uncovered":
                    raise
                uncovered.append(xy)
                continue
            samples.append({"xy_cm": xy, "bottom_cm": float(min(levels)), "terrain_cm": ground,
                            "clearance_cm": float(min(levels) - ground)})
    tolerance = check.get("tolerance_cm", 1)
    issues = [{**row, "reason": "floating" if row["clearance_cm"] > 0 else "embedded"}
              for row in samples if abs(row["clearance_cm"]) > tolerance]
    incomplete = bool(uncovered) or not samples
    return {"samples": samples, "issues": issues, "uncovered_xy_cm": uncovered,
            "coverage": "partial" if incomplete else "complete",
            "status": "unavailable" if incomplete else "fail" if issues else "pass",
            "geometry_source": "render_mesh", "client_collision": "unknown"}
