"""Bounded island-site discovery; a recommendation is not a map placement."""
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
from math import floor

import numpy as np

from . import cli_protocol as cli
from .game_space import SPACE, TRANSFORM
from .placement_geometry import _terrain_mesh, terrain_path
from .resources import file_sha256
from .terrain_area import _clip, _dimensions, _paint, clipped_area, sampled_area, terrain_bounds
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import finite

REPORT = "pugc-terrain-sites/1"
MAX_WINDOWS = 20000
MAX_MEASURE = 192


def _keys(request):
    allowed = {"schema", "footprint_cm", "yaw_deg", "max_relief_cm", "min_ground_cm", "prefer",
               "limit", "min_separation_cm", "step_cm", "exact_budget", "mode", "deck_cm", "clearance_cm"}
    if (not isinstance(request, dict) or request.keys() - allowed
            or type(request.get("schema")) is not int or request["schema"] != 1):
        raise ValueError("Expected terrain sites request schema 1.")
    options = {"yaw_deg": [0, 90], "min_ground_cm": 0, "prefer": "near_shore", "mode": "dry",
               "limit": 3, "min_separation_cm": 700, "step_cm": 100, "exact_budget": 96, **request}
    for field in ("min_ground_cm", "max_relief_cm", "step_cm", "min_separation_cm", "clearance_cm"):
        if field == "clearance_cm" and field not in options:
            continue
        value = options.get(field)
        if not finite(value) or not 0 <= value <= 100000 or (field in ("step_cm", "clearance_cm") and value < 1):
            raise ValueError(f"Expected a bounded nonnegative number of centimetres for {field}.")
    for field, cap in (("limit", 3), ("exact_budget", MAX_MEASURE)):
        value = options.get(field)
        if type(value) is not int or not 1 <= value <= cap:
            raise ValueError(f"{field} must be an integer between 1 and {cap}.")
    for field in ("footprint_cm", "deck_cm"):
        if field == "deck_cm" and options["mode"] != "pier" and field not in options:
            continue
        values = options.get(field)
        if not isinstance(values, list) or len(values) != 2 or not all(finite(n) and 1 <= n <= 100000 for n in values):
            raise ValueError(f"{field} must contain two positive dimensions in cm.")
    if options["mode"] not in ("dry", "pier") or (options["mode"] == "dry" and "deck_cm" in options):
        raise ValueError("Use mode dry for a pavilion or pier with a separate deck_cm.")
    yaws = options["yaw_deg"]
    allowed_yaw = (0, 90, 180, 270) if options["mode"] == "pier" else (0, 90)
    if (not isinstance(yaws, list) or not yaws or not all(type(n) is int and n in allowed_yaw for n in yaws)
            or len(set(yaws)) != len(yaws)):
        raise ValueError("Use unique axis-aligned yaw angles (pavilion 0/90; pier also 180/270).")
    if options["prefer"] not in ("near_shore", "flat"):
        raise ValueError("Use prefer near_shore or flat.")
    return options


def _rect(center, footprint, yaw):
    length, width = footprint if yaw % 180 == 0 else footprint[::-1]
    x, y = center
    return (x - length / 2, y - width / 2, x + length / 2, y + width / 2)


def _deck(center, req, yaw):
    """The deck starts at the dry approach's +local-X edge in the same frame."""
    shift = (req["footprint_cm"][0] + req["deck_cm"][0]) / 2
    dx, dy = ((1, 0), (0, 1), (-1, 0), (0, -1))[yaw // 90]
    return _rect((center[0] + dx * shift, center[1] + dy * shift), req["deck_cm"], yaw)


def _contains(outer, inner):
    return all(a <= b for a, b in zip(outer[:2], inner[:2], strict=True)) and all(
        a >= b for a, b in zip(outer[2:], inner[2:], strict=True))


def _shore_samples(x, y, z, level):
    points = []
    for dz, origin, axis in ((z[:, 1:] - z[:, :-1], z[:, :-1], 0), (z[1:] - z[:-1], z[:-1], 1)):
        last = z[:, 1:] if axis == 0 else z[1:]
        hits = np.isfinite(origin) & np.isfinite(last) & ((origin < level) != (last < level))
        row, col = np.where(hits)
        ratio = (level - origin[hits]) / dz[hits]
        px, py = x[col].copy(), y[row].copy()
        if axis == 0:
            px += ratio * (x[col + 1] - px)
        else:
            py += ratio * (y[row + 1] - py)
        points.extend(zip(px, py))
    return np.asarray(points, dtype=float).reshape(-1, 2)


def _confirmed_shore(tiles, bounds, level):
    segments, shared = [], {}
    for triangles, _, _ in tiles:
        heights = triangles[..., 2]
        different = (heights.min(axis=1) < level) & (heights.max(axis=1) > level)
        for tri in triangles[different]:
            polygon = _clip(tri, bounds)
            if len(polygon) < 3 or polygon[:, 2].min() >= level or polygon[:, 2].max() <= level:
                continue
            intersections = []
            for a, b in zip(polygon, np.roll(polygon, -1, axis=0), strict=True):
                if (a[2] < level) != (b[2] < level):
                    intersections.append((a + (b - a) * ((level - a[2]) / (b[2] - a[2])))[:2])
            if len(intersections) == 2 and np.any(intersections[0] != intersections[1]):
                segments.append(intersections)
        # Water can coincide with a triangle edge. Require a genuinely wet
        # face and a genuinely dry face sharing it; missing data never counts.
        on_level = heights == level
        for tri, mask in zip(triangles[on_level.sum(axis=1) == 2], on_level[on_level.sum(axis=1) == 2], strict=True):
            key = tuple(sorted(map(tuple, tri[mask])))
            shared[key] = shared.get(key, 0) | (1 if tri[~mask][0, 2] < level else 2)
    for ends, sides in shared.items():
        if sides == 3:
            hits = sorted(set(map(tuple, _clip(np.asarray(ends), bounds))))
            if len(hits) >= 2 and hits[0] != hits[-1]:
                segments.append([hits[0][:2], hits[-1][:2]])
    return np.asarray(segments, dtype=float).reshape(-1, 2, 2)


def _shore_at(center, segments):
    if not len(segments):
        return None, None, False
    a, b = segments[:, 0], segments[:, 1]
    delta = b - a
    fractions = np.clip(((center - a) * delta).sum(axis=1) / (delta * delta).sum(axis=1), 0, 1)
    points = a + fractions[:, None] * delta
    distances = np.linalg.norm(points - center, axis=1)
    chosen = distances.argmin()
    tied = np.any((abs(distances - distances[chosen]) <= 1e-6)
                  & (np.linalg.norm(points - points[chosen], axis=1) > 1e-6))
    return float(distances[chosen]), points[chosen].tolist(), bool(tied)


def _sampled_range(rect, x, y, values):
    lo, hi = np.searchsorted(x, rect[0]), np.searchsorted(x, rect[2], side="right")
    start, end = np.searchsorted(y, rect[1]), np.searchsorted(y, rect[3], side="right")
    valid = values[start:end, lo:hi]
    found = valid[np.isfinite(valid)]
    return (float(found.min()), float(found.max())) if len(found) else (None, None)


def _ranges(bounds, req, yaw):
    origin = _rect((0, 0), req["footprint_cm"], yaw)
    if req["mode"] == "pier":
        deck = _deck((0, 0), req, yaw)
        origin = (min(origin[0], deck[0]), min(origin[1], deck[1]),
                  max(origin[2], deck[2]), max(origin[3], deck[3]))
    minima = np.asarray(bounds[:2]) - origin[:2]
    maxima = np.asarray(bounds[2:]) - origin[2:]
    counts = [max(0, floor((hi - lo) / req["step_cm"]) + 1) for lo, hi in zip(minima, maxima, strict=True)]
    return minima, counts


def _obstruction(clearance, box, ground, solids):
    if not solids:
        return []
    lower = [*box[:2], ground["min_z_cm"]]
    upper = [*box[2:], ground["max_z_cm"] + clearance]
    return [name for name, volume, transform in solids if volume.obstruction(transform, lower, upper)]


def find_sites(island, bounds, request, *, samples=128, top_view=False, solids=(), hashes=None, missing=()):
    bounds = terrain_bounds(bounds)
    if max(map(abs, bounds)) > 1e8:
        raise ValueError("Site search bounds are outside the supported game coordinate range.")
    if type(samples) is not int or not 2 <= samples <= 512:
        raise ValueError("Sites accept 2 to 512 samples on the longest axis.")
    req = _keys(request)
    if solids and "clearance_cm" not in req:
        raise ValueError("Map clearance requires explicit clearance_cm.")
    layouts = [(yaw, *_ranges(bounds, req, yaw)) for yaw in sorted(req["yaw_deg"])]
    total = sum(counts[0] * counts[1] for _, _, counts in layouts)
    if total > MAX_WINDOWS:
        raise ValueError(f"Search has {total} windows, above {MAX_WINDOWS}; increase step_cm or shrink the area.")
    data, _, _ = sampled_area(bounds, island=island, source=None, meshes=None, receipt=None, ids=None,
                              samples=samples, z_range=(-float("inf"), float("inf")), surface="terrain",
                              top_view=False, grid=True, strict_lattice=True)
    x, y = np.asarray(data["grid_x_cm"]), np.asarray(data["grid_y_cm"])
    z = np.asarray(data["grid_z_cm"], dtype=float)
    level = data["water_z_cm"]
    sampled_shore = _shore_samples(x, y, z, level)
    digest = data["base_level_sha256"]
    lower, upper = np.asarray(bounds).reshape(2, 2)
    tiles = []
    for tris, lo, hi in _terrain_mesh(island, digest):
        hits = np.all((hi > lower) & (lo < upper), axis=1)
        if hits.any():
            tiles.append((tris[hits], lo[hits], hi[hits]))
    shore = _confirmed_shore(tiles, bounds, level)
    threshold = max(req["min_ground_cm"], level)
    rejected = Counter()
    candidates, near = [], {}

    def refusal(reason, center, yaw, amount=None, **detail):
        rejected[reason] += 1
        entry = (float("inf") if amount is None else amount, center[0], center[1], yaw)
        if reason not in near or entry < near[reason][0]:
            near[reason] = (entry, {"center_xy_cm": list(center), "yaw_deg": yaw,
                                     "deviation_cm": amount, **detail})

    for yaw, (x0, y0), (nx, ny) in layouts:
        for i in range(nx):
            for j in range(ny):
                center = (float(x0 + i * req["step_cm"]), float(y0 + j * req["step_cm"]))
                rect = _rect(center, req["footprint_cm"], yaw)
                deck = _deck(center, req, yaw) if req["mode"] == "pier" else None
                if not _contains(bounds, rect) or (deck and not _contains(bounds, deck)):
                    refusal("outside_bounds", center, yaw)
                    continue
                low, high = _sampled_range(rect, x, y, z)
                if low is not None and low < threshold:
                    refusal("sample_below_min_ground", center, yaw, threshold - low)
                    continue
                if low is not None and high - low > req["max_relief_cm"]:
                    refusal("sample_relief", center, yaw, high - low - req["max_relief_cm"])
                    continue
                distance, shore_xy, ambiguous = _shore_at(center, shore)
                spread = high - low if low is not None else float("inf")
                sort = ((distance if distance is not None else float("inf")), spread) if req["prefer"] == "near_shore" else (
                    spread, distance if distance is not None else float("inf"))
                candidates.append(((*sort, *center, yaw), center, yaw, rect, deck, distance, shore_xy, ambiguous))
    picks, checks, processed = [], 0, 0
    for _, center, yaw, rect, deck, distance, shore_xy, ambiguous in sorted(candidates):
        if len(picks) >= req["limit"] or checks >= req["exact_budget"]:
            break
        processed += 1
        if any(np.linalg.norm(np.asarray(center) - p["center_xy_cm"]) < max(req["min_separation_cm"], 1e-8)
               for p in picks):
            refusal("separation", center, yaw)
            continue
        checks += 1
        ground = clipped_area(tiles, digest, rect, verify_edges=True)[0]
        if ground["coverage"] != "complete" or not all(ground["edge_coverage"]):
            refusal("terrain_uncovered", center, yaw)
            continue
        low, high, relief = (ground[k] for k in ("min_z_cm", "max_z_cm", "height_range_cm"))
        if low < threshold:
            refusal("below_min_ground", center, yaw, threshold - low)
            continue
        if relief > req["max_relief_cm"]:
            refusal("exact_relief", center, yaw, relief - req["max_relief_cm"])
            continue
        deck_data = None
        if deck:
            deck_ground = clipped_area(tiles, digest, deck, verify_edges=True)[0]
            if deck_ground["coverage"] != "complete" or not all(deck_ground["edge_coverage"]):
                refusal("deck_uncovered", center, yaw)
                continue
            if not (deck_ground["min_z_cm"] < level < deck_ground["max_z_cm"]
                    and len(_confirmed_shore(tiles, deck, level))):
                refusal("deck_requires_dry_wet_transition", center, yaw)
                continue
            deck_data = {"bounds_cm": list(deck), "ground_min_z_cm": deck_ground["min_z_cm"],
                         "ground_max_z_cm": deck_ground["max_z_cm"], "edges_covered": True,
                         "shared_entry_width_cm": min(req["footprint_cm"][1], req["deck_cm"][1])}
        if missing:
            refusal("clearance_unavailable", center, yaw, missing_placements=list(missing))
            continue
        obstruction = _obstruction(req.get("clearance_cm"), rect, ground, solids)
        if deck and solids:
            # Conservative shared-height prism: checks potential deck space, not deck elevation/constructability.
            obstruction += _obstruction(req["clearance_cm"], deck, ground, solids)
        if obstruction:
            refusal("static_obstruction", center, yaw, blocking_placements=sorted(set(obstruction)))
            continue
        picks.append({"id": chr(65 + len(picks)), "center_xy_cm": list(center), "yaw_deg": yaw,
                      "bounds_cm": list(rect), "min_z_cm": low, "max_z_cm": high, "relief_cm": relief,
                      "edges_covered": True, "shore_distance_cm": distance, "shore_xy_cm": shore_xy,
                      "shore_vector_cm": [s - c for s, c in zip(shore_xy, center, strict=True)]
                      if shore_xy is not None and not ambiguous else None, "shore_direction_ambiguous": ambiguous,
                      "origin_cm": [*center, high], "origin_z_method": "maximum_clipped_dry_ground",
                      "clearance": "no_static_mesh_in_prism" if hashes else "not_checked_no_map",
                      **({"deck": deck_data, "shore_approach_route": "not_verified"} if deck_data else {})})
    size = data["grid_size"]
    report = {"schema": REPORT, "coordinate_space": SPACE, "bounds_cm": list(bounds), "base_level_sha256": digest,
              **(hashes or {}), "request": req, "options": picks, "window_count": total, "exact_checked": checks,
              "exact_budget": req["exact_budget"], "unprocessed_windows": len(candidates) - processed,
              "complete_on_search_grid": len(candidates) == processed,
              "stop_reason": ("limit_reached" if len(picks) >= req["limit"] else "exact_budget")
              if len(candidates) > processed else "exhausted",
              "rejections": dict(sorted(rejected.items())), "closest_rejected": {k: near[k][1] for k in sorted(near)},
              "shore": {"method": "nearest_confirmed_ground_contour_segment_within_search_bounds",
                        "confirmed_segments": len(shore), "sampled_neighbor_transitions": len(sampled_shore), "water_z_cm": level, "grid_size": size,
                        "grid_step_cm": [(b - a) / n for a, b, n in zip(bounds[:2], bounds[2:], size, strict=True)],
                        "resolution_note": "Coarse sample spacing is not an error bound. Distances use clipped terrain contours within the search rectangle only."},
              "missing_placements": list(missing)}
    png = None
    if top_view and data["samples"]:
        from PIL import Image
        raster = Image.fromarray(z.astype("float32")).resize(_dimensions(bounds, 720), Image.Resampling.NEAREST)
        png = _paint(np.asarray(raster), data, sites=picks, shore_lines=shore)
    if file_sha256(island) != digest:
        raise cli.CliError(cli.FAILED, "base_level_changed", "Island changed during site search.", "Retry with a stable island.")
    return report, png


@contextmanager
def inspect_clearance(source, meshes, receipt):
    from .inspect_project import read_project
    from .mesh_library import MeshLibrary
    from .ugc_project import _game_records, raw_with_receipt
    from .volume_geometry import VolumeMesh

    if source is None:
        yield (), {}, ()
        return
    if source.suffix.lower() == ".pugc":
        metadata_path = receipt or source.with_suffix(".pugc.json")
        before = file_sha256(metadata_path)
        raw, metadata = raw_with_receipt(source, metadata_path)
        if file_sha256(metadata_path) != before:
            raise cli.CliError(cli.FAILED, "site_receipt_changed", "Receipt changed during site search.",
                               "Retry with a stable map and receipt.")
        labels = metadata["instances"]
        hashes = {"pugc_sha256": metadata["pugc_sha256"], "receipt_sha256": before}
    else:
        project, revision = read_project(source)
        raw, labels = _game_records(project), project["instances"]
        hashes = {"project_sha256": revision}
    if len(labels) > 3000:
        raise cli.CliError(cli.RESOURCE, "site_map_budget", "Site clearance accepts at most 3000 source instances.",
                           "Reduce the separate source map, or search without claiming clearance.")
    cli.archive_input(meshes, "--meshes", machine=True)
    with MeshLibrary(meshes) as library, library.archive_snapshot() as digest:
        volumes, available, missing = {}, [], []
        triangle_total = 0
        for row, record in zip(labels, raw["objects"], strict=True):
            name, oid = row["id"], record["objectId"]
            if oid not in volumes:
                volume = None
                if oid in library.ids:
                    mesh = library.geometry(oid)
                    triangle_total += len(mesh.triangles)
                    if triangle_total > 1_000_000:
                        raise cli.CliError(cli.RESOURCE, "site_mesh_budget", "Site clearance exceeds the unique mesh budget.",
                                           "Use a smaller source map or run terrain-only discovery.")
                    if len(mesh.triangles):
                        test = VolumeMesh(mesh)
                        if len(test.faces):
                            volume = test
                volumes[oid] = volume
            volume = volumes[oid]
            if volume is None:
                missing.append(name)
            else:
                available.append((name, volume, record[TRANSFORM]))
        yield available, {**hashes, "mesh_sha256": digest}, sorted(missing)


def _save_outputs(paths, inputs):
    outputs = output_paths([path for path, _ in paths], inputs=inputs)
    with lock_outputs(outputs):
        output_paths(outputs, inputs=inputs)
        for out, (_, payload) in zip(outputs, paths, strict=True):
            atomic_write(out, payload)
    return outputs


def run_sites(args, bounds):
    if args.no_island or args.surface not in (None, "terrain") or args.ids or args.z_range_cm or args.grid:
        raise ValueError("Site search uses island ground only; remove --grid, --ids, --z-range-cm and surface overrides.")
    if args.receipt is not None and (args.map is None or args.map.suffix.lower() != ".pugc"):
        raise ValueError("--receipt requires a PUGC map.")
    if args.out and args.out.suffix.lower() != ".png":
        raise ValueError("Site images use .png.")
    if args.sites_report and (args.sites_report.suffix.lower() != ".json"
                              or args.sites_report.name.lower().endswith(".pugc.json")):
        raise ValueError("Use a site report .json path, not a map receipt.")
    if args.map is not None and args.surface is None:
        from .terrain_area import area_map_snapshot
        mode = area_map_snapshot(args.map, args.receipt)[3]
        if mode in ("independent-ground", "above-island", "undecided"):
            raise cli.CliError(cli.INVALID, "site_search_is_island_only",
                "Site discovery surveys the native island, not the author-defined playable floor.",
                "Use area --map to survey authored surfaces, or add --surface terrain for an intentional island context survey.", field="--sites")
    request = json.loads(args.sites.read_bytes())
    req = _keys(request)
    if (args.map is None) != ("clearance_cm" not in req):
        raise ValueError("Use clearance_cm and --map together; without both the search is ground-only.")
    island = terrain_path(args.base_level, offline=args.offline)
    with inspect_clearance(args.map, args.meshes, args.receipt) as (solids, hashes, missing):
        report, png = find_sites(island, bounds, req, samples=args.samples or 128, top_view=args.out is not None,
                                 solids=solids, hashes=hashes, missing=missing)
    if args.map is not None and file_sha256(args.map) != (hashes.get("project_sha256") or hashes["pugc_sha256"]):
        raise cli.CliError(cli.FAILED, "site_map_changed", "Source map changed during site search.",
                           "Retry with a stable source map.")
    sidecar = args.map.with_suffix(".pugc.json") if args.map and args.map.suffix.lower() == ".pugc" else None
    if sidecar is not None and file_sha256(args.receipt or sidecar) != hashes["receipt_sha256"]:
        raise cli.CliError(cli.FAILED, "site_receipt_changed", "Receipt changed during site search.",
                           "Retry with a stable map and receipt.")
    artifacts, outputs = [], []
    if args.out and png is not None:
        outputs.append((args.out, png))
        artifacts.append("top_view")
    payload = json_bytes(report)
    report_sha = sha256(payload).hexdigest()
    if args.sites_report:
        outputs.append((args.sites_report, payload))
        artifacts.append("sites_report")
    paths = _save_outputs(outputs, (args.sites, island, args.map, args.receipt, sidecar, args.meshes))
    compact = {"units": "cm", "mode": req["mode"], "report_sha256": report_sha,
               "sites": [{k: p[k] for k in ("id", "center_xy_cm", "yaw_deg", "min_z_cm", "max_z_cm", "relief_cm",
                                             "shore_distance_cm", "clearance")} for p in report["options"]],
               "search": report["stop_reason"], "exact_checked": report["exact_checked"],
               "unprocessed": report["unprocessed_windows"]}
    if not report["options"]:
        compact["rejections"] = report["rejections"]
        compact["closest_rejected"] = {key: {k: v[k] for k in ("center_xy_cm", "yaw_deg", "deviation_cm")}
                                       for key, v in report["closest_rejected"].items()}
    if not args.sites_report:
        compact["details"] = "Use --sites-report REPORT.json for full measurements, source hashes, scope and site-frame."
    diagnostics = []
    if missing:
        diagnostics = [cli.diagnostic("site_clearance_unavailable", f"Unavailable placement meshes: {missing[:8]!r}.",
                                      "Supply a complete mesh archive; no site has been called clear.")]
    code = cli.RESOURCE if missing else 0 if report["options"] else cli.FINDINGS
    return cli.response({**compact, "surface": "terrain"}, artifacts=dict(zip(artifacts, paths, strict=True)), diagnostics=diagnostics,
                        exit_code=code)


def run_frame(args):
    from .ugc_project import raw_with_receipt
    data = args.report.read_bytes()
    digest = sha256(data).hexdigest()
    if digest != args.expect_report_sha256:
        raise cli.CliError(cli.FAILED, "site_report_changed", "Site letters belong to the exact report.",
                           "Read the current report and confirm the intended option.")
    report = json.loads(data)
    if not isinstance(report, dict) or report.get("schema") != REPORT or report.get("coordinate_space") != SPACE:
        raise ValueError(f"Expected a {REPORT} report in game centimetres.")
    island = terrain_path(args.base_level, offline=args.offline)
    if file_sha256(island) != report["base_level_sha256"]:
        raise cli.CliError(cli.FAILED, "site_island_changed", "Island does not match the report.", "Repeat site search.")
    if args.receipt is not None and (args.map is None or args.map.suffix.lower() != ".pugc"):
        raise ValueError("--receipt requires a PUGC source.")
    if "project_sha256" in report or "pugc_sha256" in report:
        is_binary = "pugc_sha256" in report
        target_hash = report["pugc_sha256" if is_binary else "project_sha256"]
        if args.map is None or (args.map.suffix.lower() == ".pugc") != is_binary or file_sha256(args.map) != target_hash:
            raise cli.CliError(cli.FAILED, "site_map_changed", "Supply the same source map to transfer a site frame.",
                               "Repeat site search if the source map changed.")
        if is_binary:
            metadata_path = args.receipt or args.map.with_suffix(".pugc.json")
            _, metadata = raw_with_receipt(args.map, metadata_path)
            if metadata["pugc_sha256"] != target_hash or file_sha256(metadata_path) != report["receipt_sha256"]:
                raise cli.CliError(cli.FAILED, "site_receipt_changed", "PUGC receipt is not bound to the report's map.",
                                   "Supply matching map and receipt, or find new sites.")
        if file_sha256(args.meshes) != report["mesh_sha256"]:
            raise cli.CliError(cli.FAILED, "site_meshes_changed", "Mesh archive does not match the report.",
                               "Supply the original archive or repeat site search.")
    elif args.map is not None:
        raise ValueError("An unchecked ground-only report cannot confirm clearance for a map. Repeat area --sites with --map.")
    matches = [p for p in report["options"] if p.get("id") == args.site]
    if len(matches) != 1:
        raise ValueError("Choose an available option from this report.")
    p = matches[0]
    return cli.response({"site": args.site, "report_sha256": digest, "base_level_sha256": report["base_level_sha256"],
                         **{k: report[k] for k in ("mesh_sha256", "project_sha256", "pugc_sha256", "receipt_sha256") if k in report},
                         "origin_cm": p["origin_cm"], "yaw_deg": p["yaw_deg"], "origin_z_method": p["origin_z_method"],
                         "place_assembly": {"op": "place_assembly", "assembly": args.assembly, "id": args.id,
                                            "at_cm": p["origin_cm"], "yaw_deg": p["yaw_deg"]},
                         "shore_vector_cm": p["shore_vector_cm"],
                         "follow_up": "Confirm assembly pivot, deck height and support, then verify actual entry and route."})
