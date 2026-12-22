"""Measure native local reference points; witness tests use actual triangles."""
from math import acos, atan2, ceil, degrees, floor
import math

import numpy as np

from . import cli_protocol as cli
from .game_space import SPACE, TRANSFORM, game_rotation_matrix, transform_cm
from .placement_geometry import world_vertices
from .resources import file_sha256
from .triangle_index import TriangleIndex


def snapshot(geometry, expected=None):
    cli.archive_input(geometry.meshes, "--meshes", machine=True)
    sha = file_sha256(geometry.meshes)
    if expected is not None and expected != sha:
        raise cli.CliError(cli.RESOURCE, "mesh_snapshot_mismatch", "Geometry archive revision differs.",
                           "Use the pinned mesh ZIP or remeasure the reference points.", path=geometry.meshes,
                           current_sha256=sha, expected_sha256=expected)
    return sha


def native_anchor(mesh, selector):
    if not len(mesh.vertices) or not np.isfinite(mesh.vertices).all():
        raise ValueError("The native mesh has no finite vertices.")
    if "point_cm" in selector:
        return np.asarray(selector["point_cm"], dtype=float), selector.get("normal")
    face = selector["face"]
    axis, positive = "XYZ".index(face[1]), face[0] == "+"
    lo, hi = mesh.vertices.min(0).astype(float) * 100, mesh.vertices.max(0).astype(float) * 100
    point = (lo + hi) / 2
    point[axis] = hi[axis] if positive else lo[axis]
    normal = np.zeros(3)
    normal[axis] = 1 if positive else -1
    return point, normal


def anchor(mesh, item, selector):
    t = item[TRANSFORM]
    local, normal = native_anchor(mesh, selector)
    matrix = game_rotation_matrix(t)
    origin = np.array([t["translation"][d] for d in "xyz"])
    if not np.isfinite(matrix).all() or not np.isfinite(origin).all():
        raise ValueError("A geometric joint needs a finite native pose.")
    if normal is not None:
        normal = np.asarray(normal, dtype=float)
        normal /= np.max(np.abs(normal))
        try:
            normal = np.linalg.solve(matrix.T, normal)
        except np.linalg.LinAlgError as exc:
            raise ValueError("A geometric joint needs nonzero local scale.") from exc
        length = np.linalg.norm(normal)
        if not np.isfinite(length) or length == 0:
            raise ValueError("The pose cannot transform this local normal.")
        normal /= length
    point = origin + matrix @ local
    if not np.isfinite(point).all():
        raise ValueError("The pose cannot transform this local point.")
    return point, normal


def angle_error(a, b):
    return None if a is None or b is None else degrees(acos(float(np.clip((-a) @ b, -1, 1))))


def frame(pa, pb, gap, angle):
    return {"coordinate_space": SPACE, "units": "cm", "a_point_cm": pa.tolist(), "b_point_cm": pb.tolist(),
            "expected_gap_cm": gap, "normal_error_deg": angle, "client_collision": "unknown"}


def align(operation, item, target, geometry):
    revision = snapshot(geometry, operation.get("mesh_sha256"))
    a_mesh, b_mesh = geometry.mesh(target), geometry.mesh(item)
    pa, na = anchor(a_mesh, target, operation["to"])
    pb, nb = anchor(b_mesh, item, operation["from"])
    angle = angle_error(na, nb)
    allowed = operation.get("angle_tolerance_deg", .5)
    if angle is not None and angle > allowed + 1e-9:
        raise cli.CliError(cli.FINDINGS, "attach_orientation", f"Opposing normals differ by {angle:.4g}°.",
                           "Supply the child's explicit rotation so the two outward normals oppose.",
                           instance_id=item["id"])
    gap = operation.get("gap_cm", 0)
    offset = game_rotation_matrix(target[TRANSFORM]) @ operation.get("offset_cm", [0, 0, 0])
    desired = pa + offset + (gap * na if na is not None else 0)
    item[TRANSFORM]["translation"].update(zip("xyz", (desired - pb).tolist(), strict=True))
    snapshot(geometry, revision)
    return {**frame(pa, desired, gap, angle), "id": item["id"], "anchor_id": target["id"],
            "mesh_sha256": revision, "method": "native_reference_alignment", "surface_contact": "unverified",
            TRANSFORM: item[TRANSFORM]}


def measure(check, a, b, geometry):
    revision = snapshot(geometry, check.get("mesh_sha256"))
    a_mesh, b_mesh = geometry.mesh(a), geometry.mesh(b)
    pa, na = anchor(a_mesh, a, check["a"])
    pb, nb = anchor(b_mesh, b, check["b"])
    angle = angle_error(na, nb)
    expected = check.get("expected_gap_cm", 0)
    offset = game_rotation_matrix(a[TRANSFORM]) @ check.get("offset_cm", [0, 0, 0])
    delta = pb - pa - offset
    if na is None:
        gap = gap_error = None
        tangent = float(np.linalg.norm(delta))
        correction = -delta
    else:
        gap = float(delta @ na)
        gap_error = gap - expected
        tangent = float(np.linalg.norm(delta - gap * na))
        correction = expected * na - delta
    tol, angle_limit = check.get("tolerance_cm", 1), check.get("angle_tolerance_deg", .5)
    fits = (gap_error is None or abs(gap_error) <= tol + 1e-9) and tangent <= tol + 1e-9
    fits &= angle is None or angle <= angle_limit + 1e-9
    result = {**frame(pa, pb, expected, angle), "a": a["id"], "b": b["id"], "mesh_sha256": revision,
              "method": "transformed_native_references", "surface_contact": "unverified",
              "signed_gap_cm": None if na is None else float((pb - pa) @ na),
              "offset_adjusted_gap_cm": gap, "gap_error_cm": gap_error, "in_plane_error_cm": tangent,
              "suggested_b_translation_delta_cm": correction.tolist(),
              "tolerance_cm": tol, "angle_tolerance_deg": angle_limit, "coverage": "complete"}
    if "surface_check_cm" in check:
        limit = check["surface_check_cm"]
        distances = []
        for item, mesh, point in ((a, a_mesh, pa + offset), (b, b_mesh, pb)):
            tree = TriangleIndex(world_vertices(mesh, item[TRANSFORM]), mesh.triangles)
            _, _, _, distance = tree.find_nearest(point)
            if distance is None:
                raise ValueError("No non-degenerate native triangle for the joint witness.")
            distances.append(distance)
        witness = max(distances) <= limit + 1e-9
        fits &= witness
        result.update(surface_contact="not_claimed",
                      witness={"method": "distance_to_native_triangles", "tolerance_cm": limit,
                               "a_distance_cm": distances[0], "b_distance_cm": distances[1], "within": witness})
    snapshot(geometry, revision)
    result["status"] = "pass" if fits else "fail"
    return result


def solve_span(operation, item, targets, geometry, profile):
    revision = snapshot(geometry, operation.get("mesh_sha256"))
    target_refs = [anchor(geometry.mesh(row), row, sel) for row, sel in zip(targets, operation["to"], strict=True)]
    (a, _), (b, _) = target_refs
    delta = b - a
    axis = "XYZ".index(operation["stretch"]["axis"])
    vertical = axis == 2
    distance = abs(float(delta[2])) if vertical else math.hypot(*delta[:2])
    tol = operation.get("tolerance_cm", .1)
    if vertical and (not np.isfinite(delta).all() or distance <= 1e-9 or math.hypot(*delta[:2]) > 1e-7):
        raise cli.CliError(cli.FINDINGS, "span_not_vertical", "Targets must share XY and differ along world Z.",
                           "Choose vertically aligned references; span never pitches or rolls the support.")
    if not vertical and (not math.isfinite(distance) or distance <= 1e-9 or abs(delta[2]) > tol):
        raise cli.CliError(cli.FINDINGS, "span_not_horizontal", "Targets must define a nonzero horizontal span.",
                           "Choose distinct supports at the same game Z; span does not pitch or tilt the object.")
    mesh = geometry.mesh(item)
    source_refs = [native_anchor(mesh, sel) for sel in operation["from"]]
    (first, _), (second, _) = source_refs
    if vertical:
        for (_, world), (_, native) in zip(target_refs, source_refs, strict=True):
            for normal in (world, native):
                if normal is not None and math.hypot(*normal[:2]) > abs(normal[2]) * 1e-8:
                    raise cli.CliError(cli.FINDINGS, "span_tilted_surface", "An oriented vertical endpoint has a tilted or horizontal normal.",
                                       "Choose horizontal bearing faces, or explicit un-oriented reference points.")
    local = second - first
    if not np.isfinite(local).all() or abs(local[axis]) <= 1e-9 or any(abs(local[i]) > 1e-9 for i in range(3) if i != axis):
        raise ValueError("Span anchors must differ only along the selected nonzero local stretch axis.")
    if vertical and (local[axis] < 0) != (delta[2] < 0):
        raise cli.CliError(cli.FINDINGS, "span_reversed_vertical", "Ordered local and world Z directions disagree.",
                           "Reverse one reference pair explicitly; span uses positive scale and does not flip the asset.")
    requested = distance / abs(local[axis])
    if not math.isfinite(requested):
        raise ValueError("Span needs a finite scale.")
    scale = [item[TRANSFORM]["scale3D"][d] for d in "xyz"]
    lo, hi = operation["stretch"]["range"]
    precision = int(profile.get("scale_decimal_places", 2))
    step = 10**precision
    low_grid = max(lo, float(profile.get("scale_min", .1))) * step
    high_grid = hi * step
    if not math.isfinite(low_grid) or not math.isfinite(high_grid):
        raise ValueError("Span scale limits exceed finite profile precision.")
    lower = ceil(low_grid - 1e-9) / step
    upper = floor(high_grid + 1e-9) / step
    if lower > upper:
        raise ValueError("Span scale range has no value at the selected profile precision.")
    factor = min(upper, max(lower, round(requested, precision)))
    residual = distance - abs(local[axis]) * factor
    if abs(residual) > tol + 1e-9:
        raise cli.CliError(cli.FINDINGS, "span_length_unavailable",
                           f"Allowed scale leaves a signed length residual of {residual:+.6g} cm.",
                           "Choose a different asset length or explicitly change the allowed stretch range.",
                           instance_id=item["id"])
    scale[axis] = factor
    yaw = (operation["yaw_deg"] if vertical else
           degrees(atan2(delta[1], delta[0])) - 90 * axis - (180 if local[axis] < 0 else 0))
    placement = transform_cm([0, 0, 0], yaw, scale)
    matrix = game_rotation_matrix(placement)
    translation = a - matrix @ first
    placement["translation"].update(zip("xyz", translation.tolist(), strict=True))
    errors = [float(np.linalg.norm(translation + matrix @ point - target))
              for point, target in zip((first, second), (a, b), strict=True)]
    if not all(map(math.isfinite, errors)) or max(errors) > tol + 1e-9:
        raise cli.CliError(cli.FINDINGS, "span_end_error", f"End error after quantization: {max(errors):.6g} cm.",
                           "Choose different references, a compatible asset or a larger explicit tolerance.")
    item[TRANSFORM] = placement
    snapshot(geometry, revision)
    return {"id": item["id"], "coordinate_space": SPACE, "method": "vertical_fixed_yaw_span" if vertical else "horizontal_single_axis_span",
            "mesh_sha256": revision, "end_errors_cm": errors, "requested_scale": requested,
            "scale_axis": operation["stretch"]["axis"], TRANSFORM: placement}
