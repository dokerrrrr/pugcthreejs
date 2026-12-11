"""Exercise indexed pixel classification against real Chromium frames."""
import argparse
import gzip
import io
import json
from pathlib import Path
import shutil
import struct
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image
import trimesh

from pugc_toolkit.asset_bundle import MANIFEST_ENTRY
from pugc_toolkit.camera_motion import camera_record
from pugc_toolkit.pick_index import publish_frame
from pugc_toolkit.pugc_codec import encode_raw, read_game
from pugc_toolkit.rendering import renderer
from pugc_toolkit.scene import map_scene

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from pixel_pick.demo import CENTER, POSE, POST, SIZE, call, fixture, ray_hit, write_meshes, write_request


def write_mask_fixture(work):
    raw = read_game(work / "bare.pugc")
    raw["objects"][1]["objectId"] = 13003
    (work / "masked.pugc").write_bytes(encode_raw(raw))
    write_meshes(work / "missing.zip", {12005: POST, 2: POST}, flat_normals=True)
    shutil.copyfile(work / "missing.zip", work / "masked.zip")
    # The viewer uses XYZ with height in Y. Each triangle has independent UVs.
    corners = [(-1, 0, 0), (1, 0, 0), (1, 2, 0), (-1, 2, 0)]
    uv = [(0, 0), (1, 0), (1, 1), (0, 1)]
    order = [0, 1, 2, 0, 2, 3]
    panel = (struct.pack("<III", 0xFFFFFFFE, 1, 6)
             + struct.pack("<48f", *(axis for index in order for axis in corners[index]),
                           *((0, 0, 1) * 6), *(axis for index in order for axis in uv[index]))
             + struct.pack("<IIII", 1, 0, 2, 4) + b"mask"
             + struct.pack("<II", 1, 0)
             + struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1))
    texture = Image.new("RGBA", (16, 16), (185, 82, 52, 255))
    texture.paste((185, 82, 52, 80), (4, 4, 12, 12))
    image = io.BytesIO()
    texture.save(image, format="PNG")
    with ZipFile(work / "masked.zip", "a") as archive:
        archive.writestr("bp-mesh/13003.bin.gz", gzip.compress(panel, mtime=0))
        archive.writestr("mask.png", image.getvalue())
        archive.writestr(MANIFEST_ENTRY, json.dumps({"schema": 1, "models": [
            {"objectId": 13003, "materials": [{"material": "mask", "texture": "mask.png",
                                               "binding": "confirmed", "alpha_test": .5}]}]}))
    with ZipFile(work / "masked.zip") as source, ZipFile(work / "missing-texture.zip", "w") as archive:
        for name in source.namelist():
            if name != "mask.png":
                archive.writestr(name, source.read(name))
    with ZipFile(work / "textures.zip", "w") as archive:
        archive.writestr("mask.png", image.getvalue())
    rgb, mask = io.BytesIO(), io.BytesIO()
    texture.convert("RGB").save(rgb, format="PNG")
    texture.getchannel("A").save(mask, format="PNG")
    with ZipFile(work / "masked.zip") as source, ZipFile(work / "separate-mask.zip", "w") as archive:
        for name in source.namelist():
            if name not in {"mask.png", MANIFEST_ENTRY}:
                archive.writestr(name, source.read(name))
        manifest = json.loads(source.read(MANIFEST_ENTRY))
        manifest["models"][0]["materials"][0]["alpha_mask"] = "alpha-masks/explicit.png"
        archive.writestr(MANIFEST_ENTRY, json.dumps(manifest))
        archive.writestr("mask.png", rgb.getvalue())
        archive.writestr("alpha-masks/explicit.png", mask.getvalue())


def run(work, command, picker, chromium):
    fixture(work)

    def capture(stamp, pose, map_name="bare.pugc", mesh="parts.zip", *, mode="geometry", textures=None, code=0):
        write_request(work / "pose.json", pose)
        return call(command, work, "preview", map_name, "--meshes", mesh, "--no-island",
                    "--camera-file", "pose.json", "--size", *SIZE,
                    *(("--mode", mode) if mode else ()), *(("--textures", textures) if textures else ()),
                    "--out", f"{stamp}.png", "--pick-index", f"{stamp}.pick",
                    *(("--chromium", chromium) if chromium else ()), code=code)

    def query(stamp, pixel=CENTER, *, frame=None, code=0):
        return call(picker, work, "pick", f"{stamp}.pick", "--frame", f"{frame or stamp}.png",
                    "--pixel", *pixel, code=code)

    rotated = {**POSE, "eye_cm": [49800, 50200, 1300], "target_cm": [50000, 50900, 1300], "roll_deg": 32}
    capture("rotated", rotated)
    assert ray_hit(work / "bare.pugc", work / "parts.zip", rotated, CENTER).index == 0
    assert query("rotated")["data"]["source_ref"]["record_index"] == 0
    ortho = {"eye_cm": POSE["eye_cm"], "target_cm": POSE["target_cm"], "ortho_height_cm": 400,
             "clip_cm": [760, 1000]}
    capture("ortho", ortho)
    assert ray_hit(work / "bare.pugc", work / "parts.zip", ortho, CENTER).index == 0
    assert query("ortho")["data"]["source_ref"]["record_index"] == 0
    assert query("rotated", frame="ortho", code=2)["diagnostics"][0]["code"] == "pick_frame_mismatch"
    for pixel in ((-1, 54), (192, 54), (96, 108)):
        assert query("rotated", pixel, code=1)["diagnostics"][0]["code"] == "pick_pixel_out_of_bounds"

    write_mask_fixture(work)
    opaque = capture("opaque", POSE, "masked.pugc", "missing-texture.zip", textures="textures.zip")
    assert opaque["data"]["material_coverage"] == "not_requested"
    alpha = capture("alpha", POSE, "masked.pugc", "masked.zip", mode="textured")
    assert alpha["data"]["material_coverage"] == "complete"
    assert query("opaque")["data"]["source_ref"]["record_index"] == 1
    assert query("alpha")["data"]["source_ref"]["record_index"] == 0
    assert query("alpha", (108, 54))["data"]["source_ref"]["record_index"] == 1
    imported = capture("imported", POSE, "masked.pugc", "missing-texture.zip", mode=None, textures="textures.zip")
    assert imported["data"]["material_coverage"] == "complete"
    assert query("imported")["data"] == query("alpha")["data"]
    assert query("imported", (108, 54))["data"] == query("alpha", (108, 54))["data"]
    separate = capture("separate-mask", POSE, "masked.pugc", "separate-mask.zip", mode="textured")
    assert separate["data"]["material_coverage"] == "complete"
    assert query("separate-mask")["data"] == query("alpha")["data"]
    assert query("separate-mask", (108, 54))["data"] == query("alpha", (108, 54))["data"]
    with Image.open(work / "alpha.png") as png:
        rear, mask = png.getpixel(CENTER), png.getpixel((108, 54))
        assert rear != png.getpixel((4, 4)) and mask[0] > mask[2] and rear != mask

    no_texture = capture("missing-texture", POSE, "masked.pugc", "missing-texture.zip", mode="textured", code=4)
    data = no_texture["data"]
    assert (data["coverage"], data["geometry_coverage"], data["material_coverage"]) == ("partial", "complete", "partial")
    assert [row["code"] for row in no_texture["diagnostics"]] == ["texture_missing"]
    assert query("missing-texture")["data"]["source_ref"]["record_index"] == 1

    partial = capture("missing", POSE, "masked.pugc", "missing.zip", code=4)
    assert partial["data"]["coverage"] == "partial" and partial["artifacts"]["pick_index"]
    missing = query("missing", code=4)
    assert missing["data"] == {"kind": "unknown", "pixel": list(CENTER), "coverage": "partial"}
    assert missing["diagnostics"][0]["code"] == "pick_coverage_partial"

    terrain = trimesh.creation.box(extents=(2, .5, 2))
    terrain.apply_translation((0, 2, 0))
    island = work / "terrain.glb"
    island.write_bytes(terrain.export(file_type="glb"))
    scene = map_scene(work / "bare.pugc", work / "parts.zip", island=island)
    top_down, _ = camera_record({"eye_cm": [0, 0, 800], "target_cm": [0, 0, 0], "ortho_height_cm": 500}, SIZE)
    frame, index = work / "island.png", work / "island.pick"
    with renderer(scene, chromium=chromium) as (render, (url,)):
        png, _, pixels = render.capture(url, frame, camera=top_down, resolution=SIZE, preset="top",
                                        ids=None, island=True, pick=True)
    publish_frame(frame, index, png=png, pixels=pixels, resolution=SIZE, manifest=scene.manifest)
    assert query("island")["data"]["kind"] == "terrain"
    assert query("island", (4, 4))["data"]["kind"] == "water"
    print("Chromium pixel picking passed rotated, orthographic, clipped, alpha cutout, missing mesh and island cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pugc", default="pugc")
    parser.add_argument("--base-pugc", help="Executable from a base-only installation")
    parser.add_argument("--chromium", type=Path)
    args = parser.parse_args()
    paths = [shutil.which(name) for name in (args.pugc, args.base_pugc or args.pugc)]
    if not all(paths):
        parser.error("Install the wheel or pass the corresponding pugc executable")
    with TemporaryDirectory(prefix="pugc-pick-acceptance-") as temporary:
        run(Path(temporary), *([str(Path(path).resolve())] for path in paths),
            args.chromium.resolve() if args.chromium else None)
