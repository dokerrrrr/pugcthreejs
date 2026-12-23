"""Seat an explicit model anchor on the same authored surface observed in a frame."""
from math import isfinite
from pathlib import Path

from . import cli_protocol as cli
from .game_space import TRANSFORM, transform_cm
from .pick_depth import DEFAULT_MAX_ERROR_CM, reconstruct
from .pick_index import read_pair
from .resources import MESHES, PROFILE, file_sha256, load_placement_geometry
from .source_ref import is_sha256
from .ugc_project import _game_records, _sidecar_path, load_json, raw_with_receipt
from .ugc_storage import output_paths

SUPPORT_TOLERANCE_CM = 1


def _refused(path, message, *, code="point_scene_changed", status=cli.FAILED):
    return cli.CliError(status, code, message, "Recapture and select the surface again in the current scene.",
                        path=path, field="--point-file")


def resolve_point(path, *, current_map=None):
    ref = load_json(path)
    if (not isinstance(ref, dict) or ref.get("schema") != 1 or any(not is_sha256(ref.get(key))
            for key in ("frame_sha256", "index_sha256", "pugc_sha256", "camera_sha256"))
            or any(not isinstance(ref.get(key), str) or not ref[key] for key in ("frame", "index", "map"))):
        raise _refused(path, "Expected an unchanged saved-map point reference.", code="invalid_point_ref", status=cli.INVALID)
    frame, index = Path(ref["frame"]), Path(ref["index"])
    if file_sha256(index) != ref["index_sha256"]:
        raise _refused(path, "The original pick index has changed.")
    expected = {key: ref[key] for key in ("pugc_sha256", "camera_sha256")}
    header, planes = read_pair(index, frame, expect=expected, want_depth=True)
    if (header["frame_sha256"] != ref["frame_sha256"] or header["resolution"] != ref.get("resolution")
            or not all(item is not None for item in planes)):
        raise _refused(path, "The registered frame or depth no longer matches.")
    pixel = ref.get("pixel")
    if (not isinstance(pixel, list) or len(pixel) != 2 or any(type(value) is not int or not 0 <= value < limit
                                                            for value, limit in zip(pixel, header["resolution"]))):
        raise _refused(path, "Invalid original pixel.", code="invalid_point_ref", status=cli.INVALID)
    data = reconstruct(header, planes, pixel)
    if data["kind"] not in {"placement", "terrain"}:
        raise _refused(path, "Use a visible static placement or terrain, not background or water.",
                       code="point_surface_unsupported", status=cli.INVALID)
    if any(ref.get(key) != value for key, value in data.items()):
        raise _refused(path, "The saved point values do not match the original observation.",
                       code="invalid_point_ref", status=cli.INVALID)
    if data["error_estimate_cm"] > DEFAULT_MAX_ERROR_CM:
        raise _refused(path, "This point is too uncertain to seat a model reliably.", code="pick_depth_precision",
                       status=cli.RESOURCE)
    observation = header["observation"]
    if ref["map"] != observation.get("captured_map"):
        raise _refused(path, "The point no longer names the recorded map.")
    binary = current_map or Path(ref["map"])
    if file_sha256(binary) != header["pugc_sha256"]:
        raise _refused(path, "The captured map does not match the supplied revision.")
    return data, observation, binary


def _contact(args, geometry, entries, point, observation, raw):
    import numpy as np

    from .placement_geometry import oriented_vertices, projected_heights, terrain_height, terrain_path, world_vertices

    if observation.get("mesh_sha256") != file_sha256(geometry.meshes):
        raise _refused(args.point_file, "The supplied meshes differ from the captured scene.",
                       code="point_geometry_mismatch", status=cli.RESOURCE)
    transform = transform_cm((0, 0, 0), args.yaw_deg, args.scale)
    entry = {"id": args.id, "objectId": args.objectId}
    vertices = oriented_vertices(geometry.mesh(entry), transform)
    low, high = vertices.min(0), vertices.max(0)
    anchor_xy = (low[:2] + high[:2]) / 2
    feet = vertices[vertices[:, 2] <= low[2] + .02, :2]
    low_contact, high_contact = feet.min(0), feet.max(0)
    # Check a 7×7 grid over the lowest-vertex footprint, centered on the
    # explicitly chosen anchor. This evidence is sampled, not game collision.
    axes = [np.linspace(a, b, 7) for a, b in zip(low_contact, high_contact, strict=True)]
    offsets = np.unique(np.column_stack([wall.ravel() for wall in np.meshgrid(*axes)]), axis=0)
    x, y, z = point["point_cm"]
    pivot = np.asarray([x, y]) - anchor_xy
    center = [x, y]
    target_id = None
    if point["kind"] == "terrain":
        island = terrain_path(geometry.base_level)
        if observation.get("island_sha256") != file_sha256(island):
            raise _refused(args.point_file, "The island differs from the captured frame.",
                           code="point_geometry_mismatch", status=cli.RESOURCE)

        def sample(xy):
            return terrain_height(island, *xy)
    else:
        index = point["source_ref"]["record_index"]
        target = entries[index]
        if raw["objects"][index].get("deviceIndex") != -1:
            raise _refused(args.point_file, "A gameplay device is not a supported surface.",
                           code="point_surface_unsupported", status=cli.INVALID)
        target_id = target["id"]
        mesh = geometry.mesh(target)
        triangles = world_vertices(mesh, target[TRANSFORM])[mesh.triangles]
        lo, hi = triangles[:, :, :2].min(1), triangles[:, :, :2].max(1)

        def sample(xy):
            candidates = triangles[np.all(lo <= xy, axis=1) & np.all(hi >= xy, axis=1)]
            heights = projected_heights(candidates, np.asarray(xy))
            heights = heights[np.isfinite(heights)]
            return float(min(heights, key=lambda height: abs(height - z))) if len(heights) else None

    observed = sample(center)
    heights = [sample(xy) for xy in offsets + pivot]
    if (observed is None or abs(observed - z) > SUPPORT_TOLERANCE_CM
            or any(level is None or not isfinite(level) or abs(level - observed) > SUPPORT_TOLERANCE_CM
                   for level in heights) or max(heights) - min(heights) > SUPPORT_TOLERANCE_CM):
        raise _refused(args.point_file, "The selected surface does not support this sampled footprint within 1 cm.",
                       code="point_support_failed", status=cli.FINDINGS)
    at = [*pivot.tolist(), max(heights) - float(low[2])]
    return at, {"method": "render_mesh_footprint_grid", "samples": len(heights),
                "height_range_cm": [min(heights), max(heights)], "anchor": args.point_anchor,
                "picked_cm": center + [z], "tolerance_cm": SUPPORT_TOLERANCE_CM,
                "support_instance_id": target_id, "client_collision": "unknown"}


def place_on_point(args, project, revision):
    from .batch_edit import edit_request

    point, observation, binary = resolve_point(args.point_file, current_map=args.point_map)
    output_paths((args.project,), inputs=(args.point_file, binary, _sidecar_path(binary), args.meshes, args.base_level))
    original, receipt = raw_with_receipt(binary, ignore_receipt=True)
    records = _game_records(project)
    if receipt["pugc_sha256"] != observation.get("pugc_sha256") or records != original:
        raise _refused(args.point_file, "The editable scene no longer matches the captured scene.")
    profile = load_json(PROFILE)
    if profile["objects"].get(str(args.objectId), {}).get("type") != "Prop":
        raise _refused(args.point_file, "This point placement supports static props only.",
                       code="point_surface_unsupported", status=cli.INVALID)
    geometry = load_placement_geometry(args.meshes or MESHES, args.base_level)
    entries = [{**item, TRANSFORM: raw[TRANSFORM]} for item, raw in zip(project["instances"], records["objects"], strict=True)]
    at, evidence = _contact(args, geometry, entries, point, observation, original)
    fields = {"objectId": args.objectId, "at_cm": at, "assembly": args.assembly, "zone": args.zone,
              "yaw_deg": args.yaw_deg, "scale": list(args.scale)}
    fields.update({key: value for key in ("source", "role") if (value := getattr(args, key)) is not None})
    request = {"schema": 1, "base_sha256": revision, "operations": [{"op": "add", "id": args.id, "fields": fields}]}
    result = edit_request(args.project, request, request_path=args.point_file, dry_run=args.dry_run,
                          meshes=geometry.meshes, base_level=geometry.base_level)
    if result["exit_code"] == 0:
        result["data"].update(instance_id=args.id, object_id=args.objectId, at_cm=at, support=evidence)
    return result
