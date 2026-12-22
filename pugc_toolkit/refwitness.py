"""Check user-selected surfaces and voids against complete native geometry at the same fixed world coordinates."""

from bisect import bisect_right
import json
from math import isfinite
from pathlib import Path
from .refscene import numpy


def _number(x):
    return type(x) in (float, int) and isfinite(x)


def _rays(spec):
    if (
        not isinstance(spec, dict)
        or set(spec) != {"schema", "rays"}
        or type(spec["schema"]) is not int
        or spec["schema"] != 1
    ):
        raise ValueError("Expected witness schema 1 with a rays array.")
    rays = spec["rays"]
    ids = set()
    if not isinstance(rays, list) or not 1 <= len(rays) <= 256:
        raise ValueError("Use 1–256 explicit finite line segments.")
    for r in rays:
        if not isinstance(r, dict) or set(r) - {
            "id",
            "axis",
            "direction",
            "start_cm",
            "length_cm",
            "expect",
            "tolerance_cm",
        }:
            raise ValueError("Unexpected witness fields.")
        name = r.get("id")
        start = r.get("start_cm")
        axis = r.get("axis")
        length = r.get("length_cm")
        direction = r.get("direction")
        axis_ok = axis in ("+X", "-X", "+Y", "-Y", "+Z", "-Z") and "direction" not in r
        dir_ok = (
            "axis" not in r
            and isinstance(direction, list)
            and len(direction) == 3
            and all(_number(x) and abs(x) <= 1e8 for x in direction)
            and any(abs(x) > 1e-12 for x in direction)
        )
        if not isinstance(name, str) or not name or len(name) > 120 or name in ids:
            raise ValueError("Ray IDs must be unique, nonempty strings.")
        ids.add(name)
        if (
            not (axis_ok or dir_ok)
            or not isinstance(start, list)
            or len(start) != 3
            or not all(_number(x) for x in start)
            or not _number(length)
            or not 0 < length <= 1e8
        ):
            raise ValueError(f"Invalid finite ray {name}.")
        if r.get("expect") == "surface":
            if not _number(r.get("tolerance_cm")) or r["tolerance_cm"] < 0:
                raise ValueError(
                    "Surface rays need an explicit nonnegative tolerance_cm."
                )
        elif r.get("expect") != "clear" or "tolerance_cm" in r:
            raise ValueError(
                "Use expect=surface (with tolerance) or clear (without tolerance)."
            )
    return rays


def _index(chunks):
    from .triangle_index import TriangleIndex

    np = numpy()
    ts = np.concatenate([t for t, name in chunks])
    ends = np.cumsum([len(t) for t, name in chunks]).tolist()
    return (
        TriangleIndex(ts.reshape(-1, 3), np.arange(3 * len(ts)).reshape(-1, 3)),
        ends,
        [n for t, n in chunks],
    )


def _hit(state, start, direction, length):
    index, ends, labels = state
    point, _, tri, distance = index.ray_cast(start, direction, length)
    if tri is None:
        return None
    return {
        "id": labels[bisect_right(ends, tri)],
        "point_cm": point.round(5).tolist(),
        "distance_cm": round(distance, 5),
    }


def check(ref, map_path, mesh_path, spec):
    from .refviews import native

    np = numpy()
    rays = _rays(spec)
    mesh, ident = native(map_path, mesh_path, label_instances=True)
    source = _index(
        [(np.asarray(p["vertices_cm"])[p["faces"]], p["id"]) for p in ref["parts"]]
    )
    saved = _index(mesh)
    rows = []
    for r in rays:
        if "axis" in r:
            direction = np.zeros(3)
            direction["XYZ".index(r["axis"][1])] = 1 if r["axis"][0] == "+" else -1
        else:
            direction = np.asarray(r["direction"], float)
            direction /= np.linalg.norm(direction)
        a = _hit(source, r["start_cm"], direction, r["length_cm"])
        b = _hit(saved, r["start_cm"], direction, r["length_cm"])
        delta = (
            round(b["distance_cm"] - a["distance_cm"], 5)
            if a is not None and b is not None
            else None
        )
        valid = a is None if r["expect"] == "clear" else a is not None
        ok = valid and (
            (b is None)
            if r["expect"] == "clear"
            else delta is not None and abs(delta) <= r["tolerance_cm"]
        )
        rows.append(
            {
                **r,
                "reference": a,
                "native": b,
                "native_minus_reference_distance_cm": delta,
                "status": "invalid_reference_expectation"
                if not valid
                else ("pass" if ok else "failed_native"),
            }
        )
    return {
        "geometry_sha256": ref["geometry_sha256"],
        **ident,
        "passed": all(x["status"] == "pass" for x in rows),
        "pass_count": sum(x["status"] == "pass" for x in rows),
        "total": len(rows),
        "witnesses": rows,
        "coverage": "Two-sided first mesh intersection within each explicit common ray, not game collision. A clear check is a line, not a swept player volume. No site terrain is included.",
    }


def load_spec(path):
    path = Path(path)
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Witness specification exceeds 2 MiB.")
    return json.loads(path.read_bytes())
