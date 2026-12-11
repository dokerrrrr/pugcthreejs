"""Write and query a frame-bound, compressed map of visible surface IDs."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
from struct import Struct, error as StructError, pack
from zlib import crc32, decompressobj, error as ZlibError

from . import cli_protocol as cli
from .source_ref import is_sha256, source_ref
from .ugc_storage import atomic_write, lock_outputs

INDEX_SCHEMA = 1
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SURFACES = ("background", "terrain", "water")
PREFIX = Struct("<8sI")
MAGIC = b"PUGCPICK"
MAX_HEADER_SIZE = 16 * 1024 * 1024


def _json(data):
    return json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode()


def _identify_png(png, header, pixels):
    # Two renders can have identical colors and different visible placements.
    # Include the index's identity in the PNG so even those pairs are distinct.
    fingerprint = sha256(_json(header))
    fingerprint.update(pixels)
    chunk = b"tEXtpugc-pick\0" + fingerprint.hexdigest().encode("ascii")
    return png[:33] + pack(">I", len(chunk) - 4) + chunk + pack(">I", crc32(chunk)) + png[33:]


def publish_frame(frame, index, *, png, pixels, resolution, manifest):
    # Map manifests retain the order of the binary's objects, including missing meshes.
    instances = [[item["id"], item["objectId"]] for item in manifest["instances"]]
    if len(instances) + len(SURFACES) > 1 << 24:
        raise ValueError("The scene exceeds the pixel index's 24-bit surface capacity")
    metadata = {
        "schema": INDEX_SCHEMA, "resolution": resolution,
        "pugc_sha256": manifest["pugc_sha256"], "project_sha256": manifest["project_sha256"],
        "coverage": "partial" if pixels is None else "complete", "instances": instances,
    }
    pixels = pixels or b""
    png = _identify_png(png, metadata, pixels)
    header = _json({**metadata, "frame_sha256": sha256(png).hexdigest()})
    if len(header) > MAX_HEADER_SIZE:
        raise ValueError("The instance table exceeds the pixel index's header size limit")
    with lock_outputs((frame, index)):
        atomic_write(frame, png)
        atomic_write(index, PREFIX.pack(MAGIC, len(header)) + header + pixels)


def _read_header(stream):
    magic, size = PREFIX.unpack(stream.read(PREFIX.size))
    if magic != MAGIC or not 0 < size <= MAX_HEADER_SIZE:
        raise ValueError("Invalid pixel index header")
    payload = stream.read(size)
    if len(payload) != size:
        raise ValueError("Truncated pixel index header")
    header = json.loads(payload)
    if type(header["schema"]) is not int or header["schema"] != INDEX_SCHEMA:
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
    return header


def _check_frame(frame, expected, resolution):
    with frame.open("rb") as stream:
        png_header = stream.read(24)
        stream.seek(0)
        digest = file_digest(stream, "sha256").hexdigest()
    if digest != expected:
        raise cli.CliError(cli.FINDINGS, "pick_frame_mismatch", "The PNG SHA-256 differs from the indexed frame.",
                           "Supply the original PNG or run preview with --pick-index again.",
                           path=frame, expected_sha256=expected, current_sha256=digest)
    if (not png_header.startswith(PNG_SIGNATURE)
            or Struct(">II").unpack(png_header[16:24]) != tuple(resolution)):
        raise ValueError("The indexed PNG has unexpected dimensions")


def _surface_at(stream, width, height, x, y):
    size = width * height * 3
    limit = size + size // 100 + 1024
    compressed = stream.read(limit + 1)
    if len(compressed) > limit:
        raise ValueError("Pixel index data exceeds its dimensions")
    decoder = decompressobj()
    pixels = decoder.decompress(compressed, size + 1)
    if len(pixels) != size or not decoder.eof or decoder.unused_data:
        raise ValueError("Pixel index data does not match its dimensions")
    offset = (y * width + x) * 3
    return int.from_bytes(pixels[offset:offset + 3], "little")


def pick(index, frame, x, y):
    with index.open("rb") as stream:
        header = _read_header(stream)
        width, height = header["resolution"]
        if not 0 <= x < width or not 0 <= y < height:
            raise cli.CliError(cli.INVALID, "pick_pixel_out_of_bounds",
                               f"Pixel ({x}, {y}) is outside the {width} × {height} frame.",
                               "Choose a zero-based pixel within the supplied PNG.", path=frame, field="--pixel")
        _check_frame(frame, header["frame_sha256"], header["resolution"])
        data = {"kind": "unknown", "pixel": [x, y], "coverage": header["coverage"]}
        if header["coverage"] == "partial":
            if stream.read(1):
                raise ValueError("A partial pixel index must end after the header")
            return cli.response(data, exit_code=cli.RESOURCE, diagnostics=[cli.diagnostic(
                "pick_coverage_partial", "Missing meshes could obscure this pixel.",
                "Supply a complete mesh archive and render the frame and index again.", path=index)])
        code = _surface_at(stream, width, height, x, y)
        if code < len(SURFACES):
            data["kind"] = SURFACES[code]
        else:
            record_index = code - len(SURFACES)
            instance_id, object_id = header["instances"][record_index]
            data.update(kind="placement", instance_id=instance_id, object_id=object_id)
            if header["pugc_sha256"] is not None:
                data["source_ref"] = source_ref(header["pugc_sha256"], record_index)
        return cli.response(data)


def add_arguments(parser):
    parser.add_argument("index", type=Path)
    parser.add_argument("--frame", type=Path, required=True, help="The PNG written with this index")
    parser.add_argument("--pixel", type=int, nargs=2, metavar=("X", "Y"), required=True,
                        help="Zero-based integer pixel coordinates from the upper left")


def run(args):
    try:
        result = pick(args.index, args.frame, *args.pixel)
    except (cli.CliError, OSError) as exc:
        result = cli.from_error(exc, path=args.index)
    except (LookupError, TypeError, ValueError, ZlibError, StructError) as exc:
        result = cli.response(exit_code=cli.INVALID, diagnostics=[cli.diagnostic(
            "invalid_pick_index", str(exc), "Render the PNG and index again with preview --pick-index.", path=args.index)])
    if args.json:
        return result
    print(json.dumps(result["diagnostics"] or result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
