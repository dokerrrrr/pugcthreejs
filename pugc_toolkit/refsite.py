"""Reference placement diagnostic against the real native starting island."""

import math
from .refscene import numpy
from .resources import file_sha256


def site(ref, floor_cm, *, base_level=None, step_cm=150, parts=()):
    from .placement_geometry import terrain_height, terrain_path
    from . import cli_protocol as cli

    np = numpy()
    if not math.isfinite(floor_cm) or not math.isfinite(step_cm) or step_cm <= 0:
        raise ValueError(
            "Declare a finite intended floor level and a positive sampling pitch in game cm."
        )
    wanted = set(parts)
    selected = [r for r in ref["parts"] if not wanted or r["id"] in wanted]
    if not selected or wanted - {r["id"] for r in selected}:
        raise ValueError("Unknown selected reference part.")
    bounds = np.asarray([r["bounds_cm"] for r in selected])
    lo = bounds[:, 0, :2].min(0)
    hi = bounds[:, 1, :2].max(0)
    nx, ny = [max(1, math.ceil(float(x) / step_cm) + 1) for x in hi - lo]
    if nx * ny > 2048:
        raise ValueError(
            "Over 2048 site probes: use coarser --step-cm or select --part."
        )
    q = np.asarray(
        [
            (x, y)
            for x in np.linspace(lo[0], hi[0], nx)
            for y in np.linspace(lo[1], hi[1], ny)
        ]
    )
    cover = np.zeros(len(q), dtype=bool)
    # Test the projected triangles, not the external AABB (an empty courtyard matters).
    for row in selected:
        v = np.asarray(row["vertices_cm"])[:, :2]
        for a, b, c in v[row["faces"]]:
            e = b - a
            f = c - a
            det = e[0] * f[1] - e[1] * f[0]
            if abs(det) < 1e-10:
                continue
            box = np.stack((a, b, c))
            local = (
                (~cover)
                & (q >= box.min(0) - 1e-5).all(1)
                & (q <= box.max(0) + 1e-5).all(1)
            )
            if not local.any():
                continue
            d = q[local] - a
            s = (d[:, 0] * f[1] - d[:, 1] * f[0]) / det
            t = (e[0] * d[:, 1] - e[1] * d[:, 0]) / det
            ix = np.flatnonzero(local)
            cover[ix[(s >= -1e-7) & (t >= -1e-7) & (s + t <= 1 + 1e-7)]] = True
            if cover.all():
                break
        if cover.all():
            break
    if not cover.any():
        raise ValueError(
            "No projected surface hit; select a horizontal floor part or sample more densely."
        )
    terrain = terrain_path(base_level, offline=True)
    hits = []
    missing = 0
    for x, y in q[cover]:
        try:
            z = float(terrain_height(terrain, x, y))
        except cli.CliError as exc:
            if exc.diagnostic["code"] != "terrain_uncovered":
                raise
            missing += 1
            continue
        hits.append((z, float(x), float(y)))
    if not hits:
        raise ValueError(
            "No selected footprint sample lies on the provided island terrain."
        )
    mn = min(hits)
    mx = max(hits)
    above = sum(z > floor_cm + 0.001 for z, _, _ in hits)
    return {
        "geometry_sha256": ref["geometry_sha256"],
        "base_level_sha256": file_sha256(terrain),
        "part_ids": sorted(wanted) if wanted else "all",
        "floor_cm": floor_cm,
        "max_pitch_cm": step_cm,
        "grid_shape": [nx, ny],
        "footprint_samples": int(cover.sum()),
        "covered_samples": len(hits),
        "uncovered": missing,
        "terrain_min_cm": mn[0],
        "terrain_max_cm": mx[0],
        "max_at_cm": [mx[1], mx[2], mx[0]],
        "relief_cm": mx[0] - mn[0],
        "above_floor_samples": above,
        "suggested_min_raise_cm": round(max(0.0, mx[0] - floor_cm), 5)
        if not missing
        else None,
        "coverage": "Sampled triangle-projected footprint; no continuous guarantee or automatic movement. Examine high points and gaps, then choose a site/elevation before authoring.",
    }
