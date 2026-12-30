"""Regenerate fixture pixels and inspect actual whole props in held-out cameras."""
from __future__ import annotations

import argparse
import ctypes as ct
from functools import lru_cache
from hashlib import sha256
import json
from math import cos, radians, sin
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
SIZE = 360


def camera(yaw, pitch, roll=0):
    a, b, c = map(radians, (yaw, pitch, roll))
    observer = np.array([cos(a) * cos(b), sin(a) * cos(b), sin(b)])
    right = np.array([-sin(a), cos(a), 0.])
    up = np.cross(observer, right)
    return np.array([cos(c) * right + sin(c) * up, -sin(c) * right + cos(c) * up, observer])


def render(native, draw, oid, yaw, pitch, roll=0, *, scale=(1,1,1), axes=(1,2,3)):
    g, materials = native.geometry(oid), native.materials(oid)
    xyz = g.vertices * np.asarray(scale)[None, :]
    xyz = np.stack([xyz[:, abs(a) - 1] * (1 if a > 0 else -1) for a in axes], axis=1)
    lower, upper = xyz.min(axis=0), xyz.max(axis=0)
    origin = (lower + upper) / 2
    # Projection uses non-atlas directions, 360 px, a distinct camera
    # distance, and normalizes using actual projected extents.
    basis = camera(yaw, pitch, roll)
    radial = max(np.linalg.norm(upper - lower) * .53, 1e-6)
    matrix = np.ascontiguousarray(np.column_stack((basis, -basis @ origin)) / radial, np.float32)
    addrs, wh, thresholds = [0], [(0,0)], [0]
    images = []
    for m in materials.values():
        a = None if m.texture is None else np.ascontiguousarray(m.texture)
        images.append(a)  # hold references until the raster call returns
        addrs.append(0 if a is None else a.ctypes.data)
        wh.append((0,0) if a is None else a.shape[1::-1])
        thresholds.append(255 * (m.alpha_cutoff if m.alpha_mode == "mask" else
                                 .5 if m.alpha_mode == "blend" else 0))
    slots = np.zeros(len(g.triangles), np.int32)
    by_material = {name: i for i, name in enumerate(materials, 1)}
    for section in g.sections:
        slots[section.first_triangle:section.first_triangle+section.triangle_count] = by_material[section.material]
    inputs = [np.ascontiguousarray(a, d) for a, d in (
        (xyz, np.float32), (g.triangles, np.int32), (g.triangle_uvs, np.float32),
        (slots, np.int32), (addrs, np.uintp), (wh, np.int32), (thresholds, np.float32),
    )]
    z = np.full((SIZE,SIZE), -2, np.float32)
    owner = np.full((SIZE,SIZE), -1, np.int32)
    rgba = np.zeros((SIZE,SIZE,4), np.uint8)
    draw(len(g.triangles), SIZE, *(a.ctypes.data for a in (*inputs, matrix)), 4.7,
         *(a.ctypes.data for a in (z, owner, rgba)))
    # Flatten only missing neighbours when estimating local relief. Transparent
    # edges preserve coverage rather than simulating paint color.
    gy, gx = np.gradient(z)
    light = np.clip(1.03 + np.clip(gy, -.09, .09)*1.8 + np.clip(gx, -.09, .09)*2.3, .64, 1.19)
    rgba[:, :, :3] = np.rint(np.clip(rgba[:, :, :3] * light[:, :, None], 0, 255)).astype(np.uint8)
    return Image.fromarray(rgba)


def backdrop(seed, object_image):
    # Completely synthetic matte with seeded foreground-independent noise and
    # a soft shadow. It is not a real photo or an in-game capture.
    w, h = object_image.size
    rng = np.random.default_rng(seed)
    low = np.array(([137, 126, 105], [149, 157, 150], [105, 112, 126])[seed % 3])
    day = np.linspace(15, -21, h).reshape(-1,1,1)
    noise = rng.integers(-8,9,(h,w,1))
    rgb = np.clip(low[None,None,:] + day + noise, 0, 255).astype(np.uint8)
    image = Image.fromarray(rgb).convert("RGBA")
    shadow = Image.new("L", (w,h))
    box = object_image.getchannel("A").getbbox()
    if box:
        l, _, r, b = box
        if r > l:
            ImageDraw.Draw(shadow).ellipse((l, max(0,b-13), r, min(b+12,h-1)), fill=115)
    image.paste((47, 44, 37, 255), (0,0,w,h), shadow.filter(ImageFilter.GaussianBlur(8)))
    image.alpha_composite(object_image)
    return image.convert("RGB")


def fixture(native, draw, case, output):
    desc = dict(case["render"])
    oid = desc.pop("object")
    crop = desc.pop("crop", None)
    bg = desc.pop("background", None)
    im = render(native, draw, oid, **desc)
    if bg is not None:
        im = backdrop(bg, im)
    if crop:
        im = im.crop(tuple(round(v * SIZE) for v in crop))
    path = output / case["image"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".jpg":
        im.save(path, quality=86, subsampling=2)
    else:
        im.save(path)
    return sha256(path.read_bytes()).hexdigest()


def comparison(native, draw, rows, output):
    viewpoints = [(-58,8,0), (31,38,0), (147,14,0)]
    step, offset = 222, 269
    img = Image.new("RGB", (offset + step * len(viewpoints), (188 * len(rows)) + 32), "#e8ebe8")
    d = ImageDraw.Draw(img)
    d.text((8,8),"Actual native mesh | 3 new perspectives | fitted axis scale",fill="black")
    for i, r in enumerate(rows):
        y = 32+i*188
        d.text((8,y+24), r["label"],fill="black")
        if r.get("objectId") is None:
            d.text((8,y+44), "No eligible result", fill="black")
            continue
        d.text((8,y+46), f"{r['objectId']}  scale {r['scale']}",fill="black")
        for j,(a,b,c) in enumerate(viewpoints):
            im = render(native, draw, r["objectId"], a, b, c, scale=r["scale"], axes=r.get("axes", (1,2,3)))
            im.thumbnail((176,174), Image.Resampling.LANCZOS)
            img.paste(im, (offset + j*step + 16, y + 1), im)
        native.library._geometry.cache_clear()
    img.save(output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pinned", type=Path, required=True)
    p.add_argument("--asset-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--review", type=Path, help="Optional JSON of candidate placements to compare; no map writes")
    a = p.parse_args()
    sys.path.insert(0, str(a.pinned.resolve()))
    from pugc_toolkit.appearance_palette import NativeAppearance

    head = subprocess.check_output(["git", "-C", str(a.pinned), "rev-parse", "HEAD"], text=True).strip()
    data = json.loads((HERE / "cases.json").read_bytes())
    if head != data["baseline"]:
        p.error("Fixture generation requires the same immutable baseline checkout as cases.json.")
    path = a.pinned / "tools/atlas_raster.c"
    digest = subprocess.check_output(["git", "-C", str(a.pinned), "show", f"{head}:tools/atlas_raster.c"])
    if path.read_bytes() != digest:
        p.error("Baseline raster source has uncommitted changes.")
    with TemporaryDirectory() as tmp:
        so = Path(tmp) / "atlas.so"
        subprocess.run(["cc", "-std=c99", "-O3", "-fPIC", "-shared", str(path), "-lm", "-o", str(so)],
                       check=True)
        draw = ct.CDLL(str(so)).draw
        draw.argtypes = [ct.c_int]*2 + [ct.c_void_p]*8 + [ct.c_float] + [ct.c_void_p]*3
        draw.restype = None
        with NativeAppearance(a.asset_dir/"ugc_meshes_all.zip", a.asset_dir/"PUGC_Textures_Ready.zip") as native:
            if not (native.identity["canonical_mesh_pack"] and native.identity["canonical_texture_pack"]):
                p.error("Use the benchmark's canonical native archives.")
            native._image = lru_cache(maxsize=16)(native._decode)
            if a.review:
                comparison(native, draw, json.loads(a.review.read_bytes()), a.out)
            else:
                for case in data["cases"]:
                    if "render" in case:
                        print(case["image"], fixture(native, draw, case, a.out), flush=True)
                        native.library._geometry.cache_clear()


if __name__ == "__main__":
    main()
