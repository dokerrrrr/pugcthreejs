"""Adversarial offline geometry audit of a playable sector, not a collision test."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from .refscene import numpy, read_ref
from .sector_audit_args import add_arguments
from .sector_audit_geometry import (
    Surfaces, axis_hits, clip_rays, corners, cut, make_frame, packet_hits, sample_axes,
)

_SCHEMA = "pugc.sector-audit/1"
_Z_CUTOFF = .65


def _number(value, name, *, lo=-1e10, hi=1e10):
    import math
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(f"{name} must be finite and within [{lo:g}, {hi:g}].")
    return float(value)


def _vec(values, n, name):
    np = numpy()
    if not isinstance(values, (list, tuple, np.ndarray)) or len(values) != n:
        raise ValueError(f"{name} needs {n} numbers.")
    return np.asarray([_number(float(x) if isinstance(x, np.number) else x, name) for x in values])


def _bounds(values, name):
    np = numpy()
    if isinstance(values, (list, tuple, np.ndarray)) and len(values) == 2:
        a, b = (_vec(row, 3, name) for row in values)
    else:
        a, b = np.asarray(_vec(values, 6, name)).reshape(2, 3)
    if np.any(b <= a):
        raise ValueError(f"{name} needs strictly increasing XYZ bounds.")
    return a, b


def _rows(rows, name, maximum):
    if rows is None:
        return []
    if not isinstance(rows, (list, tuple)) or len(rows) > maximum:
        raise ValueError(f"{name} must be an array of at most {maximum} entries.")
    return rows


def _id(value, ctx):
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise ValueError(f"{ctx} needs a nonempty ID (at most 120 characters).")
    return value


def _items(rows, ctx, maximum):
    seen = set()
    for row in _rows(rows, ctx, maximum):
        if not isinstance(row, dict):
            raise ValueError(f"{ctx} entries must be objects.")
        k = _id(row.get("id", row.get("name")), ctx)
        if k in seen:
            raise ValueError(f"Duplicate {ctx} ID: {k}.")
        seen.add(k)
        yield k, row


def _source(ref, frame, exclude_parts, excluded_materials):
    np = numpy()
    available = {p["id"] for p in ref["parts"]}
    missing = exclude_parts - available
    if missing:
        raise ValueError(f"Unknown excluded source part: {sorted(missing)[0]}.")
    for part in ref["parts"]:
        if part["id"] in exclude_parts or part.get("material") in excluded_materials:
            continue
        box = frame.local(corners(*part["bounds_cm"]))
        if np.any(box.min(0) > frame.high) or np.any(box.max(0) < frame.low):
            continue
        f = np.asarray(part["faces"], int)
        v = frame.local(part["vertices_cm"])
        tris = cut(v[f], frame.low, frame.high)
        if len(tris):
            yield part["id"], tris


def _native(pugc, meshes, frame, expected_pair_sha256, include_only=None):
    from . import cli_protocol as cli
    from .game_space import TRANSFORM
    from .mesh_library import MeshLibrary
    from .placement_geometry import world_vertices
    from .ugc_project import read_saved_pair

    np = numpy()
    cli.archive_input(meshes, "--meshes", machine=True)
    raw, receipt, identity = read_saved_pair(pugc, expected_pair=expected_pair_sha256)
    if identity.get("receipt_sha256") is None:
        raise ValueError("Sector audit requires the validated saved .pugc/.pugc.json pair.")
    unknown = []
    with MeshLibrary(meshes) as lib, lib.archive_snapshot() as digest:
        model_order = sorted(zip(receipt["instances"], raw["objects"], strict=True), key=lambda x: x[1]["objectId"])

        def chunks():
            for meta, record in model_order:
                if include_only is not None and meta["id"] not in include_only:continue
                oid = record["objectId"]
                mesh = lib.geometry(oid) if oid in lib.ids else None
                if mesh is None or not len(mesh.triangles):
                    unknown.append({"id": meta["id"], "objectId": oid, "origin_cm": record[TRANSFORM]["translation"], "bounds_known": False})
                    continue
                pts = frame.local(world_vertices(mesh, record[TRANSFORM]))
                if np.any(pts.min(0) > frame.high) or np.any(pts.max(0) < frame.low):
                    continue
                tri = cut(pts[mesh.triangles], frame.low, frame.high)
                yield meta["id"], tri

        measured = Surfaces.build(chunks())
    return measured, {**identity, "meshes_sha256": digest, "placements_in_saved_pair": len(receipt["instances"]), "unknown_native_mesh_count_unlocalized": len(unknown), "unknown_native_mesh_examples": unknown[:24]}


def _unknown(ref, frame, declared):
    """An unresolved pose is never a box of measured geometry."""
    np = numpy()
    explicit = []
    for key, item in _items(declared, "unknown_reference", 512):
        low, high = _bounds(item.get("bounds_cm"), f"unknown_reference {key}")
        world = corners(low, high)
        local = frame.local(world)
        if np.all(local.min(0) <= frame.high) and np.all(local.max(0) >= frame.low):
            explicit.append((key, local.min(0), local.max(0)))
    evidence = ref.get("level_evidence") or {}
    static = evidence.get("static_props") or []
    if isinstance(static, dict):
        static = static.get("placements") or static.get("rows") or static.get("instances") or []
    if not isinstance(static, list):
        static = []
    poses = inside = bounded = 0
    examples = []
    counts = Counter()
    for item in static:
        if not isinstance(item, dict):
            continue
        status = item.get("geometry_status")
        if status in {"exact", "exact_mesh", "measured_mesh", "resolved_exact_mesh", "supplied_mesh", "packed_render_mesh"}:
            continue
        poses += 1
        counts[status or "status_unreported"] += 1
        coords = item.get("origin_source", item.get("origin"))
        origin_inside = False
        if isinstance(coords, (list, tuple)) and len(coords) == 3 and frame.alignment:
            coords = frame.local(frame.source_to_game(coords))
            origin_inside = bool(np.all(coords >= frame.low) and np.all(coords <= frame.high))
            inside += origin_inside
        key = str(item.get("id", f"prop-{poses}"))
        source_box = item.get("bounds_source")
        overlaps = False
        if source_box is not None and frame.alignment:
            try:
                local = frame.local(frame.source_to_game(corners(*_bounds(source_box, key))))
            except ValueError:
                local = None
            if local is not None:
                lo, hi = local.min(0), local.max(0)
                overlaps = bool(np.all(lo <= frame.high) and np.all(hi >= frame.low))
                if overlaps:
                    explicit.append((key, lo, hi))
                    bounded += 1
        if (overlaps or origin_inside) and len(examples) < 24:
            examples.append({"id": key, "model": item.get("model"), "geometry_status": status,
                             "origin_inside": origin_inside, "bounds_overlap": overlaps})
    if len(explicit) > 512:
        raise ValueError("Sector intersects more than 512 unresolved-geometry bounds. Choose a smaller region.")
    return explicit, {"unresolved_static_prop_poses_sourcewide": poses,
                      "unresolved_static_prop_status_counts_sourcewide": dict(counts),
                      "unresolved_pose_origins_inside_sector": inside,
                      "explicit_unknown_reference_aabbs_in_sector": len(explicit) - bounded,
                      "automatic_bounds_only_aabbs_in_sector": bounded,
                      "unresolved_prop_examples_in_sector": examples,
                      "declared_unknown_boxes_are_exclusion_masks_not_geometry": True}


def _bands(items, frame):
    out = [("all", frame.low[2], frame.high[2])]
    if items:
        for key, item in _items(items, "bands", 16):
            if key == "all":
                raise ValueError("'all' is reserved for the complete sector.")
            lo = _number(item.get("min_z_cm"), "min_z_cm") - frame.origin[2]
            hi = _number(item.get("max_z_cm"), "max_z_cm") - frame.origin[2]
            if hi <= lo or lo >= frame.high[2] or hi <= frame.low[2]:
                raise ValueError(f"Band {key!r} must be increasing and intersect the sector.")
            out.append((key, max(lo, frame.low[2]), min(hi, frame.high[2])))
    return out


def _zones(items, frame):
    np = numpy()
    out = []
    for key, row in _items(items, "zones", 16):
        a, b = _bounds(row.get("bounds_cm"), f"zone {key!r}")
        box = frame.local(corners(a, b))
        if np.any(box.min(0) > frame.high) or np.any(box.max(0) < frame.low):
            raise ValueError(f"Zone {key!r} does not touch the sector.")
        out.append((key, a, b, _id(row.get("role", "detail"), "zone role")))
    return out


def _match_depths(a, b, tolerance):
    """One-to-one depth pairing, minimizing distance locally without hiding layers."""
    i = j = 0
    while i < len(a) and j < len(b):
        delta = b[j] - a[i]
        if delta > tolerance:
            yield "missing", i, None
            i += 1
        elif delta < -tolerance:
            # An extra rear face near a matched shell is not equivalent to an isolated obstruction.
            yield "extra", None, j
            j += 1
        elif j + 1 < len(b) and abs(b[j + 1] - a[i]) < abs(delta) and (i + 1 == len(a) or abs(b[j + 1] - a[i + 1]) > tolerance):
            yield "extra", None, j
            j += 1
        elif i + 1 < len(a) and abs(b[j] - a[i + 1]) < abs(delta) and (j + 1 == len(b) or abs(b[j + 1] - a[i + 1]) > tolerance):
            yield "missing", i, None
            i += 1
        else:
            yield "matched", i, j
            i += 1
            j += 1
    while i < len(a):
        yield "missing", i, None
        i += 1
    while j < len(b):
        yield "extra", None, j
        j += 1


def _ratio(n, d):
    return None if not d else round(n / d, 6)


def _metrics(counter):
    m, s, e, b = (counter[k] for k in ("matched", "missing", "extra", "near_layer"))
    return {
        "matched": m, "missing_reference": s, "excess_native": e, "native_near_matched_layer_unscored": b,
        "unknown_excluded_observations": counter["unknown"],
        "reference_recall": _ratio(m, m + s), "native_precision_after_near_layer_exclusion": _ratio(m, m + e),
        "native_excess_fraction": _ratio(e, m + e),
    }


def _measure_axes(source, saved, frame, bands, zones, step, tolerance, backing, unknown_mask, phases):
    np = numpy()
    bands_total = {name: {"floor_like_z": Counter(), "wall_like_xy": Counter()} for name, _, _ in bands}
    per_axis = {axis: Counter() for axis in "XYZ"}
    zones_total = {name: {"floor_like_z": Counter(), "wall_like_xy": Counter()} for name, *_ in zones}
    source_parts = defaultdict(Counter)
    native_parts = defaultdict(Counter)
    tiles = defaultdict(Counter)
    examples = defaultdict(list)
    lines_total = Counter()
    for phase in phases:
        axes, steps = sample_axes(frame.low, frame.high, step, phase)
        for axis in range(3):
            label = "XYZ"[axis]
            kind = "floor_like_z" if axis == 2 else "wall_like_xy"
            dims = [j for j in range(3) if j != axis]
            n = len(axes[dims[0]])
            u_count = len(axes[dims[1]])
            a_starts, a_depths, a_tri = axis_hits(source, frame, axes, steps, axis, _Z_CUTOFF)
            b_starts, b_depths, b_tri = axis_hits(saved, frame, axes, steps, axis, _Z_CUTOFF)
            lines_total[label] += n * u_count
            by_u = [[box for box in unknown_mask if box[1][dims[0]] <= u <= box[2][dims[0]]] for u in axes[dims[0]]]
            # Orthogonal axis lines with no depth on either side supply no evidence of good 3D fidelity.
            for line in np.flatnonzero((np.diff(a_starts) + np.diff(b_starts)) > 0):
                u, v = axes[dims[0]][line % n], axes[dims[1]][line // n]
                boxes = [box for box in by_u[line % n] if box[1][dims[1]] <= v <= box[2][dims[1]]]
                ai, bi = int(a_starts[line]), int(b_starts[line])
                a, b = a_depths[ai:a_starts[line + 1]], b_depths[bi:b_starts[line + 1]]
                if boxes:
                    unk_a = np.zeros(len(a), dtype=bool); unk_b = np.zeros(len(b), dtype=bool)
                    for _, lo, hi in boxes:
                        unk_a |= (lo[axis] <= a) & (a <= hi[axis])
                        unk_b |= (lo[axis] <= b) & (b <= hi[axis])
                    a_good, b_good = np.flatnonzero(~unk_a), np.flatnonzero(~unk_b)
                    pairs = [(status, int(a_good[i]) if i is not None else None, int(b_good[j]) if j is not None else None)
                             for status, i, j in _match_depths(a[a_good], b[b_good], tolerance)]
                    pairs.extend(("unknown", int(i), None) for i in np.flatnonzero(unk_a))
                    pairs.extend(("unknown", None, int(j)) for j in np.flatnonzero(unk_b))
                else:
                    pairs = list(_match_depths(a, b, tolerance))
                # Only matched native hits can support the limited same-placement backing allowance.
                known_pairs = [ib for status, _, ib in pairs if status == "matched"]
                for status, ia, ib in pairs:
                    point = [0., 0., 0.]
                    point[dims[0]], point[dims[1]] = u, v
                    point[axis] = a[ia] if ia is not None else b[ib]
                    ra = source.labels[source.owners[a_tri[ai + ia]]] if ia is not None else None
                    rb = saved.labels[saved.owners[b_tri[bi + ib]]] if ib is not None else None
                    if status == "extra" and backing and any(abs(b[ib] - b[j]) <= backing and np.dot(saved.normals[b_tri[bi + ib]], saved.normals[b_tri[bi + j]]) < -.75 and rb == saved.labels[saved.owners[b_tri[bi + j]]] for j in known_pairs):
                        status = "near_layer"
                    per_axis[label][status] += 1
                    if ra is not None:
                        source_parts[ra][status] += 1
                    if rb is not None:
                        native_parts[rb][status] += 1
                    for name, lo, hi in bands:
                        if lo - 1e-6 <= point[2] <= hi + 1e-6:
                            bands_total[name][kind][status] += 1
                    world = None
                    if zones or status in ("missing", "extra"):
                        world = frame.game(point)
                    for name, lo, hi, _ in zones:
                        if all(lo[i] <= world[i] <= hi[i] for i in range(3)):
                            zones_total[name][kind][status] += 1
                    if status in ("missing", "extra"):
                        tile = tuple(np.floor((np.asarray(point) - frame.low) / (step * 4)).astype(int))
                        tiles[tile][f"{kind}_{status}"] += 1
                        if len(examples[tile]) < 3:
                            examples[tile].append({"type": status, "axis": label, "sample_game_cm": np.round(world, 2).tolist(), "source_part": ra, "native_placement": rb})
    ranked = sorted(tiles, key=lambda t: (-sum(tiles[t].values()), t))[:24]
    return {
        "axis_observations": {k: {"lines_per_scope": lines_total[k], **_metrics(v)} for k, v in per_axis.items()},
        "bands": {name: {"game_z_cm": [round(lo + frame.origin[2], 4), round(hi + frame.origin[2], 4)], **{k: _metrics(v) for k, v in bands_total[name].items()}} for name, lo, hi in bands},
        "zones": {name: {"role": role, "bounds_game_cm": [lo.tolist(), hi.tolist()], **{k: _metrics(v) for k, v in zones_total[name].items()}} for name, lo, hi, role in zones},
        "source_parts_observed_count": len(source_parts), "source_parts_without_sample_count": len(set(source.labels) - source_parts.keys()),
        "source_parts_without_sample_examples": sorted(set(source.labels) - source_parts.keys())[:24],
        "most_missing_source_parts": [{"id": k, **_metrics(v)} for k, v in sorted(source_parts.items(), key=lambda item: (-item[1]["missing"], item[0])) if v["missing"]][:24],
        "most_excess_native_placements": [{"id": k, **_metrics(v)} for k, v in sorted(native_parts.items(), key=lambda item: (-item[1]["extra"], item[0])) if v["extra"]][:24],
        "largest_mismatch_clusters": [{"unit": "observations, not physical area", "tile_origin_game_cm": frame.game(frame.low + np.asarray(tile) * step * 4).round(2).tolist(), "cell_size_cm": step * 4, "counts": dict(tiles[tile]), "examples": examples[tile]} for tile in ranked],
    }


def _visual_state(a, b, comparable, tolerance):
    np = numpy()
    ah, bh = np.isfinite(a), np.isfinite(b)
    delta = np.subtract(b, a, where=ah & bh, out=np.zeros_like(a))
    both = ah & bh & comparable
    near, far = ah & ~bh & comparable, ~ah & bh & comparable
    match = both & (np.abs(delta) <= tolerance)
    missing = near | (both & (delta > tolerance))
    excess = far | (both & (delta < -tolerance))
    return (ah, bh, delta, both, near, far, match, missing, excess)


def _perspective_rows(source, saved, src_index, dst_index, frame, cameras, unknown, tolerance, make_images):
    np = numpy()
    data, images = [], []
    for key, row in _items(cameras, "cameras", 8):
        eye_game = _vec(row.get("eye_cm", row.get("position_cm")), 3, "eye_cm")
        target_game = _vec(row.get("target_cm", row.get("look_at_cm")), 3, "target_cm")
        eye = frame.local(eye_game)
        direction = frame.local(target_game) - eye
        length = np.linalg.norm(direction)
        if length < 1e-6:
            raise ValueError(f"Camera {key} needs distinct eye and target.")
        direction /= length
        right = np.cross(direction, [0, 0, 1])
        if np.linalg.norm(right) < 1e-5:
            raise ValueError(f"Camera {key} cannot point straight up or down; use a player-perspective view.")
        right /= np.linalg.norm(right)
        up = np.cross(right, direction)
        w, h = row.get("width", 128), row.get("height", 72)
        if type(w) is not int or type(h) is not int or not (16 <= w <= 224 and 12 <= h <= 160 and w * h <= 24_000):
            raise ValueError("Cameras need 16..224 by 12..160 pixels, at most 24,000 pixels per view.")
        fov = _number(row.get("hfov_deg", 80), "hfov_deg", lo=15, hi=150)
        far = _number(row.get("far_cm", 6000), "far_cm", lo=10, hi=30000)
        scale = np.tan(np.deg2rad(fov / 2))
        u, v = np.meshgrid((np.arange(w) + .5) / w * 2 - 1, (1 - (np.arange(h) + .5) / h * 2) * h / w)
        # The native preview swaps game Y/Z when entering the view. This
        # handedness change reverses screen-right, not screen-up. Whole-frame
        # ray sets are identical, but left/right diagnostics must line up with
        # the actual WebGL image, particularly around asymmetric openings.
        dr = direction - u.ravel()[:, None] * scale * right + v.ravel()[:, None] * scale * up
        dr /= np.linalg.norm(dr, axis=1, keepdims=True)
        enter, leave, allowed = clip_rays(eye, dr, frame.low, frame.high, .1, far)
        # Two-sided first-hit depth, with the exact same pair of metric cameras.
        a, ai = packet_hits(src_index, eye, dr, enter, leave, allowed)
        b, bi = packet_hits(dst_index, eye, dr, enter, leave, allowed)
        masked = np.zeros(len(dr), bool)
        for _, lo, hi in unknown:
            box_enter, _, box_cross = clip_rays(eye, dr, lo, hi, enter, leave)
            masked |= allowed & box_cross & (box_enter <= a)  # same scorable camera rays for every candidate
        comparable = allowed & ~masked
        ah, bh, delta, both, near, added, same, missing, excess = _visual_state(a, b, comparable, tolerance)
        from .sector_holes import regions, locate
        lengths = np.abs(delta[both])
        view = {
            "id": key, "eye_game_cm": eye_game.tolist(), "target_game_cm": target_game.tolist(), "horizontal_fov_deg": fov,
            "resolution_px": [w, h], "screen_horizontal": "native-game-preview", "far_cm": far, "eye_inside_sector": bool(np.all(eye >= frame.low) and np.all(eye <= frame.high)),
            "rays": len(dr), "through_sector": int(allowed.sum()), "no_sector_coverage": not bool(np.any(allowed)),
            "unknown_masked_rays": int(masked.sum()), "reference_hit_rays": int((ah & comparable).sum()), "native_hit_rays": int((bh & comparable).sum()),
            "equal_depth_rays": int(same.sum()), "reference_surface_absent_rays": int(near.sum()), "added_surface_rays": int(added.sum()),
            "known_geometry_only_diagnostic_including_masked_rays": _ratio(int((ah & bh & allowed & (np.abs(delta) <= tolerance)).sum()), int(((ah | bh) & allowed).sum())),
            "known_mesh_near_eye_35cm_rays": {"source": int((ah & allowed & (a < 35)).sum()), "native": int((bh & allowed & (b < 35)).sum())},
            "native_first_hit_farther_by_tolerance_rays": int((missing & both).sum()), "native_first_hit_nearer_by_tolerance_rays": int((excess & both).sum()),
            "connected_reference_missing_or_farther": regions(missing, w, h),
            "connected_native_added_or_nearer": regions(excess, w, h),
            "largest_missing_regions_source_points": locate(missing,w,h,a,ai,source,eye,dr,frame),
            "largest_excess_regions_native_points": locate(excess,w,h,b,bi,saved,eye,dr,frame),
            "reference_surface_depth_recall": _ratio(int(same.sum()), int((ah & comparable).sum())),
            "visible_hit_depth_agreement": _ratio(int(same.sum()), int(((ah | bh) & comparable).sum())),
            "depth_delta_median_cm_paired": round(float(np.median(lengths)), 4) if len(lengths) else None,
            "depth_delta_p95_cm_paired": round(float(np.quantile(lengths, .95)), 4) if len(lengths) else None,
        }
        for name, surf, idx, good in [("source", source, ai, missing), ("native", saved, bi, excess)]:
            t = idx[good & (idx >= 0)]
            by = Counter(surf.labels[o] for o in surf.owners[t]); view[f"largest_{name}_mismatches"] = [{"id": n, "rays": c} for n, c in by.most_common(8)]
        data.append(view)
        if make_images:
            colors = []
            light = np.array([-.35, -.45, .82]); light /= np.linalg.norm(light)
            depth_scale = max(400., far / 3)  # a fixed scale across candidate revisions
            for surf, d, idx, valid, tint in [(source, a, ai, ah, [216, 205, 171]), (saved, b, bi, bh, [174, 210, 216])]:
                img = np.tile([28, 34, 40], (len(dr), 1)).astype(float)
                use = valid
                normal = surf.normals[idx[use]]
                shade = .53 + .47 * np.abs(normal @ light)
                distance = 1 - .50 * np.minimum(1, d[use] / depth_scale)
                img[use] = (shade * distance)[:, None] * tint
                colors.append(img.reshape(h, w, 3).astype(np.uint8))
            heat = np.tile([28, 34, 40], (len(dr), 1)).astype(np.uint8)
            heat[same] = [56, 166, 127]; heat[missing] = [245, 111, 80]; heat[excess] = [65, 165, 255]; heat[masked] = [170, 122, 197]
            images.append((view, *colors, heat.reshape(h, w, 3)))
    return data, images


def _probe_rows(source, saved, src_index, dst_index, frame, probes, unknown, tolerance):
    np = numpy()
    data = []
    for key, row in _items(probes, "probes", 48):
        start = _vec(row.get("start_cm"), 3, "start_cm")
        a = frame.local(start)
        if "end_cm" in row:
            end = _vec(row["end_cm"], 3, "end_cm")
            b = frame.local(end)
        else:
            if "axis" in row:
                axis = row["axis"]
                if axis not in ("+X", "-X", "+Y", "-Y", "+Z", "-Z"):
                    raise ValueError(f"Probe {key} has an invalid axis.")
                d = np.zeros(3); d["XYZ".index(axis[-1])] = (-1 if axis[0] == "-" else 1)
            else:
                d = _vec(row.get("direction"), 3, "direction")
            norm = np.linalg.norm(d)
            if norm < 1e-8:
                raise ValueError(f"Probe {key} needs a nonzero direction.")
            end = start + d / norm * _number(row.get("length_cm"), "length_cm", lo=.1, hi=30000)
            b = frame.local(end)
        d = b - a; length = np.linalg.norm(d)
        if length < .1 or length > 30000:
            raise ValueError(f"Probe {key} needs length from .1 to 30000 cm.")
        d /= length
        expect = row.get("expect")
        if expect not in ("clear", "surface"):
            raise ValueError(f"Probe {key} must expect clear or surface.")
        tol = _number(row.get("tolerance_cm", tolerance), "probe tolerance", lo=0, hi=1000)
        width = _number(row.get("width_cm", 0), "probe width", lo=0, hi=1000)
        height = _number(row.get("height_cm", 0), "probe height", lo=0, hi=1000)
        if (width or height) and (expect != "clear" or np.abs(d[2]) > .05):
            raise ValueError("Clearance grids need an almost-horizontal clear probe.")
        sides = np.cross(d, [0., 0., 1.])
        offsets = []
        for u in ([-width / 2, 0., width / 2] if width else [0.]):
            for v in ([-height / 2, 0., height / 2] if height else [0.]):
                offsets.append(u * sides + [0., 0., v])
        rows = []
        for offset in offsets:
            origin = a + offset
            dest = b + offset
            def read(index, mesh):
                p, _, tri, value = index.ray_cast(origin, d, distance=length)
                return None if tri is None else {"distance_cm": round(value, 4), "id": mesh.labels[mesh.owners[tri]], "hit_game_cm": frame.game(p).round(3).tolist()}
            inside = bool(np.all(np.minimum(origin, dest) >= frame.low - 1e-6) and np.all(np.maximum(origin, dest) <= frame.high + 1e-6))
            a_hit = read(src_index, source) if inside else None
            b_hit = read(dst_index, saved) if inside else None
            compare_through = a_hit["distance_cm"] if expect == "surface" and a_hit is not None else length
            masked = any(clip_rays(origin, d[None, :], lo, hi, 0, compare_through)[2][0] for _, lo, hi in unknown)
            delta = round(b_hit["distance_cm"] - a_hit["distance_cm"], 4) if a_hit is not None and b_hit is not None else None
            label = "out_of_sector"
            if inside:
                if masked:
                    label = "unknown_reference"
                elif (a_hit is None) != (expect == "clear"):
                    label = "invalid_reference_expectation"
                elif (expect == "clear" and b_hit is None) or (expect == "surface" and delta is not None and abs(delta) <= tol):
                    label = "pass"
                else:
                    label = "failed_native"
            rows.append({"status": label, "offset_cm": (offset @ frame.basis.T).round(4).tolist(), "source": a_hit, "native": b_hit, "native_minus_source_cm": delta})
        state = Counter(r["status"] for r in rows)
        verdict = next(k for k in ("out_of_sector", "unknown_reference", "invalid_reference_expectation", "failed_native", "pass") if state[k])
        data.append({"id": key, "status": verdict, "expect": expect, "start_game_cm": start.tolist(), "end_game_cm": end.tolist(), "tolerance_cm": tol, "width_cm": width, "height_cm": height, "witnesses": rows})
    return data


def _sheet(images, path):
    from PIL import Image, ImageDraw, ImageFont
    from .ugc_storage import atomic_write
    import io

    width = 1060
    tile = 336
    gap = 11
    notice = 70
    sizes = [round(a.shape[0] * tile / a.shape[1]) for _, a, _, _ in images]
    if notice + sum(h + 61 for h in sizes) > 3700:
        raise ValueError("Perspective sheet is too tall; use fewer or wider camera images.")
    fig = Image.new("RGB", (width, notice + sum(h + 61 for h in sizes)), (22, 29, 36))
    pen = ImageDraw.Draw(fig)
    try:
        headline = ImageFont.truetype("DejaVuSans.ttf", 21)
        small = ImageFont.truetype("DejaVuSans.ttf", 14)
    except OSError:
        headline = small = None
    pen.text((13, 11), "Playable-sector audit | paired geometric first-hit perspectives", font=headline, fill=(233, 241, 243))
    pen.text((13, 41), "Known geometry at left. Green: close; orange: missing / farther; blue: extra / nearer; purple: unknown and not graded.", font=small, fill=(189, 205, 210))
    y = notice
    for (view, a, b, delta), ht in zip(images, sizes, strict=True):
        pen.text((13, y + 4), f"{view['id']}   |   geometric depth agreement: {view['visible_hit_depth_agreement'] if view['visible_hit_depth_agreement'] is not None else 'unobserved'}", font=small, fill=(222, 239, 239))
        for col, (img, heading) in enumerate(zip((a, b, delta), ("Source triangles", "Saved native meshes", "Depth disagreement"), strict=True)):
            x = 13 + col * (tile + gap)
            pen.text((x, y + 26), heading, font=small, fill=(189, 205, 210))
            fig.paste(Image.fromarray(img).resize((tile, ht), Image.Resampling.NEAREST), (x, y + 49))
        y += ht + 61
    payload = io.BytesIO(); fig.save(payload, format="PNG")
    atomic_write(path, payload.getvalue())


def _threshold_rows(geometry, views, thresholds):
    data = []
    allowed = {
        "bands", "zones", "views",
    }
    by_view = {row["id"]: row for row in views}
    perf = {"bands": geometry["bands"], "zones": geometry["zones"], "views": by_view}
    for key, row in _items(thresholds, "thresholds", 64):
        scope = row.get("scope")
        name = row.get("target")
        if scope not in allowed or name not in perf[scope]:
            raise ValueError(f"Unknown scope or target for threshold {key}.")
        entity = perf[scope][name]
        if scope in ("bands", "zones"):
            category = row.get("category")
            if category not in ("floor_like_z", "wall_like_xy"):
                raise ValueError(f"Invalid category for threshold {key}.")
            entity = entity[category]
        metric = row.get("metric")
        value = entity.get(metric)
        if not isinstance(metric, str) or metric not in entity or (value is not None and type(value) not in (float, int)):
            raise ValueError(f"Unknown numeric metric for threshold {key}.")
        if "min" not in row and "max" not in row:
            raise ValueError(f"Threshold {key} needs min and/or max.")
        lo = _number(row["min"], "threshold minimum") if "min" in row else None
        hi = _number(row["max"], "threshold maximum") if "max" in row else None
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"Threshold {key} min exceeds max.")
        observed = (entity.get("matched", 0) + entity.get("missing_reference", 0) + entity.get("excess_native", 0) > 0
                    if scope != "views" else entity["reference_hit_rays"] + entity["native_hit_rays"] > 0)
        status = "unobserved" if value is None or not observed else "pass" if (lo is None or value >= lo) and (hi is None or value <= hi) else "failed_native"
        data.append({**row, "id": key, "observed": value, "status": status})
    return data


def audit_sector(reference, pugc, meshes, *, region, space="game", bands=None, zones=None, cameras=None,
                 probes=None, step_cm=48., tolerance_cm=26., backing_cm=None, phases=(.316, .684),
                 thresholds=None, unknown_reference=None, exclude_parts=(), exclude_materials=(), sheet=None,
                 expected_pair_sha256=None):
    """Measure source IR vs saved native meshes inside an explicitly bounded region.

    ``region`` is min XYZ then max XYZ, in named game cm or source units.
    Other coordinates (height bands, zone boxes, cameras and probes) are in game
    cm. Source-space areas preserve yaw and reflection rather than expanding the
    comparison to a world AABB. Pass a reference IR from reference import or its
    parsed dictionary. No assets are downloaded, and outputs never edit the pair.
    """
    from .ugc_storage import output_paths

    np = numpy()
    inputs = [pugc, Path(str(pugc) + ".json"), meshes]
    if not isinstance(reference, dict):
        inputs.append(reference)
    if sheet is not None:
        (sheet,) = output_paths([sheet], inputs=inputs)
        if not cameras:
            raise ValueError("A side-by-side sheet needs at least one explicit perspective camera.")
    ref = reference if isinstance(reference, dict) else read_ref(reference)
    bounds = _bounds(region, "region")
    frame = make_frame(ref, bounds, space)
    width = _number(step_cm, "step_cm", lo=2, hi=2000)
    tolerance = _number(tolerance_cm, "tolerance_cm", lo=0, hi=1000)
    backing = _number(min(tolerance, 35.) if backing_cm is None else backing_cm, "backing_cm", lo=0, hi=100)
    phases = tuple(_number(v, "phase", lo=.05, hi=.95) for v in _rows(phases, "phases", 3))
    if not phases or len(phases) != len(set(phases)):
        raise ValueError("Use one to three distinct grid phases in [.05, .95].")
    sample_axes(frame.low, frame.high, width, phases[0])  # validate before reading assets
    ex_parts = {_id(v, "excluded source part") for v in _rows(exclude_parts, "exclude_parts", 5000)}
    ex_mats = {_id(v, "excluded source material") for v in _rows(exclude_materials, "exclude_materials", 5000)}
    measured_bands = _bands(bands, frame)
    measured_zones = _zones(zones, frame)
    masked, metadata = _unknown(ref, frame, unknown_reference)
    source = Surfaces.build(_source(ref, frame, ex_parts, ex_mats))
    if not len(source.triangles):
        raise ValueError("The exact requested sector has no measured source triangles after filtering.")
    saved, identity = _native(pugc, meshes, frame, expected_pair_sha256)
    geometry = _measure_axes(source, saved, frame, measured_bands, measured_zones, width, tolerance, backing, masked, phases)
    view_rows, images, probe_rows = [], [], []
    if cameras or probes:
        src_index, dst_index = source.index(), saved.index()
        view_rows, images = _perspective_rows(source, saved, src_index, dst_index, frame, cameras, masked, tolerance, sheet is not None)
        probe_rows = _probe_rows(source, saved, src_index, dst_index, frame, probes, masked, tolerance)
    gates = _threshold_rows(geometry, view_rows, thresholds)
    failed = any(r["status"] == "failed_native" for r in [*gates, *probe_rows])
    not_evaluated = any(r["status"] not in ("pass", "failed_native") for r in [*gates, *probe_rows])
    warnings = list(ref.get("warnings", []))
    raw_unknown_warnings = [str(msg) for msg in warnings if any(word in str(msg).casefold() for word in ("omitt", "unresolv", "external", "unsupported", "without their meshes"))]
    incomplete = (any(metadata[name] for name in ("unresolved_pose_origins_inside_sector", "explicit_unknown_reference_aabbs_in_sector", "automatic_bounds_only_aabbs_in_sector")) or
                  identity["unknown_native_mesh_count_unlocalized"] or not_evaluated or bool(raw_unknown_warnings))
    outside_corners = frame.game(corners(frame.low, frame.high))
    bb = [outside_corners.min(0).round(5).tolist(), outside_corners.max(0).round(5).tolist()]
    verdict = "failed_declared_checks" if failed else "incomplete_geometry_or_controls" if incomplete else "passed_declared_checks" if gates else "measured_without_acceptance_thresholds"
    report = {
        "schema": _SCHEMA, "status": verdict,
        "passed": False if failed else True if verdict == "passed_declared_checks" else None,
        "scope_unverified": bool(incomplete),
        "reference_geometry_sha256": ref.get("geometry_sha256"),
        "comparison_scope": "known reference triangles versus readable saved native geometry inside the selected sector",
        "reference_input": ref.get("source"), "reference_level_evidence_sha256": ref.get("level_evidence_sha256"), **identity,
        "sector": {
            "input_space": space, "input_bounds": [b.tolist() for b in bounds], "game_aabb_cm": bb,
            "game_corners_cm": outside_corners.round(5).tolist(),
            "selection_xy_area_m2": round(float(np.prod((frame.high - frame.low)[:2])) / 10000, 4),
            "reference_parts": len(source.labels), "reference_overlapping_triangle_aabbs": len(source.triangles),
            "native_placements": len(saved.labels), "native_overlapping_triangle_aabbs": len(saved.triangles),
            "excluded_source_parts": sorted(ex_parts), "excluded_source_materials": sorted(ex_mats),
        },
        "unknown_geometry": {**metadata, "source_warning_omission_evidence": raw_unknown_warnings},
        "sampling": {"maximum_pitch_cm": width, "phases": list(phases), "match_tolerance_cm": tolerance, "near_layer_backing_cm": backing,
                     "floor_like_normal_abs_z_min": _Z_CUTOFF, "duplicate_depth_epsilon_cm": .10},
        **geometry,
        "player_perspective_views": view_rows, "protected_probes": probe_rows, "declared_thresholds": gates,
        "limits": [
            "Samples two-sided surfaces in this geometric sector, not asset-wide overlap, materials, physics, navigation or client playability.",
            "Vertical rays report floor-like surfaces, which can include cover tops, ceilings and roofs. Provide narrow height bands or zones to isolate a support floor.",
            "X and Y sample wall-like surfaces at all observed depths, including occluded detail; depth layers are not watertight occupancy or guaranteed exterior/exposed surfaces.",
            "A nearby opposed surface of the same native placement can be reported separately as possible backing; this is a bounded allowance, not evidence of source thickness.",
            "No intersection is not proof of empty volume: sweep/lines can miss a thin feature or start in a closed solid. No island terrain, moving props, water, alpha cutouts, or collision hulls are modeled.",
            "Missing external meshes are never assumed matched. Measured depths inside unresolved bounds are excluded before pairing, and camera uncertainty is fixed from the source, not the candidate. Pose records alone cannot establish exact sector geometry.",
            "Sector dimensions and area are for the declared region, not a measured playable footprint. Perspective sheets visualize surface depth only, not original appearance.",
        ],
    }
    if sheet is not None:
        _sheet(images, sheet)
        report["perspective_sheet"] = str(sheet)
    return report



def run(args):
    from .ugc_storage import atomic_write, json_bytes, output_paths

    spec = {}
    if args.spec:
        with args.spec.open("rb") as f:
            raw = f.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Sector spec exceeds 2 MiB.")
        spec = json.loads(raw)
        if not isinstance(spec, dict):
            raise ValueError("Sector spec must be an object.")
    if spec.pop("schema", 1) not in (1, _SCHEMA):
        raise ValueError("Sector spec schema must be 1 or pugc.sector-audit/1.")
    allowed = {"region", "space", "bands", "zones", "cameras", "probes", "step_cm", "tolerance_cm", "backing_cm", "phases", "thresholds", "unknown_reference", "exclude_parts", "exclude_materials"}
    if not set(spec) <= allowed:
        raise ValueError(f"Unknown sector spec fields: {', '.join(sorted(set(spec) - allowed))}.")
    for key in ("region", "space", "step_cm", "tolerance_cm", "backing_cm"):
        value = getattr(args, key)
        if value is not None:
            if key in spec:
                raise ValueError(f"{key} was supplied in both spec and command line.")
            spec[key] = value
    if args.band:
        if "bands" in spec:
            raise ValueError("Bands were supplied in both spec and command line.")
        spec["bands"] = [{"id": n, "min_z_cm": float(lo), "max_z_cm": float(hi)} for n, lo, hi in args.band]
    if "region" not in spec:
        raise ValueError("Declare explicit sector bounds with --region or --spec.")
    outputs = [p for p in (args.out, args.sheet) if p is not None]
    output_paths(outputs, inputs=[args.reference, args.pugc, Path(str(args.pugc) + ".json"), args.meshes, args.spec])
    report = audit_sector(args.reference, args.pugc, args.meshes, sheet=args.sheet,
                          expected_pair_sha256=args.expect_pair_sha256, **spec)
    if args.out is not None:
        atomic_write(args.out, json_bytes(report))
    return report


def main(argv=None):
    from . import cli_protocol as cli
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    args = parser.parse_args(argv)
    try:
        report = run(args)
    except (OSError, cli.CliError, ValueError) as exc:
        parser.exit(2, f"Sector audit: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 1 if report["passed"] is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
