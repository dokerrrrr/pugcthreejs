"""Read-only native render-mesh measurements in game centimetres."""
from math import isfinite

import numpy as np

from . import cli_protocol as cli
from .game_space import SPACE, TRANSFORM, game_rotation_matrix, transform_cm
from .placement_geometry import oriented_vertices, projected_heights, terrain_height, world_vertices
from .resources import file_sha256
from .triangle_index import TriangleIndex

BOTTOM_TOLERANCE_CM = .02


def contact_points(vertices, tolerance=BOTTOM_TOLERANCE_CM):
    """Lowest transformed vertices, keeping the lowest point of each coincident XY."""
    if not len(vertices) or not np.isfinite(vertices).all():
        raise ValueError("A finite, nonempty native vertex set is required.")
    low = vertices[:, 2].min()
    points = {}
    for point in vertices[vertices[:, 2] <= low + tolerance]:
        xy = tuple(np.round(point[:2], 5))
        if xy not in points or point[2] < points[xy][2]:
            points[xy] = point
    return np.asarray([points[key] for key in sorted(points)])


def bounds(vertices):
    return [vertices.min(0).tolist(), vertices.max(0).tolist()]


def fit_asset(object_id, geometry, *, yaw, scale, xy=None, island=None, tolerance=1,
              expected_mesh=None):
    if not all(isfinite(x) for x in (yaw, *scale, tolerance, *(xy or ()))) or min(scale) <= 0 or tolerance < 0:
        raise ValueError("Use finite coordinates/rotation, positive scale and a nonnegative tolerance.")
    before = file_sha256(geometry.meshes) if geometry.meshes.is_file() else None
    if expected_mesh is not None and before != expected_mesh:
        raise cli.CliError(cli.RESOURCE, "mesh_snapshot_mismatch", "The selected mesh ZIP is not the requested revision.",
                           "Use the same local ZIP as the shape/area result or rerun the measurement.",
                           path=geometry.meshes, field="--expect-mesh-sha256")
    mesh = geometry.mesh({"objectId": object_id, "id": None})
    transform = transform_cm([0, 0, 0], yaw, scale)
    native = mesh.vertices.astype(float) * 100
    local = oriented_vertices(mesh, transform)
    feet = contact_points(local)
    data = {"objectId": object_id, "coordinate_space": SPACE, "units": "cm", "coverage": "complete",
            "mesh_sha256": before, "pivot": "native_origin", "native_bounds_cm": bounds(native),
            "oriented_bounds_cm": bounds(local), "bottom_offset_cm": float(local[:, 2].min()),
            "rotation_xyzw": list(transform["rotation"].values()), "scale": list(scale),
            "method": "transformed_native_vertices", "contact_vertex_band_cm": BOTTOM_TOLERANCE_CM,
            "details": f"pugc asset {object_id} --meshes PATH",
            "tolerance_cm": tolerance}
    if xy is not None:
        terrain_revision = file_sha256(island)
        heights = [terrain_height(island, *(point[:2] + xy)) for point in feet]
        # Use the lowest non-penetrating pivot Z across contacts, not ground height at the pivot.
        requirements = [h - p[2] for h, p in zip(heights, feet, strict=True)]
        z = float(max(requirements))
        gap = float(z - min(requirements))
        data.update(suggested_pivot_cm=[*xy, z], support="terrain", base_level_sha256=terrain_revision,
                    contact_count=len(feet), max_lift_cm=gap, max_penetration_cm=0,
                    status="pass" if gap <= tolerance + 1e-7 else "fail",
                    support_method="vertical_triangle_height_at_lowest_vertices")
        if file_sha256(island) != terrain_revision:
            raise cli.CliError(cli.RESOURCE, "terrain_snapshot_changed", "Terrain changed during measurement.",
                               "Retry with a stable local terrain file.", path=island)
    if file_sha256(geometry.meshes) != before:
        raise cli.CliError(cli.RESOURCE, "mesh_snapshot_changed", "Mesh archive changed during measurement.",
                           "Retry with a stable local mesh ZIP.", path=geometry.meshes)
    return data


def surface_index(items, geometry):
    """Create one exact triangle index per named surface, never just a bounding box."""
    result = {}
    for item in items:
        mesh = geometry.mesh(item)
        points = world_vertices(mesh, item[TRANSFORM])
        if not np.isfinite(points).all():
            raise ValueError("Surface mesh has nonfinite coordinates.")
        result[item["id"]] = TriangleIndex(points, mesh.triangles)
    return result


def surface_hit(trees, xy, lower, upper, *, upward):
    best = None
    for key, tree in trees.items():
        faces = tree.box_faces([*xy, lower], [*xy, upper])
        if upward:
            # Exclude undersides and steep walls; the support must face up within 45°.
            normals = tree.normals[faces]
            faces = faces[(normals[:, 2] > 1e-9) & (normals[:, 2] >= np.linalg.norm(normals, axis=1) * .70710678)]
        heights = projected_heights(tree.vertices[faces], xy)
        for z in heights[np.isfinite(heights) & (heights >= lower - 1e-7) & (heights <= upper + 1e-7)]:
            if best is None or (z > best[0]):
                best = float(z), key
    return best


def rests_on(check, item, supports, geometry):
    mesh = geometry.mesh(item)
    placement = item[TRANSFORM]
    band = check.get("contact_band_cm", BOTTOM_TOLERANCE_CM)
    tol = check.get("tolerance_cm", 1)
    if local := check.get("contact_points_cm"):
        t = placement["translation"]
        points = np.asarray(local) @ game_rotation_matrix(placement).T + [t[k] for k in "xyz"]
        method = "explicit_local_contacts"
    else:
        points = contact_points(world_vertices(mesh, placement), band)
        method = "lowest_native_vertices"
    trees = surface_index(supports, geometry)
    highest = check.get("max_surface_delta_cm", max(5, tol))
    window = check.get("surface_z_range_cm", (-np.inf, np.inf))
    missing = 0
    max_lift = max_pen = 0.
    worst, worst_score = None, -1.
    heights, contacts = [], []
    for point in points:
        hit = surface_hit(trees, point[:2], window[0], min(window[1], point[2] + highest), upward=True)
        if hit is None:
            missing += 1
            score = np.inf
            row = {"point_cm": point.tolist(), "support_id": None, "gap_cm": None}
        else:
            z, key = hit
            gap = float(point[2] - z)
            heights.append(gap)
            score = abs(gap)
            max_lift, max_pen = max(max_lift, gap), max(max_pen, -gap)
            row = {"point_cm": point.tolist(), "support_id": key, "surface_z_cm": z, "gap_cm": gap}
        if check.get("details"):
            contacts.append(row)
        if score > worst_score:
            worst, worst_score = row, score
    return {"status": "pass" if not missing and max(max_lift, max_pen) <= tol + 1e-7 else "fail",
            "coverage": "complete", "method": method, "contact_vertex_band_cm": band,
            "tolerance_cm": tol, "contact_count": len(points), "unsupported_count": missing,
            "max_lift_cm": max_lift, "max_penetration_cm": max_pen, "worst": worst,
            **({"contacts": contacts} if check.get("details") else {}),
            "suggested_delta_z_cm": -min(heights) if not missing and max(heights) - min(heights) <= tol else None}


def overhead(check, surfaces, geometry):
    from .route_measurement import _stations

    tree = surface_index(surfaces, geometry)
    points = np.asarray(check["points_cm"])
    step, width = check.get("step_cm", 50), check["width_cm"]
    lower, upper = check["height_range_cm"]
    total = covered = gap_run = max_gap_run = 0
    first = gap_start = longest_gap = None
    samples = []
    for leg, distance, point, _, across, _, _, offsets in _stations(points, step, width):
        station_covered = True
        for offset in offsets:
            probe = point[:2] + across * offset
            hit = surface_hit(tree, probe, point[2] + lower, point[2] + upper, upward=False)
            total += 1
            if check.get("details"):
                samples.append({"point_cm": [*probe.tolist(), float(point[2])], "leg": leg,
                                "distance_cm": float(distance), "roof_id": None if hit is None else hit[1],
                                "hit_z_cm": None if hit is None else hit[0]})
            if hit is not None:
                covered += 1
            else:
                station_covered = False
                if first is None:
                    first = {"point_cm": [*probe.tolist(), float(point[2])], "distance_cm": float(distance)}
        if station_covered:
            gap_run, gap_start = 0, None
        else:
            if gap_start is None:
                gap_start = float(distance)
            gap_run += 1
            if gap_run > max_gap_run:
                max_gap_run = gap_run
                longest_gap = [gap_start, float(distance)]
    fraction = covered / total
    return {"status": "pass" if fraction >= check["min_fraction"] else "fail", "coverage": "complete",
            "method": "sampled_vertical_triangle_intersections", "step_cm": step,
            "sample_count": total, "covered_count": covered, "covered_fraction": fraction,
            "min_fraction": check["min_fraction"], "longest_uncovered_run_stations": max_gap_run,
            "longest_uncovered_run_cm": longest_gap, "first_miss": first,
            **({"samples": samples} if check.get("details") else {})}
