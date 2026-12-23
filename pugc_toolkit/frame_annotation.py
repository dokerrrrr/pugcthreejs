"""Derived overlays and panel maps; only original PNG pixels are pickable."""
from io import BytesIO
from pathlib import Path

from .ugc_storage import atomic_write


VIEWS = ("iso", "top", "approach")


def contact_paths(destination):
    path = Path(destination)
    return {
        "panel_map": path.with_name(f"{path.stem}.panels.json"),
        **{f"panel_{view}": path.with_name(f"{path.stem}.{view}.png") for view in VIEWS},
        **{f"index_{view}": path.with_name(f"{path.stem}.{view}.pick") for view in VIEWS},
    }


def write_png(image, destination):
    payload = BytesIO()
    image.save(payload, format="PNG")
    atomic_write(destination, payload.getvalue())


def annotate(frame, index, destination):
    from PIL import Image, ImageDraw

    from .frame_observation import _row, _stats
    from .pick_index import SURFACES, read_pair

    header, pixels = read_pair(index, frame)
    with Image.open(frame) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    width, height = header["resolution"]
    if pixels is None:
        draw.rectangle([0, 0, width - 1, min(18, height - 1)], fill="#1c2631")
        draw.text((2, 2), "Unknown visibility: missing geometry", fill="white")
    else:
        counts = _stats(pixels, width, [0, 0, width, height])
        candidates = [_row(header, code, stat, width * height, None)
                      for code, stat in counts.items() if code >= len(SURFACES)]
        for row in sorted(candidates, key=lambda item: (-item["visible_px"], item["instance_id"]))[:6]:
            x0, y0, x1, y1 = row["bbox_px"]
            draw.rectangle([x0, y0, x1 - 1, y1 - 1], outline="#ffdf75", width=1)
            label = row["instance_id"][:35]
            l, t, r, b = draw.textbbox((0, 0), label)
            px, py = max(0, min(x0, width - (r - l) - 6)), max(0, y0 - (b - t) - 5)
            draw.rectangle((px, py, px + r - l + 4, py + b - t + 3), fill="#1c2631")
            draw.text((px + 2 - l, py + 1 - t), label, fill="#ffdf75")
    write_png(image, destination)


def crop(frame, dest, rect, scale):
    from PIL import Image

    with Image.open(frame) as image:
        rectangle = image.crop(rect)
        write_png(rectangle.resize((rectangle.width * scale, rectangle.height * scale), Image.Resampling.NEAREST), dest)


def _panel_marker(manifest):
    from hashlib import sha256
    import json

    data = json.dumps({key: value for key, value in manifest.items() if key != "sheet_sha256"},
                      ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    return sha256(data).hexdigest()


def write_sheet(image, destination, map_path, manifest):
    from hashlib import sha256

    from PIL.PngImagePlugin import PngInfo

    from .ugc_storage import json_bytes

    payload = BytesIO()
    marker = PngInfo()
    marker.add_text("pugc-panels", _panel_marker(manifest))
    image.save(payload, format="PNG", pnginfo=marker)
    png = payload.getvalue()
    atomic_write(destination, png)
    atomic_write(map_path, json_bytes({**manifest, "sheet_sha256": sha256(png).hexdigest()}))


def pick_panel(map_path, frame, x, y, expect):
    import json
    from struct import Struct, pack
    from zlib import crc32

    from . import cli_protocol as cli
    from .pick_index import PNG_SIGNATURE, _mismatch, pick
    from .resources import file_sha256
    from .source_ref import is_sha256

    manifest = json.loads(map_path.read_bytes())
    if (not isinstance(manifest, dict) or manifest.get("schema") != 1
            or not is_sha256(manifest.get("sheet_sha256")) or not is_sha256(manifest.get("pugc_sha256"))
            or not isinstance(manifest.get("panels"), list)):
        raise ValueError("Invalid contact-sheet panel map")
    actual = file_sha256(frame)
    if actual != manifest["sheet_sha256"]:
        _mismatch(frame, "sheet_sha256", manifest["sheet_sha256"], actual)
    with frame.open("rb") as stream:
        header = stream.read(33)
        tag = b"tEXtpugc-panels\0" + _panel_marker(manifest).encode()
        marker = pack(">I", len(tag) - 4) + tag + pack(">I", crc32(tag))
        if not header.startswith(PNG_SIGNATURE) or stream.read(len(marker)) != marker:
            raise cli.CliError(cli.FINDINGS, "pick_frame_mismatch",
                               "The panel map does not match the contact sheet's embedded record.",
                               "Use this contact sheet's original panel map.", path=frame)
    width, height = Struct(">II").unpack(header[16:24])
    if not 0 <= x < width or not 0 <= y < height:
        raise cli.CliError(cli.INVALID, "pick_pixel_out_of_bounds", "Pixel is outside the contact sheet.",
                           "Use zero-based pixel coordinates inside the sheet.", path=frame, field="--pixel")
    if expect.get("pugc_sha256") and expect["pugc_sha256"] != manifest["pugc_sha256"]:
        _mismatch(frame, "pugc_sha256", expect["pugc_sha256"], manifest["pugc_sha256"])
    candidates = []
    for row in manifest["panels"]:
        x0, y0, x1, y1 = row["rect_px"]
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError("Invalid panel rectangle")
        if x0 <= x < x1 and y0 <= y < y1:
            candidates.append((row, x0, y0))
    if len(candidates) > 1:
        raise ValueError("The sheet pixel maps to more than one panel")
    if not candidates:
        return cli.response({"kind": "background", "pixel": [x, y], "coverage": "complete", "panel": None,
                             "reason": "outside_image_panels"})
    row, x0, y0 = candidates[0]
    if row["scale"] != 1:
        raise ValueError("Unsupported panel scale")
    frame_name, index_name = row["frame"], row["index"]
    if any(not isinstance(name, str) or not name or Path(name).name != name or name in {".", ".."}
           or "\\" in name for name in (frame_name, index_name)):
        raise ValueError("Panel files must be siblings of their panel map")
    panel_frame, panel_index = map_path.with_name(frame_name), map_path.with_name(index_name)
    for key, path in (("frame_sha256", panel_frame), ("index_sha256", panel_index)):
        actual = file_sha256(path)
        if row[key] != actual:
            _mismatch(path, key, row[key], actual)
    panel_expect = {**expect, "pugc_sha256": manifest["pugc_sha256"]}
    if panel_expect.get("camera_sha256") and panel_expect["camera_sha256"] != row["camera_sha256"]:
        _mismatch(panel_frame, "camera_sha256", panel_expect["camera_sha256"], row["camera_sha256"])
    panel_expect["camera_sha256"] = row["camera_sha256"]
    result = pick(panel_index, panel_frame, x - x0, y - y0, expect=panel_expect)
    result["data"].update(sheet_px=[x, y], panel=row["view"], panel_frame_sha256=row["frame_sha256"])
    return result
