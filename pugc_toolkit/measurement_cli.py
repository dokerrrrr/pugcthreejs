"""Command-line terrain and width checks."""
from pathlib import Path
import json
from math import isfinite

from . import cli_protocol as cli
from .game_space import HORIZONTAL_AXES
from .resources import MESHES


def add_commands(commands):
    terrain = commands.add_parser("terrain", help="Query island ground height in game centimetres")
    terrain.add_argument("x_cm", type=float)
    terrain.add_argument("y_cm", type=float)
    area = commands.add_parser("area", aliases=["terrain-area"], help="Measure elevation over a rectangle on a map")
    area.add_argument("bounds_cm", type=float, nargs=4, metavar="CM", help="XMIN YMIN XMAX YMAX in game centimetres")
    area.add_argument("--out", type=Path, help="Write a top-down PNG showing elevation")
    area.add_argument("--map", type=Path, help="Project JSON or built PUGC")
    area.add_argument("--receipt", type=Path, help="Placement metadata for a built PUGC")
    area.add_argument("--meshes", type=Path, default=MESHES)
    area.add_argument("--surface", choices=("terrain", "placements", "top"),
                      help="Explicit measurement: island, placed geometry, or highest across both; otherwise respect --map author ground_mode")
    area.add_argument("--no-island", action="store_true", help="Use placed geometry across the map")
    area.add_argument("--ids", nargs="+", help="Limit placed geometry to these instance IDs")
    area.add_argument("--z-range-cm", type=float, nargs=2, metavar=("MIN", "MAX"), help="Consider hits in this Z band")
    area.add_argument("--samples", type=int, help="Samples along the longer axis (default 128 for map geometry)")
    area.add_argument("--grid", action="store_true", help="Include the sampled XY axes and Z grid in JSON")
    area.add_argument("--sites", type=Path, help="Find verified site options from a schema-1 request JSON")
    area.add_argument("--sites-report", type=Path, help="Write the full reproducible site report JSON (with --sites)")
    frame = commands.add_parser("site-frame", help="Turn one exact reported site letter into a place_assembly frame")
    frame.add_argument("report", type=Path)
    frame.add_argument("site", choices=("A", "B", "C"))
    frame.add_argument("--expect-report-sha256", required=True)
    frame.add_argument("--assembly", required=True)
    frame.add_argument("--id", required=True)
    frame.add_argument("--map", type=Path)
    frame.add_argument("--receipt", type=Path)
    frame.add_argument("--meshes", type=Path, default=MESHES)
    for command in (terrain, area, frame):
        command.add_argument("--base-level", type=Path)
        command.add_argument("--offline", action="store_true", help="Use only the cached or supplied island")
    fit = commands.add_parser("fit", help="Measure a native pivot and suggest terrain seating at fixed XY")
    fit.add_argument("object_id", type=int)
    fit.add_argument("--yaw-deg", type=float, default=0)
    fit.add_argument("--scale", type=float, nargs=3, default=(1, 1, 1))
    fit.add_argument("--at-xy-cm", type=float, nargs=2, metavar=("X", "Y"))
    fit.add_argument("--tolerance-cm", type=float, default=1)
    fit.add_argument("--meshes", type=Path, default=MESHES)
    fit.add_argument("--base-level", type=Path)
    fit.add_argument("--expect-mesh-sha256")
    fit.add_argument("--offline", action="store_true", help="Use only the cached or supplied island")
    measure = commands.add_parser("measure-gap", help="Measure signed separation of opposing planes in a saved map")
    measure.add_argument("pugc", type=Path)
    measure.add_argument("anchor")
    measure.add_argument("other")
    measure.add_argument("--axis", choices=HORIZONTAL_AXES, default="+X")
    measure.add_argument("--expected-cm", type=float, help="Positive for spacing, zero for flush, negative for embedding")
    measure.add_argument("--tolerance-cm", type=float, default=1)
    measure.add_argument("--support", choices=("terrain", "water"))
    measure.add_argument("--receipt", type=Path)
    measure.add_argument("--meshes", type=Path, default=MESHES)
    measure.add_argument("--base-level", type=Path)
    measure.add_argument("--out", type=Path)
    scan = commands.add_parser("scan-gaps", help="Verify unintended seams in playable primary geometry, with a route and independent evidence")
    scan.add_argument("pugc", type=Path)
    scan.add_argument("--receipt", type=Path)
    scan.add_argument("--meshes", type=Path, default=MESHES)
    scan.add_argument("--play-area", type=Path, help="Play-area JSON (otherwise MAP.play.json); no unscoped fallback")
    scan.add_argument("--base-level", type=Path, help="Verified offline starting-island GLB when routes use native terrain")
    scan.add_argument("--design-reference", type=Path, help="Registered opaque structural GLB, if specified by profile")
    scan.add_argument("--checks", type=Path, help="Existing authored schema-1 route checks; otherwise MAP.checks.json")
    scan.add_argument("--route-radius-cm", type=float, default=850, help="Local route neighbourhood radius, not a global gameplay-boundary claim (default 850 cm)")
    scan.add_argument("--primary-assembly", action="append", default=[], help="Author-approved structural assembly; repeat for whole groups")
    scan.add_argument("--approved-baseline", type=Path, help="Independent approved previous PUGC with pinned stable-ID receipt. Not an arbitrary prior draft.")
    scan.add_argument("--baseline-receipt", type=Path, help="Explicit companion receipt for approved baseline")
    scan.add_argument("--include-review",action="store_true",help="Separate unconfirmed measurements; never count these as defects")
    scan.add_argument("--probe-depth-cm", type=float, default=75, help="Local open depth on each side (12–75 cm); lower for shallow structural surface gaps; same independent intent required")
    scan.add_argument("--min-gap-cm", type=float, default=1.)
    scan.add_argument("--max-gap-cm", type=float, default=30.)
    scan.add_argument("--min-run-cm", type=float, default=45.)
    scan.add_argument("--step-cm", type=float, default=6.)
    scan.add_argument("--fail-on-priority", action="store_true", help="Exit 2 only on proved primary defects")


def run(args):
    try:
        from .placement_geometry import PlacementGeometry, terrain_path, terrain_height, verify_gap
        from .ugc_project import save_json

        artifacts = {}
        if args.command == "scan-gaps":
            from .gap_scan import inspect_map

            data = inspect_map(args.pugc, args.meshes, args.receipt, play_area=args.play_area, design_reference=args.design_reference, base_level=args.base_level, checks=args.checks,route_radius_cm=args.route_radius_cm,primary_assemblies=args.primary_assembly,approved_baseline=args.approved_baseline,baseline_receipt=args.baseline_receipt, probe_depth_cm=args.probe_depth_cm, include_review=args.include_review, minimum=args.min_gap_cm,
                               maximum=args.max_gap_cm, min_run=args.min_run_cm, step=args.step_cm)
            fail = args.fail_on_priority and data["priority_locations"] > 0
            partial=data["verdict"]=="incomplete_no_independent_intent"
            result = cli.response(data, diagnostics=[cli.diagnostic(
                "verified_primary_seams", "Confirmed primary geometry gaps found.", "Inspect the reported positions and proof; the map has not been edited."
            )] if fail else [cli.diagnostic("incomplete_gap_qa","Geometry-only investigation, not a clean-map verdict.","Supply independent design intent.",severity="warning")] if partial else [], exit_code=cli.FINDINGS if fail else cli.RESOURCE if partial else 0)
        elif args.command == "terrain":
            height = terrain_height(terrain_path(args.base_level, offline=args.offline), args.x_cm, args.y_cm)
            result = cli.response({"position_cm": [args.x_cm, args.y_cm], "terrain_z_cm": height,
                                   "water_z_cm": 0, "coverage": "complete"})
        elif args.command == "site-frame":
            from .terrain_sites import run_frame
            result = run_frame(args)
        elif args.command in {"area", "terrain-area"} and args.sites is not None:
            from .terrain_area import terrain_bounds
            from .terrain_sites import run_sites
            result = run_sites(args, terrain_bounds(args.bounds_cm))
        elif args.command in {"area", "terrain-area"}:
            if args.sites_report is not None:
                raise ValueError("--sites-report requires --sites.")
            from .terrain_area import sampled_area, terrain_area, terrain_bounds
            from .ugc_storage import atomic_write, lock_outputs, output_paths

            bounds = terrain_bounds(args.bounds_cm)
            output = args.out
            if output is not None and output.suffix.lower() != ".png":
                raise ValueError("Choose a PNG file for the top view")
            from .ground_mode import area_surface
            from .terrain_area import area_map_snapshot
            snapshot, ground_mode = None, None
            # An explicit --surface terrain is a context survey that historically ignores --map.
            if args.map is not None and args.surface != "terrain":
                snapshot = area_map_snapshot(args.map, args.receipt)
                ground_mode = snapshot[3]
            surface = (area_surface(ground_mode, args.surface, args.no_island, args.ids) if args.map is not None
                       else args.surface or ("placements" if args.no_island else "terrain"))
            if (surface != "terrain" and args.map is None or surface == "terrain" and args.no_island
                    or args.ids and surface == "terrain"):
                raise ValueError("Use --map for placed geometry and an island source for terrain")
            if args.receipt is not None and (args.map is None or args.map.suffix.lower() != ".pugc"):
                raise ValueError("--receipt requires a .pugc source")
            if args.samples is not None and not 2 <= args.samples <= 1024:
                raise ValueError("--samples must be between 2 and 1024")
            z_range = args.z_range_cm
            if z_range is not None and (not all(map(isfinite, z_range)) or z_range[0] > z_range[1]):
                raise ValueError("Expected finite Z bounds ordered MIN MAX")
            island = terrain_path(args.base_level, offline=args.offline) if surface != "placements" and not args.no_island else None
            diagnostics = []
            if surface == "terrain" and not (args.grid or args.samples is not None or z_range is not None):
                data, png = terrain_area(island, bounds, top_view=output is not None)
                data.update(surface="terrain", method="clipped_terrain_triangles")
            else:
                data, png, diagnostics = sampled_area(
                    bounds, island=island, source=args.map if surface != "terrain" else None, meshes=args.meshes,
                    receipt=args.receipt, ids=set(args.ids) if args.ids else None, samples=args.samples or 128,
                    z_range=z_range or (-float("inf"), float("inf")), surface=surface,
                    top_view=output is not None, grid=args.grid, map_snapshot=snapshot)
                if z_range is not None:
                    data["z_range_cm"] = z_range
                if args.ids:
                    data["ids"] = args.ids
            if snapshot is not None:
                data.update(ground_mode=ground_mode or "unmarked", surface_selection=(
                    "explicit" if args.surface or args.no_island or (args.ids and ground_mode is not None)
                    else "author_intent" if ground_mode else "legacy_default"))
                data.update(snapshot[2])
            data.update(units="cm", details="pugc area ... --grid" if data["method"] == "highest_hit_per_sample"
                        else "pugc area ... --out PATH.png")
            if png is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                sidecar = args.map.with_suffix(".pugc.json") if args.map and args.map.suffix.lower() == ".pugc" else None
                (output,) = output_paths((output,), inputs=(island, args.map, sidecar, args.receipt, args.meshes))
                with lock_outputs((output,)):
                    atomic_write(output, png)
                artifacts["top_view"] = output
            if data["coverage_fraction"] < 1:
                diagnostics.append(cli.diagnostic(
                    ("terrain_uncovered" if data["coverage"] == "none" else "terrain_partial") if surface == "terrain"
                    else ("area_uncovered" if data["coverage_fraction"] == 0 else "area_partial"),
                    "Some of the rectangle has no measured surface.",
                    "Use coverage_fraction or adjust bounds, selected surfaces or Z range.", path=args.map or island,
                    field="bounds_cm"))
            result = cli.response(data, artifacts=artifacts, diagnostics=diagnostics,
                                  exit_code=cli.RESOURCE if diagnostics else 0)
        elif args.command == "fit":
            from .contact_geometry import fit_asset
            from .source_ref import is_sha256
            if args.expect_mesh_sha256 is not None and (not is_sha256(args.expect_mesh_sha256) or args.expect_mesh_sha256.lower() != args.expect_mesh_sha256):
                raise ValueError("--expect-mesh-sha256 requires a lowercase SHA-256.")
            if args.base_level is not None and args.at_xy_cm is None:
                raise ValueError("--base-level requires --at-xy-cm.")
            island = terrain_path(args.base_level, offline=args.offline) if args.at_xy_cm is not None else None
            data = fit_asset(args.object_id, PlacementGeometry(args.meshes, island), yaw=args.yaw_deg,
                             scale=args.scale, xy=args.at_xy_cm, island=island, tolerance=args.tolerance_cm,
                             expected_mesh=args.expect_mesh_sha256)
            fail = data.get("status") == "fail"
            result = cli.response(data, diagnostics=[cli.diagnostic(
                "fit_terrain_uneven", "Not all contact points can sit on the terrain at the same pivot height.",
                "Review terrain or select another XY/rotation.", field="--at-xy-cm")] if fail else [],
                exit_code=cli.FINDINGS if fail else 0)
        else:
            geometries = PlacementGeometry(args.meshes, args.base_level)
            data = verify_gap(args.pugc, args.anchor, args.other, args.axis, geometries,
                              expected=args.expected_cm, tolerance=args.tolerance_cm,
                              support=args.support, receipt=args.receipt)
            if args.out:
                from .ugc_storage import output_paths

                (output,) = output_paths((args.out,), inputs=(args.pugc, args.pugc.with_suffix(".pugc.json"),
                                                              args.receipt, args.meshes, args.base_level))
                save_json(output, data)
                artifacts["report"] = output
            findings = [] if data["fits"] else [cli.diagnostic("gap_mismatch", "The passage or contact is out of tolerance.",
                                                               "Check the reported gap and the support planes.")]
            result = cli.response(data, artifacts=artifacts, diagnostics=findings,
                                  exit_code=cli.FINDINGS if findings else 0)
    except ModuleNotFoundError as exc:
        if exc.name not in {"numpy", "PIL"}:
            raise
        data = {"coverage": "partial"}
        if args.command == "fit":
            data.update(status="unavailable", pivot=None)
        result = cli.response(data, diagnostics=[cli.diagnostic(
            "geometry_dependencies_missing", str(exc), "Install the toolkit with the [geometry] extra.",
        )], exit_code=cli.RESOURCE)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=getattr(args, "pugc", None),
                                code="invalid_map" if args.command == "measure-gap" else "invalid_input")
        if result["exit_code"] == cli.RESOURCE:
            result["data"]["coverage"] = "partial"
            if args.command == "fit":
                result["data"].update(status="unavailable", pivot=None)
    if args.json:
        return result
    print(json.dumps(result if args.command in {"area", "terrain-area"} and result["diagnostics"] else
                     result["data"] or result["diagnostics"], ensure_ascii=False, indent=2))
    return result["exit_code"]
