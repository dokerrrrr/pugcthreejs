"""Write and query a frame-bound, compressed map of visible surface IDs."""
from hashlib import file_digest, sha256
import json
from io import BytesIO
from pathlib import Path
from struct import Struct, error as StructError, iter_unpack, pack
from zlib import crc32, decompressobj, error as ZlibError

from . import cli_protocol as cli
from .source_ref import is_sha256, source_ref
from .ugc_storage import PublicationError, atomic_write, json_bytes, lock_outputs, output_paths

INDEX_SCHEMA = 1
DEPTH_INDEX_SCHEMA = 2
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SURFACES = ("background", "terrain", "water")
PREFIX = Struct("<8sI")
MAGIC = b"PUGCPICK"
MAX_HEADER_SIZE = 16 * 1024 * 1024
PICK_TAG = b"tEXtpugc-pick\0"


def _json(data):
    return json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode()


def _pair_digest(header, pixels):
    fingerprint = sha256(_json(header))
    fingerprint.update(pixels)
    return fingerprint.hexdigest().encode("ascii")


def _identify_png(png, header, pixels):
    # Two renders can have identical colors and different visible placements.
    # Include the index's identity in the PNG so even those pairs are distinct.
    chunk = PICK_TAG + _pair_digest(header, pixels)
    return png[:33] + pack(">I", len(chunk) - 4) + chunk + pack(">I", crc32(chunk)) + png[33:]


def publish_frame(frame, index, *, png, pixels, resolution, manifest, observation=None, depth=None):
    # Map manifests retain the order of the binary's objects, including missing meshes.
    instances = [[item["id"], item["objectId"]] for item in manifest["instances"]]
    if len(instances) + len(SURFACES) > 1 << 24:
        raise ValueError("The scene exceeds the pixel index's 24-bit surface capacity")
    metadata = {
        "schema": INDEX_SCHEMA, "resolution": resolution,
        "pugc_sha256": manifest["pugc_sha256"], "project_sha256": manifest["project_sha256"],
        "coverage": "partial" if pixels is None else "complete", "instances": instances,
    }
    if observation is not None:
        metadata["observation"] = observation
    pixels = pixels or b""
    if depth is not None:
        from .pick_depth import ENCODING, validate_camera

        width, height = resolution
        validate_camera(depth["camera"])
        plane = depth["plane"]
        if not (0 < len(pixels) <= _plane_limit(width * height * 3)
                and 0 < len(plane) <= _plane_limit(width * height * 4)):
            raise ValueError("Registered ID/depth sizes exceed frame bounds")
        metadata["schema"] = DEPTH_INDEX_SCHEMA
        metadata["depth"] = {"encoding": ENCODING, "id_bytes": len(pixels), "depth_bytes": len(plane),
                             "sampling": "top-left-pixel-center", "world_basis": "three-y-up-metres",
                             "camera": depth["camera"],
                             "local_to_view": [row.get("matrix") for row in manifest["instances"]]}
        pixels += plane
    png = _identify_png(png, metadata, pixels)
    header = _json({**metadata, "frame_sha256": sha256(png).hexdigest()})
    if len(header) > MAX_HEADER_SIZE:
        raise ValueError("The instance table exceeds the pixel index's header size limit")
    content = PREFIX.pack(MAGIC, len(header)) + header + pixels
    with lock_outputs((frame, index)):
        atomic_write(frame, png)
        atomic_write(index, content)
    return {"frame_sha256": sha256(png).hexdigest(), "index_sha256": sha256(content).hexdigest()}


def _read_header(stream):
    magic, size = PREFIX.unpack(stream.read(PREFIX.size))
    if magic != MAGIC or not 0 < size <= MAX_HEADER_SIZE:
        raise ValueError("Invalid pixel index header")
    payload = stream.read(size)
    if len(payload) != size:
        raise ValueError("Truncated pixel index header")
    header = json.loads(payload)
    if type(header["schema"]) is not int or header["schema"] not in (INDEX_SCHEMA, DEPTH_INDEX_SCHEMA):
        raise ValueError("Unsupported pixel index schema")
    width, height = header["resolution"]
    if any(type(n) is not int or not 1 <= n <= 4096 for n in (width, height)):
        raise ValueError("Invalid pixel index dimensions")
    digests = [header[key] for key in ("pugc_sha256", "project_sha256") if header[key] is not None]
    if len(digests) != 1 or not is_sha256(digests[0]) or not is_sha256(header["frame_sha256"]):
        raise ValueError("Invalid pixel index hashes")
    if header["coverage"] not in ("complete", "partial"):
        raise ValueError("Invalid pixel index coverage")
    instances = header["instances"]
    if (not isinstance(instances, list) or len(instances) + len(SURFACES) > 1 << 24
            or any(not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str)
                   or not row[0] or type(row[1]) is not int for row in instances)):
        raise ValueError("Invalid pixel index instance table")
    if len({row[0] for row in instances}) != len(instances):
        raise ValueError("Pixel index has duplicate placement IDs")
    observation = header.get("observation", {})
    if not isinstance(observation, dict):
        raise ValueError("Invalid observation metadata")
    if header["schema"] == DEPTH_INDEX_SCHEMA:
        from .pick_depth import ENCODING, validate_camera

        depth = header["depth"]
        if (header["coverage"] != "complete" or depth["encoding"] != ENCODING
                or not isinstance(depth["local_to_view"], list) or len(depth["local_to_view"]) != len(instances)
                or any(type(depth[name]) is not int or not 0 < depth[name] <= _plane_limit(width * height * stride)
                       for name, stride in (("id_bytes", 3), ("depth_bytes", 4)))):
            raise ValueError("Invalid registered depth metadata")
        validate_camera(depth["camera"])
    if "target_only" in observation and (len(instances) != 1 or instances[0][0] != observation["target_only"]
            or type(observation.get("target_record_index")) is not int or observation["target_record_index"] < 0):
        raise ValueError("Target-only mask does not identify its original record")
    return header


def _check_frame(frame, expected, resolution):
    with frame.open("rb") as stream:
        png_header = stream.read(24)
        stream.seek(33)
        marker = stream.read(4 + len(PICK_TAG) + 64 + 4)
        stream.seek(0)
        digest = file_digest(stream, "sha256").hexdigest()
    if digest != expected:
        raise cli.CliError(cli.FINDINGS, "pick_frame_mismatch", "The PNG SHA-256 differs from the indexed frame.",
                           "Supply the original PNG or run preview with --pick-index again.",
                           path=frame, expected_sha256=expected, current_sha256=digest)
    if (not png_header.startswith(PNG_SIGNATURE)
            or Struct(">II").unpack(png_header[16:24]) != tuple(resolution)):
        raise ValueError("The indexed PNG has unexpected dimensions")
    expected_length = len(PICK_TAG) + 64 - 4
    if (len(marker) != expected_length + 12 or marker[:4] != pack(">I", expected_length)
            or not marker[4:].startswith(PICK_TAG) or marker[-4:] != pack(">I", crc32(marker[4:-4]))):
        raise ValueError("The indexed PNG does not contain its pick record")
    return marker[4 + len(PICK_TAG):-4]


def _plane_limit(size):
    return size + size // 100 + 1024


def _inflate(compressed, size):
    decoder = decompressobj()
    pixels = decoder.decompress(compressed, size + 1)
    if len(pixels) != size or not decoder.eof or decoder.unused_data:
        raise ValueError("Pixel plane data does not match its dimensions")
    return pixels


def _decode_plane(stream, width, height, surface_count):
    size = width * height * 3
    limit = _plane_limit(size)
    compressed = stream.read(limit + 1)
    if len(compressed) > limit:
        raise ValueError("Pixel index data exceeds its dimensions")
    pixels = _inflate(compressed, size)
    if surface_count <= 256:
        valid = not any(pixels[1::3]) and not any(pixels[2::3]) and max(pixels[::3]) < surface_count
    else:
        valid = all((r | g << 8 | b << 16) < surface_count for r, g, b in iter_unpack("<BBB", pixels))
    if not valid:
        raise ValueError("Pixel plane contains an unknown surface code")
    return compressed, pixels


def _mismatch(path, field, expected, actual):
    raise cli.CliError(cli.FINDINGS, "pick_observation_mismatch", "The frame was captured for different inputs.",
                       "Select the matching frame or rerender the current map and camera.", path=path, field=field,
                       expected_sha256=expected, current_sha256=actual)


def _read_pair(stream, index, frame, header, expect, *, want_depth=False):
    marker = _check_frame(frame, header["frame_sha256"], header["resolution"])
    for field, expected in expect.items():
        if expected is None:
            continue
        actual = header.get(field, header.get("observation", {}).get(field))
        if actual != expected:
            _mismatch(index, field, expected, actual)
    depth_plane = None
    if header["coverage"] == "partial":
        if stream.read(1):
            raise ValueError("A partial pixel index must end after the header")
        compressed, pixels = b"", None
    else:
        source = stream
        if header["schema"] == DEPTH_INDEX_SCHEMA:
            depth = header["depth"]
            ids = stream.read(depth["id_bytes"])
            depth_plane = stream.read(depth["depth_bytes"])
            if len(ids) != depth["id_bytes"] or len(depth_plane) != depth["depth_bytes"] or stream.read(1):
                raise ValueError("Registered ID or depth plane length does not match its header")
            source = BytesIO(ids)
        compressed, pixels = _decode_plane(source, *header["resolution"], len(SURFACES) + len(header["instances"]))
    bound = sha256(_json({key: value for key, value in header.items() if key != "frame_sha256"}))
    bound.update(compressed)
    if depth_plane is not None:
        bound.update(depth_plane)
    if bound.hexdigest().encode("ascii") != marker:
        raise cli.CliError(cli.FINDINGS, "pick_frame_mismatch",
                           "The pixel plane does not match the pick record in the PNG.",
                           "Use the original paired PNG and index.", path=frame)
    if want_depth:
        width, height = header["resolution"]
        return pixels, _inflate(depth_plane, width * height * 4) if depth_plane is not None else None
    return pixels


def read_pair(index, frame, *, expect=None, want_depth=False):
    with index.open("rb") as stream:
        header = _read_header(stream)
        return header, _read_pair(stream, index, frame, header, expect or {}, want_depth=want_depth)


def _placement(header, code):
    record_index = code - len(SURFACES)
    instance_id, object_id = header["instances"][record_index]
    record_index = header.get("observation", {}).get("target_record_index", record_index)
    return {"instance_id": instance_id, "object_id": object_id,
            **({"source_ref": source_ref(header["pugc_sha256"], record_index)} if header["pugc_sha256"] is not None else {})}


def unavailable(index, data, *, single=False):
    detail = "Missing meshes could obscure this pixel." if single else "Missing meshes could obscure the view."
    return cli.response(data, exit_code=cli.RESOURCE, diagnostics=[cli.diagnostic(
        "pick_coverage_partial", detail,
        "Supply a complete mesh archive and render the frame and index again.", path=index)])


def pick(index, frame, x, y, *, expect=None):
    with index.open("rb") as stream:
        header = _read_header(stream)
        width, height = header["resolution"]
        if not 0 <= x < width or not 0 <= y < height:
            raise cli.CliError(cli.INVALID, "pick_pixel_out_of_bounds",
                               f"Pixel ({x}, {y}) is outside the {width} × {height} frame.",
                               "Choose a zero-based pixel within the supplied PNG.", path=frame, field="--pixel")
        pixels = _read_pair(stream, index, frame, header, expect or {})
    data = {"kind": "unknown", "pixel": [x, y], "coverage": header["coverage"]}
    if pixels is None:
        return unavailable(index, data, single=True)
    offset = (y * width + x) * 3
    code = int.from_bytes(pixels[offset:offset + 3], "little")
    if code < len(SURFACES):
        data["kind"] = SURFACES[code]
    else:
        data.update(kind="placement", **_placement(header, code))
    return cli.response(data)


def add_arguments(parser):
    parser.add_argument("index", type=Path)
    parser.add_argument("--frame", type=Path, required=True, help="Original PNG written with this index")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pixel", type=int, nargs=2, metavar=("X", "Y"),
                      help="Zero-based integer pixel coordinates from the upper left")
    mode.add_argument("--rect", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"),
                      help="Pixel rectangle; right and bottom are exclusive")
    mode.add_argument("--visible", nargs="+", metavar="ID", help="Measure visible pixels for exact placement IDs")
    parser.add_argument("--within", type=float, nargs=4, metavar=("X0", "Y0", "X1", "Y1"),
                        help="With --visible, fraction of visible pixels within a normalized frame rectangle")
    parser.add_argument("--min-visible-px", type=int, help="Require every requested ID to meet this integer pixel count")
    parser.add_argument("--require-alpha", action="store_true", help="Require verified cutout material coverage")
    parser.add_argument("--limit", type=int, default=3, help="Number of ranked rows per page")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--map", type=Path, help="Reject a frame for a different revision of this PUGC")
    parser.add_argument("--expect-pugc-sha256")
    parser.add_argument("--expect-camera-sha256")
    parser.add_argument("--expect-render-profile-sha256")
    parser.add_argument("--source-ref-out", type=Path,
                        help="Write a new source_ref JSON for one pixel placement hit or a one-row visible page")
    parser.add_argument("--contact-sheet", action="store_true", help="Map --pixel through a preview panel map instead of a pick index")
    parser.add_argument("--mask-index", type=Path, help="Target-only observation index for a silhouette comparison")
    parser.add_argument("--mask-frame", type=Path, help="Paired PNG for --mask-index")
    parser.add_argument("--point", action="store_true", help="Return the registered XYZ at one original pixel")
    parser.add_argument("--out", type=Path, help="Write a replayable point reference with --point")
    parser.add_argument("--max-error-cm", type=float, help="Reject a reconstructed point above this estimate (default 1 cm)")


def _arg_error(message):
    return cli.CliError(cli.USAGE, "invalid_arguments", message, "Run pugc pick --help.")


def _export_pixel_ref(args, result):
    if result["exit_code"]:
        return result
    data = result["data"]
    if data.get("kind") != "placement" or data.get("coverage") != "complete" or "source_ref" not in data:
        raise _arg_error("Export requires a pixel hitting a placement in a completely indexed saved PUGC frame.")
    sidecar = args.map.with_suffix(args.map.suffix + ".json") if args.map else None
    destination, = output_paths((args.source_ref_out,), inputs=(args.index, args.frame, args.map, sidecar))
    with lock_outputs((destination,)):
        if destination.exists() or args.source_ref_out.is_symlink():
            raise _arg_error("Choose a new source-ref filename.")
        atomic_write(destination, json_bytes(data["source_ref"]))
    return cli.response(data, diagnostics=result["diagnostics"],
                        artifacts={**result["artifacts"], "source_ref": destination})


def run(args):
    from . import frame_observation
    from .resources import file_sha256

    try:
        expect = {key: getattr(args, f"expect_{key}") for key in ("pugc_sha256", "camera_sha256", "render_profile_sha256")}
        if any(value is not None and not is_sha256(value) for value in expect.values()):
            raise _arg_error("Expected 64 hexadecimal digits for each revision constraint.")
        expect = {key: value.lower() if value else value for key, value in expect.items()}
        if args.map is not None:
            digest = file_sha256(args.map)
            if expect["pugc_sha256"] and expect["pugc_sha256"] != digest:
                raise _arg_error("--map and --expect-pugc-sha256 must name the same revision.")
            expect["pugc_sha256"] = digest
        if (args.out or args.max_error_cm is not None) and not args.point:
            raise _arg_error("--out and --max-error-cm require --point.")
        if args.point and (args.pixel is None or args.contact_sheet):
            raise _arg_error("--point requires an original indexed PNG and --pixel.")
        if args.contact_sheet and args.pixel is None:
            raise _arg_error("Contact sheets support --pixel only. Use individual panel frames for area queries.")
        if args.pixel is not None:
            if (args.min_visible_px is not None or args.within or (args.require_alpha and not args.point)
                    or args.mask_frame or args.mask_index):
                raise _arg_error("Use visibility conditions with --visible or --rect.")
            if args.point:
                if args.source_ref_out:
                    raise _arg_error("Use --source-ref-out with a placement pick without --point.")

                from .pick_depth import observe

                result = observe(args, expect)
            elif args.contact_sheet:
                from .frame_annotation import pick_panel

                result = pick_panel(args.index, args.frame, *args.pixel, expect)
            else:
                result = pick(args.index, args.frame, *args.pixel, expect=expect)
            if args.source_ref_out:
                result = _export_pixel_ref(args, result)
        else:
            result = frame_observation.run(args, expect)
    except (cli.CliError, OSError, PublicationError) as exc:
        result = cli.from_error(exc, path=args.index)
    except (LookupError, TypeError, ValueError, ZlibError, StructError) as exc:
        result = cli.response(exit_code=cli.INVALID, diagnostics=[cli.diagnostic(
            "invalid_pick_index", str(exc), "Render the PNG and index again with preview --pick-index.", path=args.index)])
    if args.json:
        return result
    print(json.dumps(result["diagnostics"] or result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
