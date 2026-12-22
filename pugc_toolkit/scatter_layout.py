"""Bounded, repeatable static assembly scattering in game centimetres."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from math import cos, radians, sin

from . import cli_protocol as cli
from .game_space import TRANSFORM
from .ugc_validation import finite

ALGORITHM = "pugc-scatter/1"
MAX_COPIES = 128
MAX_TRIALS = 4096
MAX_REQUEST_TRIALS = 8192
MAX_PARTS = 128
MAX_TRIANGLES = 24_000
MAX_COORD_CM = 1_000_000


class ScatterExhausted(cli.CliError):
    def __init__(self, label, path, summary, *, status=cli.FINDINGS):
        super().__init__(status, "scatter_exhausted", "The bounded scatter did not place every requested copy.",
                         "Adjust the explicit area, spacing, exclusions, geometry or attempt budget.",
                         path=path, field=label)
        self.summary = summary


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _bounded(value, limit=MAX_COORD_CM):
    return finite(value) and abs(value) <= limit


def _vector(value, size):
    return isinstance(value, list) and len(value) == size and all(map(_bounded, value))


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _intersects(a, b, c, d):
    if (min(a[0], b[0]) > max(c[0], d[0]) or min(c[0], d[0]) > max(a[0], b[0])
            or min(a[1], b[1]) > max(c[1], d[1]) or min(c[1], d[1]) > max(a[1], b[1])):
        return False
    return _cross(a, b, c) * _cross(a, b, d) <= 0 and _cross(c, d, a) * _cross(c, d, b) <= 0


def spec(op, assemblies):
    """Validate author controls without reading assets or generating a point."""
    required = {"op", "id", "assembly", "polygon_cm", "count", "seed", "min_distance_cm", "support"}
    if not required <= op.keys() or op.keys() - required - {"exclude", "max_attempts", "yaw_deg", "yaw_range_deg"}:
        raise ValueError("Scatter requires id, assembly, polygon_cm, count, seed, min_distance_cm and support.")
    if not isinstance(op["id"], str) or not op["id"]:
        raise ValueError("Scatter id must be a nonempty prefix.")
    assembly = op["assembly"]
    if not isinstance(assembly, str) or assembly not in assemblies or not 1 <= len(assemblies[assembly]) <= MAX_PARTS:
        raise ValueError(f"Choose a named local assembly with 1–{MAX_PARTS} parts.")
    if not _integer(op["count"], 1, MAX_COPIES) or not _integer(op["seed"], 0, 2**63 - 1):
        raise ValueError(f"Scatter needs 1–{MAX_COPIES} copies and a nonnegative 63-bit integer seed.")
    trial_limit = op.get("max_attempts", MAX_TRIALS)
    if not _integer(trial_limit, 1, MAX_TRIALS):
        raise ValueError(f"max_attempts must be 1–{MAX_TRIALS}.")
    if not _bounded(op["min_distance_cm"]) or op["min_distance_cm"] < 0:
        raise ValueError("min_distance_cm must be a bounded nonnegative XY distance.")
    if op["support"] not in ("terrain", "water"):
        raise ValueError("Scatter supports terrain or water.")
    if "yaw_deg" in op and "yaw_range_deg" in op:
        raise ValueError("Set a fixed yaw_deg or a seeded yaw_range_deg, not both.")
    yaw = op.get("yaw_range_deg", [op.get("yaw_deg", 0)] * 2)
    if not _vector(yaw, 2) or yaw[0] > yaw[1]:
        raise ValueError("Expected finite increasing yaw range endpoints in degrees.")
    polygon = op["polygon_cm"]
    if not isinstance(polygon, list) or not 3 <= len(polygon) <= 129 or not all(_vector(point, 2) for point in polygon):
        raise ValueError("Use 3–128 bounded xy vertices (one optional closing point).")
    if polygon[0] == polygon[-1]:
        polygon = polygon[:-1]
    if not 3 <= len(polygon) <= 128 or len({tuple(point) for point in polygon}) != len(polygon):
        raise ValueError("Polygon vertices must be distinct.")
    edges = list(zip(polygon, polygon[1:] + polygon[:1], strict=True))
    if (sum(a[0] * b[1] - a[1] * b[0] for a, b in edges) == 0
            or any(_intersects(*a, *b) for i, a in enumerate(edges) for j, b in enumerate(edges[i + 2:], i + 2)
                   if i != 0 or j != len(edges) - 1)):
        raise ValueError("Polygon must be a simple nonzero-area ring.")
    exclusions = op.get("exclude", [])
    if (not isinstance(exclusions, list) or len(exclusions) > 64
            or any(not isinstance(row, dict) or row.keys() != {"bounds_cm"} or not _vector(row["bounds_cm"], 4)
                   or row["bounds_cm"][0] >= row["bounds_cm"][2] or row["bounds_cm"][1] >= row["bounds_cm"][3]
                   for row in exclusions)):
        raise ValueError("Use up to 64 nonempty exclusion boxes [xmin,ymin,xmax,ymax].")
    return polygon, [row["bounds_cm"] for row in exclusions], yaw, trial_limit


def trial_budget(operations):
    return sum(op.get("max_attempts", MAX_TRIALS) for op in operations
               if isinstance(op, dict) and op.get("op") == "scatter"
               and _integer(op.get("max_attempts", MAX_TRIALS), 1, MAX_TRIALS))


def random_values(seed, operation, slot, attempt):
    """Three independent 53-bit fractions, keyed without a process-global RNG."""
    key = json.dumps([ALGORITHM, seed, operation, slot, attempt], ensure_ascii=True, separators=(",", ":"))
    digest = sha256(key.encode("ascii")).digest()
    return tuple((int.from_bytes(digest[index:index + 8], "big") >> 11) / 2**53 for index in (0, 8, 16))


@dataclass
class _Part:
    projection: object
    triangles: object
    lower_z: float
    upper_z: float


def _shape(triangle):
    from shapely.geometry import MultiPoint

    return MultiPoint(triangle[:, :2]).convex_hull


def _prepare(parts, geometry, profile, allowed_ids, path):
    import numpy as np
    from shapely import union_all
    from .placement_geometry import world_vertices

    allowed = set(allowed_ids) if allowed_ids is not None else None
    prepared = []
    total = 0
    for label, part in parts:
        oid = part["objectId"]
        if (profile["objects"].get(str(oid), {}).get("type") != "Prop"
                or allowed is not None and oid not in allowed):
            raise cli.CliError(cli.INVALID, "scatter_static_only", f"Model {oid} is not an allowed static prop.",
                               "Choose a supported static assembly.", path=path, field=label)
        mesh = geometry.mesh(part)
        total += len(mesh.triangles)
        if total > MAX_TRIANGLES:
            raise cli.CliError(cli.INVALID, "scatter_geometry_limit", f"Assembly exceeds {MAX_TRIANGLES} mesh triangles.",
                               "Use a smaller or less detailed scattering assembly.", path=path, field=label)
        points = world_vertices(mesh, part[TRANSFORM])
        if not np.isfinite(points).all() or np.abs(points).max() > MAX_COORD_CM:
            raise cli.CliError(cli.INVALID, "scatter_invalid_geometry", "Geometry exceeds finite bounded local space.",
                               "Use calibrated native mesh coordinates and transforms.", path=path, field=label)
        triangles = points[mesh.triangles]
        projection = union_all([_shape(triangle) for triangle in triangles])
        if projection.is_empty:
            raise cli.CliError(cli.RESOURCE, "scatter_geometry_unavailable", "Mesh has no usable projection.",
                               "Supply complete static render geometry.", path=path, field=label)
        prepared.append(_Part(projection, triangles, float(triangles[..., 2].min()),
                              float(triangles[..., 2].max())))
    return prepared


def _overlaps(a, b, lift_a, lift_b):
    # Intersect conservative per-part prisms. Disjoint prisms prove disjoint
    # geometry, while an overlap need not be a full 3D triangle intersection.
    return any(p.lower_z + lift_a <= q.upper_z + lift_b and q.lower_z + lift_b <= p.upper_z + lift_a
               and p.projection.intersects(q.projection) for p in a for q in b)


def plan(op, assemblies, geometry, profile, allowed_ids=None, *, path=None, label=None):
    """Find all requested stations or fail before any generated operation is applied."""
    try:
        from shapely import union_all
        from shapely.affinity import affine_transform
        from shapely.geometry import Polygon, box
        import numpy as np
    except ImportError as exc:
        raise cli.CliError(cli.RESOURCE, "scatter_geometry_dependencies_missing", str(exc),
                           "Install the Toolkit with the [scatter] extra.", path=path, field=label) from exc
    from .scatter_terrain import TerrainBudget, TerrainSurface

    polygon, exclusions, yaw_range, limit = spec(op, assemblies)
    area = Polygon(polygon)
    if not area.is_valid:
        raise cli.CliError(cli.INVALID, "invalid_scatter_polygon", "The polygon boundary is not simple.",
                           "Use a simple polygon without touching or folded edges.", path=path, field=label)
    exclusions = [box(*bounds) for bounds in exclusions]
    prepared = _prepare(assemblies[op["assembly"]], geometry, profile, allowed_ids, path)
    xmin, ymin, xmax, ymax = area.bounds
    surface = TerrainSurface(geometry.base_level, area.bounds) if op["support"] == "terrain" else None
    minimum = op["min_distance_cm"] ** 2
    accepted, occupied, rejected, examples = [], [], Counter(), []
    tried = 0
    for slot in range(op["count"]):
        attempt = 0
        while tried < limit:
            u, v, w = random_values(op["seed"], op["id"], slot, attempt)
            x, y = xmin + (xmax - xmin) * u, ymin + (ymax - ymin) * v
            yaw = yaw_range[0] + (yaw_range[1] - yaw_range[0]) * w
            tried += 1
            reason = None
            if any((x - other[1][0]) ** 2 + (y - other[1][1]) ** 2 < minimum for other in accepted):
                reason = "center_distance"
            else:
                cs, sn = cos(radians(yaw)), sin(radians(yaw))
                pose = (cs, -sn, sn, cs, x, y)
                projections = [affine_transform(part.projection, pose) for part in prepared]
                footprint = union_all(projections)
                if not area.covers(footprint):
                    reason = "outside_polygon"
                elif any(zone.intersects(footprint) for zone in exclusions):
                    reason = "exclusion"
                else:
                    if surface is None:
                        from .base_level import WATER_Z_M

                        lift = WATER_Z_M * 100 - min(part.lower_z for part in prepared)
                    else:
                        try:
                            rotation = np.array([[cs, sn, 0], [-sn, cs, 0], [0, 0, 1]], dtype=float)
                            lift = surface.seat([part.triangles @ rotation + [x, y, 0] for part in prepared], footprint)
                        except TerrainBudget:
                            rejected["terrain_work_limit"] += 1
                            tried_count = {"requested": op["count"], "placed": len(accepted), "attempts": tried,
                                           "max_attempts": limit, "reasons": dict(rejected), "examples": examples}
                            raise ScatterExhausted(label, path, tried_count) from None
                    if lift is None:
                        reason = "terrain_uncovered"
                    else:
                        world_parts = [_Part(projection, None, part.lower_z, part.upper_z)
                                       for projection, part in zip(projections, prepared, strict=True)]
                        if any(footprint.intersects(other[0]) and _overlaps(world_parts, other[1], lift, other[2])
                               for other in occupied):
                            reason = "copy_overlap"
                        else:
                            occupied.append((footprint, world_parts, lift))
                            accepted.append((slot, [x, y, lift], yaw, attempt))
                            break
            rejected[reason] += 1
            if len(examples) < 6 and reason not in {row["reason"] for row in examples}:
                examples.append({"slot": slot, "try": attempt, "reason": reason, "at_xy_cm": [round(x, 2), round(y, 2)],
                                 "yaw_deg": round(yaw, 2)})
            attempt += 1
        else:
            summary = {"requested": op["count"], "placed": len(accepted), "attempts": tried, "max_attempts": limit,
                       "reasons": dict(rejected), "examples": examples}
            raise ScatterExhausted(label, path, summary,
                                   status=cli.RESOURCE if rejected["terrain_uncovered"] else cli.FINDINGS)
    return accepted
