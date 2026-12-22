"""Plan deterministic assembly stations in game centimetres. No expressions or generated code."""
from bisect import bisect_right
from math import atan2, cos, degrees, floor, hypot, isclose, radians, sin

from .ugc_validation import finite

LIMIT = 10_000


def _xyz(value):
    return isinstance(value, list) and len(value) == 3 and all(map(finite, value))


def _ring(ring, align, side, budget):
    if (not isinstance(ring, dict) or set(ring) - {"center_cm", "radius_cm", "count", "start_deg", "sweep_deg"}
            or not _xyz(ring.get("center_cm")) or not finite(ring.get("radius_cm")) or ring["radius_cm"] <= 0
            or type(ring.get("count")) is not int or not 1 <= ring["count"] <= budget
            or not finite(ring.get("start_deg", 0)) or not finite(ring.get("sweep_deg", 360))
            or not 0 < abs(ring.get("sweep_deg", 360)) <= 360
            or align not in ("fixed", "tangent", "inward", "outward") or side != 0):
        raise ValueError("Invalid ring: positive radius/count within station budget, nonzero sweep <= 360°, no lateral offset.")
    n, radius = ring["count"], ring["radius_cm"]
    start, sweep = ring.get("start_deg", 0) % 360, ring.get("sweep_deg", 360)
    divisor = n if abs(sweep) == 360 else max(1, n - 1)
    cx, cy, cz = ring["center_cm"]
    for index in range(n):
        angle = start + sweep * index / divisor
        theta = radians(angle)
        yaw = {"fixed": 0, "tangent": angle + (90 if sweep > 0 else -90),
               "outward": angle, "inward": angle + 180}[align]
        yield [cx + radius * cos(theta), cy + radius * sin(theta), cz], yaw, {"angle_deg": angle}


def _path(path, align, side, budget):
    if (not isinstance(path, dict) or set(path) != {"points_cm", "step_cm"}
            or not isinstance(path["points_cm"], list) or not 2 <= len(path["points_cm"]) <= LIMIT
            or not finite(path["step_cm"]) or path["step_cm"] <= 0
            or not all(map(_xyz, path["points_cm"])) or align not in ("fixed", "tangent")):
        raise ValueError("Path needs distinct consecutive XYZ points, a positive step and fixed/tangent alignment.")
    points, step = path["points_cm"], path["step_cm"]
    ends, directions = [0.], []
    for a, b in zip(points, points[1:]):
        dx, dy = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
        length = hypot(dx, dy)
        if not finite(length) or length <= 0 or abs(side) > length / 2:
            raise ValueError("Duplicate/invalid XY point or a lateral offset longer than half a segment.")
        unit = dx / length, dy / length
        if side and directions and isclose(sum(u*v for u,v in zip(directions[-1],unit)), -1, abs_tol=1e-10):
            raise ValueError("A lateral lane is undefined at a 180-degree reversal.")
        directions.append(unit)
        ends.append(ends[-1] + length)
    ratio = ends[-1] / step
    if not finite(ratio) or ratio >= budget:
        raise ValueError("Path exceeds the remaining station budget.")
    for i in range(floor(ratio) + 1):
        distance = i * step
        j = min(bisect_right(ends, distance) - 1, len(directions) - 1)
        f = (distance - ends[j]) / (ends[j+1] - ends[j])
        tx, ty = directions[j]
        point = [a*(1-f) + b*f for a, b in zip(points[j], points[j+1])]
        point[0] -= side*ty
        point[1] += side*tx
        yaw = degrees(atan2(ty, tx)) if align == "tangent" else 0
        yield point, yaw, {"distance_cm": distance}


def _profile(curve, variants, names, n):
    if (not isinstance(curve, dict) or set(curve) != {"part", "field", "keys"} or curve["field"] != "offset_z_cm"
            or not isinstance(curve["part"], str) or not curve["part"] or not isinstance(curve["keys"], list)
            or not 1 <= len(curve["keys"]) <= LIMIT
            or any(not isinstance(k, list) or len(k) != 2 or type(k[0]) is not int or not finite(k[1])
                   for k in curve["keys"])):
        raise ValueError("Profile needs one part, offset_z_cm and [slot,value] keys.")
    keys = curve["keys"]
    indices = [i for i, _ in keys]
    if indices[0] != 0 or indices[-1] != n-1 or any(a >= b for a,b in zip(indices,indices[1:])):
        raise ValueError("Profile indices must strictly increase and cover both ends.")
    if any(curve["part"] not in names[name] for name in set(variants)):
        raise ValueError("Profile part must exist in every variant.")

    def height(i):
        j = bisect_right(indices, i) - 1
        a, z = keys[j]
        if j == len(keys)-1 or a == i:
            return z
        b, w = keys[j+1]
        f = (i-a) / (b-a)
        return z*(1-f) + w*f
    return height


def plan(op, names, *, budget=LIMIT):
    """Return (original slot count, kept stations, profile part). Skips do not renumber."""
    allowed = {"op", "id", "assembly", "ring", "path", "align", "yaw_deg", "skip", "variants", "profile", "lateral_cm"}
    if (not isinstance(op, dict) or set(op) - allowed or op.get("op") != "repeat"
            or not isinstance(op.get("id"), str) or not op["id"] or not isinstance(op.get("assembly"), str)
            or op["assembly"] not in names or len({"ring","path"}.intersection(op)) != 1):
        raise ValueError("Repeat needs a known assembly, nonempty ID and exactly one of ring or path.")
    variants = op.get("variants", [op["assembly"]])
    if (not isinstance(variants, list) or not 1 <= len(variants) <= LIMIT
            or any(not isinstance(v, str) or v not in names for v in variants)):
        raise ValueError("Variants must be a nonempty cycle of known local assembly names.")
    extra, side, align = op.get("yaw_deg", 0), op.get("lateral_cm", 0), op.get("align", "tangent")
    if not finite(extra) or not finite(side):
        raise ValueError("Offsets and yaw must be finite game centimetres/degrees.")
    poses = list(_ring(op["ring"], align, side, budget) if "ring" in op else _path(op["path"], align, side, budget))
    n = len(poses)
    omitted = op.get("skip", [])
    if (not isinstance(omitted, list) or any(type(i) is not int or not 0 <= i < n for i in omitted)
            or len(set(omitted)) != len(omitted)):
        raise ValueError("Skip must list unique, in-range original slot indices.")
    skip = set(omitted)
    curve = op.get("profile")
    height = _profile(curve, variants, names, n) if "profile" in op else None
    rows = []
    for i, (point, yaw, coord) in enumerate(poses):
        if i in skip:
            continue
        offset = height(i) if height else None
        if not all(map(finite, (*point, yaw+extra))) or (offset is not None and not finite(offset)):
            raise ValueError("Station math produced a nonfinite pose.")
        rows.append((i, variants[i % len(variants)], point, yaw+extra, coord, offset))
    return n, rows, curve["part"] if curve else None
