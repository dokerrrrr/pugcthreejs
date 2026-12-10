"""Exercise installed pugc preview/flythrough through real headless Chromium."""
import argparse
import gzip
import io
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image, ImageChops


def run(*argv, cwd=None):
    proc = subprocess.run(argv, cwd=cwd, check=False, capture_output=True)
    if proc.returncode:
        raise RuntimeError(f"{argv}: {proc.stdout.decode(errors='replace')} {proc.stderr.decode(errors='replace')}")
    return proc.stdout


def image_bounds(image):
    pixels = image.convert("RGB")
    background = Image.new("RGB", pixels.size, pixels.getpixel((0, 0)))
    return ImageChops.difference(pixels, background).getbbox()


def smoke(directory, pugc, chromium):
    scene = directory / "scene.zip"
    # One right triangle whose vertices are already in view metres.
    asset = (struct.pack("<III", 0xFFFFFFFE, 1, 3)
             + struct.pack("<24f", -1, 0, 0, 1, 0, 0, -1, 2, 0, *([0] * 15))
             + struct.pack("<III", 0, 1, 0)
             + struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1))
    with ZipFile(scene, "w") as archive:
        archive.writestr("bp-mesh/12005.bin.gz", gzip.compress(asset))

    def cli(*args):
        return json.loads(run(pugc, "--json", *args, cwd=directory))["data"]

    assert "operations" in cli("schema", "compose")["properties"]
    base = cli("init", "project.json", "--name", "Render acceptance")
    recipe = {"schema": 1, "base_sha256": base["project_sha256"],
              "operations": [{"op": "add", "id": "marker", "fields": {
                  "objectId": 12005, "at_cm": [0, 0, 0], "assembly": "fixture"}}],
              "checks": [{"id": "origin", "type": "position", "instance": "marker", "expected_cm": [0, 0, 0]}]}
    (directory / "recipe.json").write_text(json.dumps(recipe), encoding="utf-8")
    built = cli("compose", "project.json", "recipe.json", "--out", "map.pugc")
    assert built["checks"][0]["status"] == "pass"
    options = ("map.pugc", "--meshes", str(scene), "--no-island")
    if chromium:
        options += ("--chromium", str(chromium))
    start = {"eye_cm": [0, 800, 240], "target_cm": [0, 0, 240], "fov_deg": 35}
    end = {**start, "eye_cm": [180, 800, 240], "target_cm": [180, 0, 240]}
    (directory / "camera.json").write_text(json.dumps(start), encoding="utf-8")
    preview = cli("preview", *options, "--camera-file", "camera.json", "--size", "192", "108", "--out", "frame.png")
    assert preview["pugc_sha256"] == built["pugc_sha256"]
    assert preview["render"]["triangles"] == 1, preview
    with Image.open(directory / "frame.png") as png:
        assert png.size == (192, 108), png.size
        assert png.convert("RGBA").getchannel("A").getextrema() == (255, 255)
        bounds = image_bounds(png)
        assert bounds and (bounds[1] + bounds[3]) / 2 > png.height / 2, bounds

    (directory / "camera-path.json").write_text(json.dumps({
        "fps": 4, "keyframes": [{"time_s": 0, **start}, {"time_s": 0.5, **end}]
    }), encoding="utf-8")
    report = cli("flythrough", *options, "--path", "camera-path.json", "--size", "192", "108", "--out", "flight.mp4")
    assert report["frames"] == 3 and report["pugc_sha256"] == preview["pugc_sha256"], report
    raw = run("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream=codec_name,width,height,nb_frames", "-of", "json", "flight.mp4", cwd=directory)
    stream, = json.loads(raw)["streams"]
    assert stream == {"codec_name": "h264", "width": 192, "height": 108, "nb_frames": "3"}, stream
    lengths = []
    for index in (0, 2):
        png = run("ffmpeg", "-v", "error", "-i", "flight.mp4", "-vf", f"select=eq(n\\,{index})",
                  "-frames:v", "1", "-threads", "1", "-f", "image2pipe", "-vcodec", "png", "-", cwd=directory)
        with Image.open(io.BytesIO(png)) as frame:
            gray = frame.convert("L")
            difference = ImageChops.difference(gray, Image.new("L", gray.size, gray.getpixel((0, 0))))
            hit = difference.point(lambda p: 255 if p >= 12 else 0).getbbox()
            assert hit is not None, f"Frame {index} is blank"
            lengths.append(hit[0])
    assert abs(lengths[0] - lengths[1]) >= 12, lengths
    print("Chromium preview: PNG, 192×108, visible and upright; flythrough: 3 decoded H.264 frames, camera moved")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pugc", default="pugc")
    parser.add_argument("--chromium", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pugc-render-acceptance-") as temporary:
        smoke(Path(temporary), args.pugc, args.chromium)
