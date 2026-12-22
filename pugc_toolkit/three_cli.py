"""CLI entry points for headless rendering and geometry tools."""
import json
from hashlib import sha256
from pathlib import Path

from . import cli_protocol as cli
from .base_level import add_arguments as base_arguments, resolve_base_level
from .resources import CATALOG, MESHES, PROFILE, TEXTURES


def add_scene_arguments(parser):
    from .materials import BINDING_POLICIES

    base_arguments(parser)
    parser.add_argument("--offline", action="store_true", help="Use only the cached or supplied island")
    parser.add_argument("--meshes", type=Path, default=MESHES)
    parser.add_argument("--profile", type=Path, default=PROFILE)
    parser.add_argument("--textures", type=Path)
    parser.add_argument("--bindings", type=Path)
    parser.add_argument("--binding-policy", choices=BINDING_POLICIES, default="best-effort")
    parser.add_argument("--allow-partial-materials", action="store_true")


def add_commands(commands):
    preview = commands.add_parser("preview", help="Render a written PUGC map in Three.js")
    flight = commands.add_parser("flythrough", help="Render a timed camera path to MP4")
    flight.add_argument("--path", type=Path, required=True, help="JSON camera keyframes")
    flight.add_argument("--ffmpeg", type=Path, help="FFmpeg executable with libx264")
    compare = commands.add_parser("compare", help="Compare a written map with reference cameras")
    compare.add_argument("source", type=Path)
    compare.add_argument("--cameras", nargs="+")
    compare.add_argument("--strict", action="store_true")
    camera = preview.add_mutually_exclusive_group()
    camera.add_argument("--camera", help="ID or name of a reference camera")
    camera.add_argument("--camera-file", type=Path, help="JSON camera pose in game coordinates")
    camera.add_argument("--eye-cm", type=float, nargs=3, metavar=("X", "Y", "Z"), help="Perspective camera position in game coordinates")
    preview.add_argument("--target-cm", type=float, nargs=3, metavar=("X", "Y", "Z"), help="Aim the perspective camera at this game position")
    preview.add_argument("--fov-deg", type=float, help="Vertical field of view for --eye-cm (default 50 degrees)")
    preview.add_argument("--roll-deg", type=float, help="Camera roll around its local Z axis")
    preview.add_argument("--clip-cm", type=float, nargs=2, metavar=("NEAR", "FAR"))
    preview.add_argument("--ortho-height-cm", type=float, help="Orthographic field height in centimetres")
    preview.add_argument("--reference", type=Path)
    preview.add_argument("--view", choices=("top", "side", "iso", "approach"), help="Preset view (default iso)")
    preview.add_argument("--pick-index", type=Path, help="Write a pixel index paired with the PNG for pugc pick")
    preview.add_argument("--pick-depth", action="store_true", help="Register a depth plane and the exact camera in the pick index")
    preview.add_argument("--report", type=Path, help="Write complete camera and material evidence as JSON")
    preview.add_argument("--contact-sheet", type=Path, help="Write a PNG sheet plus the original indexed panel frames")
    preview.add_argument("--annotated", type=Path, help="Write a separate PNG copy labeled with visible IDs")
    preview.add_argument("--zoom", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"),
                         help="Original pixel rectangle to enlarge; right and bottom are excluded")
    preview.add_argument("--zoom-out", type=Path, help="Write the enlarged pixels to this separate PNG")
    preview.add_argument("--zoom-scale", type=int, default=2, help="Nearest-neighbor integer enlargement (1–8)")
    preview.add_argument("--mask-id", help="Render this exact placement alone in the same camera")
    preview.add_argument("--mask-out", type=Path, help="Write a separate target-only PNG and accompanying .pick")
    preview.add_argument("--margin", type=float, default=.08, help="Framing margin on each side (0–0.35)")
    preview.add_argument("--style", choices=("diagnostic", "material-check", "presentation"), default="diagnostic")
    preview.add_argument("--render-profile", type=Path, help="JSON with light, exposure, fog and water settings")
    for shot in (preview, flight):
        shot.add_argument("--size", nargs=2, type=int, default=(1280, 720), metavar=("WIDTH", "HEIGHT"))
    frame = preview.add_mutually_exclusive_group()
    frame.add_argument("--ids", nargs="+")
    frame.add_argument("--frame", choices=("objects", "all", "island"), default="objects")
    frame.add_argument("--focus", help="Frame a placement ID or an assembly name")
    for sub in (preview, compare, flight):
        sub.add_argument("pugc", type=Path)
        sub.add_argument("--receipt", type=Path)
        sub.add_argument("--no-island", action="store_true")
        sub.add_argument("--mode", choices=("geometry", "textured"),
                         help="Defaults to textured with --textures or --bindings, otherwise geometry")
        sub.add_argument("--chromium", type=Path)
        sub.add_argument("--out", type=Path, required=True)
        add_scene_arguments(sub)
    for sub in (preview, compare):
        sub.add_argument("--project", type=Path, help="Project containing reference annotations")
        sub.add_argument("--scene", help="Scene name inside the reference archive")

    bundle = commands.add_parser("viewset", help="Capture fixed plan, axon and eye views of one saved map")
    bundle.add_argument("pugc", type=Path)
    bundle.add_argument("--spec", type=Path, required=True)
    bundle.add_argument("--expect-pugc-sha256", required=True)
    bundle.add_argument("--out", type=Path, required=True, help="New viewset directory")
    bundle.add_argument("--receipt", type=Path)
    bundle.add_argument("--no-island", action="store_true")
    bundle.add_argument("--mode", choices=("geometry", "textured"))
    bundle.add_argument("--chromium", type=Path)
    add_scene_arguments(bundle)
    check = commands.add_parser("viewset-check", help="Verify originals and comparison conditions without rendering")
    check.add_argument("viewset", type=Path)
    check.add_argument("--map", type=Path)
    check.add_argument("--expect-viewset-sha256")
    check.add_argument("--other", type=Path)
    check.add_argument("--other-map", type=Path)
    check.add_argument("--expect-other-sha256")

    audit = commands.add_parser("audit", help="Audit a written map with CPU geometry")
    audit.add_argument("pugc", type=Path)
    audit.add_argument("--project", required=True, type=Path)
    audit.add_argument("--meshes", type=Path, default=MESHES)
    audit.add_argument("--profile", type=Path, default=PROFILE)
    audit.add_argument("--receipt", type=Path)
    audit.add_argument("--origin-x-cm", type=float)
    audit.add_argument("--out", required=True, type=Path)
    audit.add_argument("--strict", action="store_true")
    audit.add_argument("--require", nargs="+", choices=("road_joins", "viewpoints", "approved_road"), default=())


def prepare(args, island):
    from .materials import read_bindings
    from .scene import map_scene, texture_scene
    from .ugc_project import load_json

    result = map_scene(args.pugc, args.meshes, receipt_path=args.receipt, profile=args.profile, island=island)
    if args.mode == "textured":
        bindings = read_bindings(args.bindings)
        texture_scene(result, args.textures, load_json(CATALOG / "texture_material_candidates.json"), bindings,
                      meshes=args.meshes, policy=args.binding_policy)
    return result


def missing_meshes(scene, path):
    return [cli.missing_mesh(path, instance_id=row["instance"], object_id=row["objectId"])
            for row in scene.manifest["missing_meshes"]]


def render_coverage(args, scene):
    geometry = missing_meshes(scene, args.meshes)
    material = any(row["severity"] == "error" for row in scene.material_diagnostics)
    diagnostics = [*geometry, *scene.material_diagnostics]
    data = {"coverage": "partial" if geometry or material else "complete",
            "geometry_coverage": "partial" if geometry else "complete",
            "material_coverage": ("partial" if material else "complete") if args.mode == "textured" else "not_requested",
            **scene.material_report}
    alpha_known = data["material_coverage"] == "complete" and all(
        row.get("alpha_mode") in {"opaque", "cutout"}
        for model in scene.manifest["models"].values() for row in model.get("materials", ()))
    data["alpha_cutouts"] = "verified" if alpha_known else "unverified"
    return data, diagnostics, cli.RESOURCE if geometry or (material and not args.allow_partial_materials) else 0


def _observed(provenance, camera, resolution, coverage):
    from .ugc_storage import json_bytes

    return {
        **{key: value for key, value in provenance.items() if value is not None},
        "material_coverage": coverage["material_coverage"],
        "geometry_coverage": coverage["geometry_coverage"], "alpha_cutouts": coverage["alpha_cutouts"],
        "camera_sha256": sha256(json_bytes(camera)).hexdigest(),
        "render_fingerprint": sha256(json_bytes({"sources": provenance, "camera": camera,
                                                 "size": resolution})).hexdigest(),
    }


def _contact_sheet(render, url, scene, args, ids, artifacts, provenance, coverage):
    from PIL import Image, ImageDraw

    from .frame_annotation import VIEWS, write_sheet
    from .pick_index import publish_frame
    from .preview_tools import fitted_camera

    width, height = 400, 255
    sheet = Image.new("RGB", (width * len(VIEWS), height + 27), "#28313c")
    draw = ImageDraw.Draw(sheet)
    poses, panels = {}, []
    for i, view in enumerate(VIEWS):
        camera, pose, _ = fitted_camera(scene, view, (width, height), ids, args.frame, args.margin)
        frame, index = artifacts[f"panel_{view}"], artifacts[f"index_{view}"]
        png, _, pixels = render.capture(url, frame, resolution=(width, height), camera=camera, preset=view,
                                        ids=ids, island=False, pick=coverage["geometry_coverage"] == "complete")
        observation = _observed(provenance, camera, (width, height), coverage)
        hashes = publish_frame(frame, index, png=png, pixels=pixels, resolution=(width, height),
                               manifest=scene.manifest, observation=observation)
        with Image.open(frame) as image:
            sheet.paste(image, (width * i, 0))
        draw.text((width * i + 12, height + 7), view.title(), fill="white")
        poses[view] = pose
        panels.append({"view": view, "rect_px": [width * i, 0, width * (i + 1), height], "scale": 1,
                       "frame": frame.name, "index": index.name, "resolution": [width, height], "camera": camera,
                       **hashes, **{key: observation[key] for key in ("camera_sha256", "render_fingerprint")}})
    output = artifacts["contact_sheet"]
    write_sheet(sheet, output, artifacts["panel_map"], {
        "schema": 1, "sheet": output.name, "pugc_sha256": provenance["pugc_sha256"], "panels": panels,
        "rule": "Only listed image rectangles map to original pixels; captions and margins are not pickable.",
    })
    return poses


def preview(args, scene, project, origin, island):
    import numpy as np

    from .camera_motion import FIELDS, camera_record
    from .game_space import game_to_view
    from .frame_annotation import VIEWS, annotate, contact_paths, crop
    from .pick_index import publish_frame
    from .preview_tools import camera_review, fitted_camera, render_profile, sight_obstruction
    from .rendering import renderer
    from .scene import reference_scene
    from .ugc_project import load_json
    from .ugc_storage import atomic_write, json_bytes, output_paths
    from .web_assets import load_web_bundle

    camera = None
    pose = {}
    preset = args.view or "iso"
    width, height = args.size
    if not 1 <= width <= 4096 or not 1 <= height <= 4096 or args.out.suffix.lower() != ".png":
        raise ValueError("Choose a PNG output and dimensions from 1 to 4096")
    if not 0 <= args.margin <= .35:
        raise ValueError("--margin must be between 0 and 0.35")
    style = render_profile(args.style, load_json(args.render_profile) if args.render_profile else None)
    settings = {field: getattr(args, field) for field in FIELDS if getattr(args, field) is not None}
    if args.camera_file is not None and settings:
        raise ValueError("Put all manual camera settings in --camera-file or pass the camera flags")
    manual = bool(settings or args.camera_file is not None)
    if (manual or args.camera) and (args.ids or args.focus or args.frame != "objects" or args.view is not None):
        raise ValueError("--view, --ids, --focus and --frame require a preset camera")
    if manual:
        camera, info = camera_record(load_json(args.camera_file) if args.camera_file else settings, args.size)
        pose = {"camera_pose": info}
    if args.camera:
        if not args.reference:
            raise ValueError("--camera requires --reference")
        ref = reference_scene(args.reference, project, args.scene, origin=origin)
        matches = [item for item in ref.manifest["cameras"] if args.camera in (item["id"], item["name"])]
        if len(matches) != 1:
            raise cli.CliError(cli.RESOURCE, "camera_unavailable", f"Camera {args.camera} is missing or ambiguous.",
                               "Choose an available camera ID.")
        camera = matches[0]
    instances = scene.manifest["instances"]
    if args.focus:
        ids = [row["id"] for row in instances if row["id"] == args.focus]
        ids = ids or [row["id"] for row in instances if row.get("assembly") == args.focus]
        if not ids:
            raise ValueError(f"Unknown placement or assembly {args.focus!r}")
    else:
        ids = args.ids
    invalid_ids = set(ids or ()) - {row["id"] for row in instances}
    if invalid_ids:
        raise ValueError(f"Unknown placement IDs: {sorted(invalid_ids)}")
    bounds = None
    if camera is None:
        camera, info, bounds = fitted_camera(scene, preset, args.size, ids, args.frame, args.margin)
        pose = {"camera_pose": info}
    review = camera_review(scene, camera, ids)
    coverage, diagnostics, status = render_coverage(args, scene)
    if review["eye_overlaps_bounds"]:
        diagnostics.append(cli.diagnostic("camera_overlaps_bounds", "The camera is inside a placement's bounds.",
                                          "Move the camera or use --view approach.", severity="warning",
                                          instance_id=review["eye_overlaps_bounds"][0]))
    if ids and pose and (obstacle := sight_obstruction(scene, camera, np.asarray(
            game_to_view(pose["camera_pose"]["target_cm"])), set(ids))):
        review["sight_obstruction"] = obstacle
        diagnostics.append(cli.diagnostic("camera_target_blocked", "Render geometry obstructs the camera target.",
                                          "Choose a different approach or raise the camera.", severity="warning",
                                          instance_id=obstacle["instance_id"], object_id=obstacle["object_id"]))
    if review["cropped"]:
        diagnostics.append(cli.diagnostic("camera_crops_placements", "Some placement bounds meet the frame edge.",
                                          "Increase framing margin or use --focus.", severity="warning",
                                          instance_id=review["cropped"][0]))
    render_options = dict(camera=camera, resolution=(width, height), preset=preset,
                          ids=ids, island=args.frame != "objects")
    if (args.annotated or args.pick_depth) and not args.pick_index:
        raise ValueError("--annotated and --pick-depth require the original --pick-index.")
    mask_scene, mask_record = None, None
    if args.mask_id is not None or args.mask_out:
        from dataclasses import replace

        if not args.mask_id or not args.mask_out or not args.pick_index or args.mask_out.suffix.lower() != ".png":
            raise ValueError("Use --mask-id with a .png --mask-out and the original --pick-index.")
        mask_record = next(((i, item) for i, item in enumerate(instances) if item["id"] == args.mask_id), None)
        if mask_record is None:
            raise ValueError("The requested mask ID does not exist in this scene.")
        if coverage["geometry_coverage"] != "complete" or not mask_record[1].get("model"):
            raise cli.CliError(cli.RESOURCE, "pick_coverage_partial", "Incomplete scene geometry cannot certify this mask.",
                               "Supply meshes for the scene and rerender.", instance_id=args.mask_id)
        model_key = mask_record[1]["model"]
        mask_scene = replace(scene, manifest={**scene.manifest, "instances": [mask_record[1]], "environment": None,
                                              "models": {model_key: scene.manifest["models"][model_key]}})
    if bool(args.zoom) != bool(args.zoom_out):
        raise ValueError("Use both --zoom and --zoom-out.")
    if args.zoom:
        x0, y0, x1, y1 = args.zoom
        if (not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height) or not 1 <= args.zoom_scale <= 8
                or max(x1 - x0, y1 - y0) * args.zoom_scale > 4096):
            raise ValueError("Choose a rectangle inside the original and a zoom scale from 1 to 8, up to 4096 pixels.")
    requested = {key: path for key, path in (("frame", args.out), ("pick_index", args.pick_index),
                 ("report", args.report), ("contact_sheet", args.contact_sheet), ("annotated", args.annotated),
                 ("zoom", args.zoom_out)) if path}
    if any(path and path.suffix.lower() != ".png" for path in (args.contact_sheet, args.annotated, args.zoom_out)):
        raise ValueError("Contact sheets, annotated views and enlarged crops require .png outputs.")
    if args.contact_sheet:
        requested.update(contact_paths(args.contact_sheet))
    if args.mask_out:
        requested.update(mask_frame=args.mask_out, mask_index=args.mask_out.with_suffix(".pick"))
    for path in requested.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    artifacts = dict(zip(requested, output_paths(requested.values(), inputs=(*inputs(args), island)), strict=True))
    output = artifacts["frame"]
    environment = scene.manifest["environment"]
    provenance = {"pugc_sha256": scene.manifest["pugc_sha256"], "project_sha256": scene.manifest["project_sha256"],
                  "mesh_sha256": scene.manifest["mesh_sha256"], "material_sha256": coverage.get("material_sha256"),
                  "island_sha256": environment.get("island_sha256") if environment else None,
                  "renderer_sha256": sha256(load_web_bundle()["/render.js"]).hexdigest(),
                  "render_profile_sha256": sha256(json_bytes(style)).hexdigest()}
    observation = _observed(provenance, camera, args.size, coverage)
    fingerprint = observation["render_fingerprint"]
    poses, capture_hashes = {}, {}
    with renderer(scene, *([mask_scene] if mask_scene else []),
                  chromium=args.chromium, profile=style) as (render, urls):
        url = urls[0]
        if "pick_index" in artifacts:
            png, metrics, pixels = render.capture(
                url, output, pick=coverage["geometry_coverage"] == "complete", pick_depth=args.pick_depth,
                **render_options)
            depth = None
            if args.pick_depth and pixels is not None:
                depth = {"plane": pixels["depth"], "camera": pixels["camera"]}
                pixels = pixels["ids"]
                observation["captured_map"] = str(args.pugc.absolute())
            capture_hashes = publish_frame(output, artifacts["pick_index"], png=png, pixels=pixels,
                                          resolution=(width, height), manifest=scene.manifest, observation=observation,
                                          depth=depth)
        else:
            metrics = render.frame(url, output, **render_options)
        if mask_scene:
            mask_frame, mask_index = artifacts["mask_frame"], artifacts["mask_index"]
            png, _, pixels = render.capture(urls[1], mask_frame, camera=camera, resolution=(width, height),
                                            ids=None, island=False, preset=preset, pick=True)
            mask_hashes = publish_frame(mask_frame, mask_index, png=png, pixels=pixels, resolution=(width, height),
                                        manifest=mask_scene.manifest, observation={
                **observation, "target_only": args.mask_id, "target_record_index": mask_record[0]})
        if "contact_sheet" in artifacts:
            poses = _contact_sheet(render, url, scene, args, ids, artifacts, provenance, coverage)
    if args.annotated:
        annotate(output, artifacts["pick_index"], artifacts["annotated"])
    if args.zoom_out:
        crop(output, artifacts["zoom"], args.zoom, args.zoom_scale)
    projected = review.pop("projected_bounds_ndc")
    data = {**provenance, **coverage, **pose, "render_fingerprint": fingerprint, "render_profile": style,
            "camera": args.camera or ("manual" if manual else preset), "resolution": [width, height],
            "frame_bounds_m": bounds.tolist() if bounds is not None else None,
            "camera_review": review, "render": metrics}
    if capture_hashes:
        data.update(capture_hashes, camera_sha256=observation["camera_sha256"])
    if args.pick_depth:
        data["depth_recorded"] = depth is not None
    if mask_scene:
        data["target_mask"] = {"id": args.mask_id, "record_index": mask_record[0], **mask_hashes}
    if args.zoom:
        data["zoom_source"] = {"rect_px": args.zoom, "scale": args.zoom_scale}
    if poses:
        data["contact_sheet_cameras"] = poses
        artifacts["panel_frames"] = [artifacts.pop(f"panel_{view}") for view in VIEWS]
        artifacts["panel_indexes"] = [artifacts.pop(f"index_{view}") for view in VIEWS]
    if "report" in artifacts:
        models = [{"model": key, "materials": row["materials"]} for key, row in scene.manifest["models"].items()
                  if "materials" in row]
        atomic_write(artifacts["report"], json_bytes({"data": data, "diagnostics": diagnostics,
                     "projected_bounds_ndc": projected, "materials": models}))
    return cli.response(data, artifacts=artifacts, diagnostics=diagnostics, exit_code=status)


def inputs(args):
    fallback = TEXTURES if args.mode == "textured" and args.textures is None else None
    return tuple(getattr(args, field, None) for field in
                 ("pugc", "receipt", "project", "profile", "meshes", "base_level", "bindings", "textures",
                  "reference", "source", "camera_file", "render_profile")) + (
                      fallback, args.pugc.with_suffix(args.pugc.suffix + ".json"))


def comparison(args, result, project, origin, island):
    from .geometry_report import completion, partial_diagnostics
    from .rendering import renderer
    from .scene import reference_scene
    from .three_compare import compare
    from .ugc_project import save_json
    from .ugc_storage import output_paths

    source = reference_scene(args.source, project, args.scene, island, origin)
    report, cameras = compare(source, result, project, args.cameras, args.strict)
    targets = [args.out / "comparison.json"]
    targets.extend(args.out / frame[side] for frame in report["frames"] for side in ("source", "result"))
    args.out.mkdir(parents=True, exist_ok=True)
    targets = output_paths(targets, inputs=inputs(args))
    report_path, *frames = targets
    if frames:
        with renderer(source, result, chromium=args.chromium) as (render, urls):
            for frame in report["frames"]:
                for side, url in zip(("source", "result"), urls, strict=True):
                    frame[f"{side}_render"] = render.frame(url, args.out / frame[side],
                                                           camera=cameras[frame["camera_id"]],
                                                           resolution=frame["resolution"])
    coverage, diagnostics, status = render_coverage(args, result)
    save_json(report_path, {**report, **coverage})
    for index, finding in enumerate(report["issues"]):
        diagnostics.append(cli.diagnostic("geometry_mismatch",
                           f"{finding['issue']}: {finding['landmark']} / {finding['camera']}",
                           "Inspect the paired frames and correct the placement.", path=report_path,
                           field=f"issues[{index}]", instance_id=finding["instance_ids"][0]))
    diagnostics.extend(partial_diagnostics(report["geometry_check"], report_path))
    return cli.response({**coverage, "pugc_sha256": report["pugc_sha256"], "comparison_key": report["comparison_key"],
                         "geometry_check": report["geometry_check"],
                         "issues": [{key: row[key] for key in ("landmark", "camera", "issue", "instance_ids")}
                                    for row in report["issues"]]},
                        artifacts={"report": report_path, "source_frames": frames[::2], "result_frames": frames[1::2]},
                        diagnostics=diagnostics, exit_code=status or completion(report["geometry_check"]))


def run(args, parser):
    try:
        if args.command == "viewset-check":
            from .signed_viewsets import check
            result = check(args)
        elif args.command == "audit":
            from .audit_route import run as audit

            machine = parser if args.json else cli.MachineParser()
            result = audit(args, machine, machine=True)
        else:
            if args.mode is None:
                args.mode = "textured" if args.textures or args.bindings else "geometry"
            cli.archive_input(args.meshes, "--meshes", machine=True)
            if args.textures:
                cli.archive_input(args.textures, "--textures", machine=True)
            island = None if getattr(args, "no_island", False) else resolve_base_level(args, cli.MachineParser())
            from .project_migration import annotation_origin
            from .ugc_project import load_json

            scene = prepare(args, island)
            if args.command == "viewset":
                from .signed_viewsets import capture
                result = capture(args, scene, *render_coverage(args, scene), island)
            elif args.command == "flythrough":
                from .camera_motion import render_flight

                data, output = render_flight(args, scene, inputs=(*inputs(args), island))
                coverage, diagnostics, status = render_coverage(args, scene)
                data.update(pugc_sha256=scene.manifest["pugc_sha256"], project_sha256=scene.manifest["project_sha256"],
                            **coverage)
                result = cli.response(data, artifacts={"video": output}, diagnostics=diagnostics, exit_code=status)
            else:
                project = load_json(args.project) if args.project else {}
                origin = annotation_origin(project, scene.manifest["annotation_origin_x_cm"])
                result = (preview(args, scene, project, origin, island) if args.command == "preview" else
                          comparison(args, scene, project, origin, island))
    except ModuleNotFoundError as exc:
        if exc.name not in {"numpy", "PIL", "playwright", "trimesh"}:
            raise
        result = cli.response({"coverage": "partial"}, diagnostics=[cli.diagnostic(
            f"{exc.name}_missing", str(exc), "Install the toolkit with the [render] extra."
        )], exit_code=cli.RESOURCE)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=getattr(args, "pugc", None), code="invalid_map")
        if result["exit_code"] == cli.RESOURCE:
            result["data"]["coverage"] = "partial"
    if args.json:
        return result
    print(json.dumps(result["diagnostics"] or result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
