"""Compare before/after classifications in identical baked atlas cameras and the stock thumbnail."""

import argparse
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pugc_toolkit.resources import PROFILE, TEXTURES, file_sha256


def index(folder):
    return json.loads(gzip.decompress((folder / "measurements.json.gz").read_bytes()))


def view(folder, body, oid, camera):
    pg, row = body["rows"][str(oid)]["tile"]
    tile_px = body["tile_px"]
    image = (folder / f"page-{pg:02d}.webp").read_bytes()
    if sha256(image).hexdigest() != body["page_sha256"][pg]:
        raise ValueError(f"Atlas image digest mismatch: page {pg}")
    with Image.open(BytesIO(image)) as page:
        if page.width != tile_px * 10 or page.height < (row + 1) * tile_px:
            raise ValueError(f"Unexpected atlas tile layout: page {pg}")
        return page.crop((camera * tile_px, row * tile_px, (camera + 1) * tile_px, (row + 1) * tile_px)).convert(
            "RGBA"
        )


def parse_model(value):
    # Cameras are zero-based packed tile columns (six axes, then four perspectives).
    fields = value.split(":")
    try:
        oid = int(fields[0])
        cameras = [int(v) for v in fields[1:]]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use ID or ID:camera1:camera2.") from exc
    if cameras and (len(cameras) != 2 or len(set(cameras)) != 2 or any(not 0 <= c < 10 for c in cameras)):
        raise argparse.ArgumentTypeError("Choose two distinct cameras 0–9.")
    return oid, tuple(cameras or (6, 8))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True, help="Directory holding an old catalog/atlas")
    parser.add_argument("--after", type=Path, required=True, help="Directory holding the rebuilt catalog/atlas")
    parser.add_argument("--textures", type=Path, default=TEXTURES, help="Canonical ZIP with editor thumbnails")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("models", type=parse_model, nargs="+", metavar="ID[:CAMERA:CAMERA]")
    args = parser.parse_args()

    before, after = index(args.before), index(args.after)
    profile_raw = PROFILE.read_bytes()
    for key in ("profile_sha256", "mesh_sha256", "texture_sha256", "tile_px", "axes"):
        if before[key] != after[key]:
            raise ValueError(f"Before/after must use the same source and camera grid: {key} differs.")
    if before["profile_sha256"] != sha256(profile_raw).hexdigest():
        raise ValueError("Stock thumbnails must use the exact atlas placement profile.")
    if before["texture_sha256"] != file_sha256(args.textures):
        raise ValueError("Supply the same canonical texture archive named in the atlas.")
    profile = json.loads(profile_raw)["objects"]

    cols, pitch, first_y = 5, 220, 47
    sheet = Image.new("RGB", (1100, first_y + pitch * len(args.models) + 32), (35, 38, 49))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.load_default(size=18)
    except TypeError:  # Pillow 10.0
        font = ImageFont.load_default()
    headings = ("Stock thumbnail", "Before / A", "After / A", "Before / B", "After / B")
    for i in range(cols):
        draw.text((20 + i * 220, 17), headings[i], fill=(245, 245, 245), font=font)

    def paste(image, j, center_y):
        image.thumbnail((188, 184), Image.Resampling.LANCZOS)
        # Make the small 112 px atlas tiles legible without suggesting extra detail.
        if max(image.size) < 145:
            scale = 176 / max(image.size)
            image = image.resize(tuple(round(scale * d) for d in image.size), Image.Resampling.LANCZOS)
        sheet.paste(image, (j * 220 + (220 - image.width) // 2, center_y - image.height // 2), image)

    with ZipFile(args.textures) as stock:
        for n, (oid, (a, b)) in enumerate(args.models):
            y = first_y + n * pitch
            thumb = profile[str(oid)].get("thumbnail")
            if thumb and thumb in stock.NameToInfo:
                with Image.open(BytesIO(stock.read(thumb))) as image:
                    paste(image.convert("RGBA"), 0, y + 92)
            else:
                draw.text((20, y + 82), "Thumbnail unavailable", fill=(240, 207, 179), font=font)
            draw.text((20, y + 188), f"{oid} | views {a} / {b}", fill="white", font=font)
            for i, (folder, body, camera) in enumerate(
                ((args.before, before, a), (args.after, after, a), (args.before, before, b), (args.after, after, b)), 1
            ):
                paste(view(folder, body, oid, camera), i, y + 92)
    draw.text((20, sheet.height - 29), "Pink hatch: no confirmed base-colour sample at those pixels.",
              fill=(250, 207, 237), font=font)
    with args.out.open("xb") as output:
        sheet.save(output, format="PNG")


if __name__ == "__main__":
    main()
