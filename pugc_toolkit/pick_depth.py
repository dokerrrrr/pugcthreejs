"""Reconstruct a rendered pixel center from its bound depth and exact camera."""
from math import ceil, dist, isfinite
from pathlib import Path
from struct import unpack_from

from . import cli_protocol as cli
from .game_space import view_to_game
from .resources import file_sha256
from .source_ref import is_sha256
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths

ENCODING = "window-depth-f32-le"
COORDINATE_SPACE = "game-xyz-cm"
DEFAULT_MAX_ERROR_CM = 1


def validate_camera(camera):
    if not isinstance(camera, dict) or camera.get("type") not in {"perspective", "orthographic"}:
        raise ValueError("Expected an actual WebGL camera record")
    clip = camera.get("clip_m")
    if not isinstance(clip, list) or len(clip) != 2 or not all(map(_numeric, clip)) or not 0 < clip[0] < clip[1]:
        raise ValueError("Invalid depth camera clipping planes")
    for name in ("inverse_projection", "projection", "camera_world"):
        matrix = camera.get(name)
        if not isinstance(matrix, list) or len(matrix) != 16 or not all(map(_numeric, matrix)):
            raise ValueError("Invalid depth camera matrix")


def _numeric(value):
    return type(value) in (int, float) and isfinite(value)


def _mul(matrix, vector):
    return [sum(matrix[4 * col + row] * vector[col] for col in range(4)) for row in range(4)]


def _divide(vector):
    if vector[3] == 0 or not all(map(isfinite, vector)):
        raise ValueError("Point cannot be reconstructed from this projection")
    return [value / vector[3] for value in vector[:3]]


def unproject(camera, resolution, pixel, depth):
    x = 2 * (pixel[0] + .5) / resolution[0] - 1
    y = 1 - 2 * (pixel[1] + .5) / resolution[1]
    camera_xyz = _divide(_mul(camera["inverse_projection"], [x, y, 2 * depth - 1, 1]))
    return _divide(_mul(camera["camera_world"], [*camera_xyz, 1]))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def local_point(matrix, point):
    # Scene transforms are row-major affine matrices acting on model-space vectors.
    if not isinstance(matrix, list) or len(matrix) != 4 or any(
            not isinstance(row, list) or len(row) != 4 or not all(map(_numeric, row)) for row in matrix):
        raise ValueError("The placement's local transform was not recorded")
    if matrix[3] != [0, 0, 0, 1]:
        raise ValueError("The placement transform is not affine")
    axes = list(zip(*[row[:3] for row in matrix[:3]], strict=True))
    crosses = [_cross(axes[(i + 1) % 3], axes[(i + 2) % 3]) for i in range(3)]
    determinant = _dot(axes[0], crosses[0])
    if not isfinite(determinant) or not determinant:
        raise ValueError("The placement's local transform cannot be inverted")
    delta = [value - row[3] for value, row in zip(point, matrix[:3], strict=True)]
    return [_dot(delta, cross) / determinant for cross in crosses]


def reconstruct(header, planes, pixel):
    from .pick_index import SURFACES, _placement

    picks, depth = planes
    width, _ = header["resolution"]
    slot = pixel[1] * width + pixel[0]
    identity = int.from_bytes(picks[3 * slot:3 * slot + 3], "little")
    if identity == 0:
        return {"kind": "background", "pixel": list(pixel), "point_status": "no_surface", "coverage": "complete"}
    window_depth, = unpack_from("<f", depth, 4 * slot)
    if not isfinite(window_depth) or not 0 <= window_depth <= 1:
        raise ValueError("The selected surface has an invalid recorded depth")
    camera = header["depth"]["camera"]
    resolution = header["resolution"]
    point = unproject(camera, resolution, pixel, window_depth)
    # Reserve sixteen normalized 24-bit steps for depth mapping/readback.
    # The additional 0.125 cm allowance covers the observed subpixel/raster
    # variation on the validation renderer; neither term is a mesh certificate.
    steps = 16 / ((1 << 24) - 1)
    endpoints = [unproject(camera, resolution, pixel, min(1., max(0., window_depth + delta)))
                 for delta in (-steps, steps)]
    error = max(dist(point, item) for item in endpoints) * 100 + .125 + 4 * 2**-23 * max(1., *map(abs, point)) * 100
    data = {"kind": SURFACES[identity] if identity < len(SURFACES) else "placement",
            "pixel": list(pixel), "point_cm": view_to_game(point), "error_estimate_cm": ceil(error * 10**6) / 10**6,
            "coordinate_space": COORDINATE_SPACE, "coverage": "complete",
            "normal_status": "not_measured", "projection": camera["type"],
            "support_candidate": identity != 2}
    if identity >= len(SURFACES):
        data.update(_placement(header, identity))
        matrix = header["depth"]["local_to_view"][identity - len(SURFACES)]
        data["local_point_cm"] = view_to_game(local_point(matrix, point))
    return data


def _point_missing(index, data, code, message, action):
    return cli.response({**data, "point_status": "unavailable"}, exit_code=cli.RESOURCE,
                        diagnostics=[cli.diagnostic(code, message, action, path=index)])


def observe(args, expect):
    from .pick_index import _arg_error, read_pair, unavailable

    threshold = args.max_error_cm if args.max_error_cm is not None else DEFAULT_MAX_ERROR_CM
    if not _numeric(threshold) or threshold <= 0:
        raise _arg_error("--max-error-cm must be positive and finite.")
    header, planes = read_pair(args.index, args.frame, expect=expect, want_depth=True)
    width, height = header["resolution"]
    x, y = args.pixel
    if not 0 <= x < width or not 0 <= y < height:
        raise cli.CliError(cli.INVALID, "pick_pixel_out_of_bounds", "Pixel is outside the original PNG.",
                           "Use a zero-based pixel inside this frame.", path=args.frame, field="--pixel")
    ids, depth = planes
    detail = {"kind": "unknown", "pixel": [x, y], "coverage": header["coverage"], "point_status": "unavailable"}
    if ids is None:
        return unavailable(args.index, detail, single=True)
    if depth is None:
        return _point_missing(args.index, detail, "pick_depth_missing", "This index has no registered depth.",
                              "Rerender with preview --pick-index FILE --pick-depth.")
    observation = header.get("observation", {})
    if args.require_alpha and observation.get("alpha_cutouts") != "verified":
        return _point_missing(args.index, detail, "pick_alpha_unavailable", "The frame does not verify alpha cutouts.",
                              "Rerender with confirmed complete cutout materials.")
    data = reconstruct(header, planes, args.pixel)
    if data["kind"] == "background":
        return cli.response(data)
    if data["error_estimate_cm"] > threshold:
        uncertain = {key: value for key, value in data.items() if key not in {"point_cm", "local_point_cm"}}
        return _point_missing(args.index, uncertain, "pick_depth_precision",
                              "Estimated depth sensitivity exceeds the requested precision.",
                              "Tighten the camera clip range, or explicitly choose an acceptable error.")
    artifacts = {}
    if args.out:
        captured_map = observation.get("captured_map")
        if args.out.suffix.lower() != ".json":
            raise _arg_error("Choose a .json point reference filename.")
        maps = [Path(path) for path in (args.map, captured_map) if path]
        target, = output_paths((args.out,), inputs=(args.frame, args.index, *maps,
                      *(path.with_suffix(path.suffix + ".json") for path in maps)))
        with lock_outputs((target,)):
            if target.exists():
                raise _arg_error("Choose a new point reference filename.")
            record = {"schema": 1, "frame": str(args.frame.absolute()), "index": str(args.index.absolute()),
                      "frame_sha256": header["frame_sha256"], "index_sha256": file_sha256(args.index),
                      "pugc_sha256": header["pugc_sha256"], "project_sha256": header["project_sha256"],
                      "camera_sha256": observation.get("camera_sha256"), "resolution": header["resolution"],
                      "map": captured_map, "max_error_cm": threshold, **data}
            atomic_write(target, json_bytes(record))
        artifacts["point"] = target
    return cli.response(data, artifacts=artifacts)
