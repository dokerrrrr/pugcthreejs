"""Measure native stock, render six faces and four perspectives, then pack a portable index."""

from __future__ import annotations

import argparse
import base64
import ctypes as ct
import gzip
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from hashlib import sha256
from math import cos, pi, sin
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pugc_toolkit.appearance_palette import NativeAppearance
from pugc_toolkit.resources import CATALOG, MESHES, PROFILE, TEXTURES
from pugc_toolkit.visual_faces import orientations

SIDE = 192
TILE = 112
BATCH = 12
BASES = {k: v for k, v in orientations().items() if "@" not in k}


def digest(raw):
    return sha256(raw).hexdigest()


def jsondata(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def camera(angle):
    eye = np.array([cos(angle), sin(angle), 0.52])
    eye /= np.linalg.norm(eye)
    u = np.array([-sin(angle), cos(angle), 0.0])
    return np.array([u, np.cross(eye, u), eye])


def largest(mask):
    """Largest all-covered axis-aligned rectangle, image coordinates (right/bottom exclusive)."""
    heights = [0] * mask.shape[1]
    best, rect = 0, None
    for y, row in enumerate(mask.tolist()):
        stack = []
        for x, on in enumerate(row + [False]):
            level = 0
            if x < len(heights):
                level = heights[x] = heights[x] + 1 if on else 0
            start = x
            while stack and stack[-1][1] > level:
                start, h = stack.pop()
                area = h * (x - start)
                if area > best:
                    best, rect = area, (start, y + 1 - h, x, y + 1)
            if level and (not stack or stack[-1][1] < level):
                stack.append((start, level))
    return rect


def evidence(depth, slots, rgba, names, ok, span):
    mask = slots >= 0
    known = mask & ok[slots]
    # Preserve a coarse depth image for shape retrieval; zero is empty.
    level = np.where(mask, np.clip(np.rint((depth + 1) * 126 + 2), 1, 254), 0).astype("uint8")
    z = np.asarray(Image.fromarray(level).resize((48, 48), Image.Resampling.NEAREST))
    result = dict(
        fill=round(float(mask.mean()), 5),
        known=round(float(known.mean()), 5),
        center=round(float(mask[72:120, 72:120].mean()), 4),
        depth48=base64.b64encode(z.tobytes()).decode(),
    )
    if not mask.any():
        return result
    # Projected material shares, not the count of slots in the whole mesh.
    counts = np.bincount(slots[mask], minlength=len(names))
    dominant = np.argsort(-counts)[:4]
    result["mats"] = [[names[i], round(float(counts[i] / mask.sum()), 4)] for i in dominant if counts[i]]
    if known.any():
        colors = rgba[known, :3]
        result["rgb"] = np.median(colors, axis=0).astype(int).tolist()
        result["contrast"] = round(float(colors.mean(axis=1).std()), 1)

    # Search broad low-relief patches from the largest exposed material regions.
    # A single square cell is occupied only when all 16 underlying rays hit.
    def rectangle(flag):
        return largest(flag.reshape(48, 4, 48, 4).all(axis=(1, 3)))

    candidates = []
    for i in dominant[:2]:
        if not counts[i]:
            break
        hit = slots == i
        middle = float(np.median(depth[hit]))
        for flag in (hit, hit & (np.abs(depth - middle) <= 0.12)):
            rect = rectangle(flag)
            if not rect:
                continue
            l, t, r, b = rect
            region = np.s_[t * 4 : b * 4, l * 4 : r * 4]
            surface = depth[region]
            relief = float(np.ptp(surface)) / 2
            width, height = (r - l) / 48, (b - t) / 48
            cm = [width * span[0], height * span[1]]
            merit = width * height / (1 + relief * span[2] / max(0.001, min(cm)) * 8)
            patch = dict(
                rect48=rect,
                material=names[i],
                fraction=round(width * height, 5),
                relief_cm=round(relief * span[2], 3),
                recess_cm=round((1 - float(np.median(surface))) * span[2] / 2, 3),
            )
            if ok[i]:
                patch["rgb"] = np.median(rgba[region][:, :, :3].reshape(-1, 3), axis=0).astype(int).tolist()
            candidates.append((merit, patch))
    if candidates:
        result["patch"] = max(candidates, key=lambda x: x[0])[1]
    return result


def library(path):
    fn = ct.CDLL(str(path)).draw
    fn.argtypes = [ct.c_int] * 2 + [ct.c_void_p] * 8 + [ct.c_float] + [ct.c_void_p] * 3
    fn.restype = None
    return fn


def bake(native, oid, draw):
    geometry = native.geometry(oid)
    rows = native.materials(oid)
    xyz, idx, uv = geometry.vertices, geometry.triangles, geometry.triangle_uvs
    if not len(idx) or not np.isfinite(xyz).all() or not np.isfinite(uv).all():
        raise ValueError(f"No finite renderable geometry for {oid}")
    lo, hi = xyz.min(axis=0).astype(float), xyz.max(axis=0).astype(float)
    mid, ext = (hi + lo) / 2, hi - lo
    names = ["unassigned"] + [k.rsplit("/", 1)[-1] for k in rows]
    slots = np.zeros(len(idx), np.int32)
    materials = {name: i for i, name in enumerate(rows, 1)}
    for section in geometry.sections:
        slots[section.first_triangle : section.first_triangle + section.triangle_count] = materials[
            section.material
        ]
    images = [None] + [
        np.ascontiguousarray(m.texture) if m.texture is not None else None for m in rows.values()
    ]
    ok = np.array([im is not None for im in images])
    wh = np.array([(0, 0) if im is None else im.shape[1::-1] for im in images], np.int32)
    addresses = np.array([0 if im is None else im.ctypes.data for im in images], np.uintp)
    cut = np.array(
        [0]
        + [
            255 * (m.alpha_cutoff if m.alpha_mode == "mask" else 0.5 if m.alpha_mode == "blend" else 0)
            for m in rows.values()
        ],
        np.float32,
    )
    arrays = [
        np.ascontiguousarray(x, dtype=d) for x, d in ((xyz, np.float32), (idx, np.int32), (uv, np.float32))
    ]
    pointers = [x.ctypes.data for x in (*arrays, slots, addresses, wh, cut)]
    if (
        xyz.shape[1:] != (3,)
        or idx.shape[1:] != (3,)
        or uv.shape != (len(idx), 3, 2)
        or idx.min() < 0
        or idx.max() >= len(xyz)
    ):
        raise ValueError("Malformed triangle arrays")
    views = Image.new("RGBA", (TILE * 10, TILE))
    item = dict(
        bounds_cm=np.round(np.stack((lo, hi)) * 100, 5).tolist(),
        triangles=len(idx),
        pieces=geometry.instance_count,
        faces={},
    )
    for j, (side, Q) in enumerate([*BASES.items(), *((None, camera((i + 0.5) * pi / 2)) for i in range(4))]):
        span = abs(Q) @ ext
        den = np.maximum(span / 2, 1e-7) if side else np.full(3, max(np.linalg.norm(ext) * 0.56, 1e-7))
        M = np.ascontiguousarray(np.column_stack([Q, -Q @ mid]) / den[:, None], np.float32)
        depth = np.full((SIDE, SIDE), -2, np.float32)
        owner = np.full((SIDE, SIDE), -1, np.int32)
        rgba = np.zeros((SIDE, SIDE, 4), np.uint8)
        draw(
            len(idx),
            SIDE,
            *pointers,
            M.ctypes.data,
            0 if side else 3.5,
            depth.ctypes.data,
            owner.ctypes.data,
            rgba.ctypes.data,
        )
        if side:
            item["faces"][side] = evidence(depth, owner, rgba, names, ok, span * 100)
        else:
            # Restrained relief shading only for the perspective thumbnails.
            gy, gx = np.gradient(depth)
            lighting = np.clip(0.94 + 2.4 * (gx + gy), 0.62, 1.18)
            rgba[:, :, :3] = np.clip(rgba[:, :, :3] * lighting[:, :, None], 0, 255).astype("uint8")
        views.paste(Image.fromarray(rgba).resize((TILE, TILE), Image.Resampling.LANCZOS), (j * TILE, 0))
    return item, views


def process(task):
    ids, cache, path, meshes, textures = task
    draw = library(path)
    with NativeAppearance(meshes, textures) as native:
        if not (native.identity["canonical_mesh_pack"] and native.identity["canonical_texture_pack"]):
            raise ValueError("The bundled atlas must be baked from the two canonical archives.")
        native._image = lru_cache(maxsize=32)(native._decode)
        for i, oid in enumerate(ids):
            target = cache / f"{oid}.json"
            if not target.exists():
                item, images = bake(native, oid, draw)
                images.save(cache / f"{oid}.png")
                target.write_bytes(jsondata(item))
                native.library._geometry.cache_clear()
            if i % 20 == 0:
                print(os.getpid(), i + 1, "/", len(ids), oid, flush=True)


def pack(ids, dest, cache):
    rows = {}
    pages = []
    for off in range(0, len(ids), BATCH):
        chunk = ids[off : off + BATCH]
        page = Image.new("RGBA", (TILE * 10, len(chunk) * TILE))
        for i, oid in enumerate(chunk):
            item = json.loads((cache / f"{oid}.json").read_bytes())
            item["tile"] = [len(pages), i]
            rows[str(oid)] = item
            with Image.open(cache / f"{oid}.png") as tile:
                page.paste(tile, (0, i * TILE))
        target = dest / ("page-%02d.webp" % len(pages))
        # Keep four antialiasing levels in the portable thumbnails. Measurements,
        # depth and masks above always use the original raster before compression.
        page.putalpha(page.getchannel("A").point(lambda a: round(a / 85) * 85))
        page.save(target, quality=51, method=5)
        pages.append(digest(target.read_bytes()))
    source = json.loads((CATALOG / "pack_contents.json").read_bytes())
    body = dict(
        schema=1,
        profile_sha256=digest(PROFILE.read_bytes()),
        mesh_sha256=source["models_zip_sha256"],
        texture_sha256=source["textures_zip_sha256"],
        axes=list(BASES),
        tile_px=TILE,
        page_sha256=pages,
        rows=rows,
    )
    (dest / "measurements.json.gz").write_bytes(gzip.compress(jsondata(body), compresslevel=6, mtime=0))
    print(len(rows), "props", len(pages), "pages", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--dest", type=Path, default=CATALOG / "atlas")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--meshes", type=Path, default=MESHES)
    parser.add_argument("--textures", type=Path, default=TEXTURES)
    parser.add_argument("--ids", type=int, nargs="+", help="Inspect selected IDs in the scratch cache only")
    a = parser.parse_args()
    inp = json.loads(PROFILE.read_bytes())["objects"]
    ids = sorted(int(k) for k, v in inp.items() if v["type"] == "Prop")
    if a.ids and not set(a.ids) <= set(ids):
        parser.error("Only profile Prop IDs are supported.")
    src = Path(__file__).with_name("atlas_raster.c")
    rev = digest(src.read_bytes() + Path(__file__).read_bytes() + PROFILE.read_bytes())
    cache = a.work / rev[:16]
    cache.mkdir(parents=True, exist_ok=True)
    print(cache, flush=True)
    with tempfile.TemporaryDirectory() as directory:
        lib = Path(directory) / "raster.so"
        subprocess.run(
            ["cc", "-std=c99", "-O3", "-fPIC", "-shared", str(src), "-lm", "-o", str(lib)], check=True
        )
        todo = list(dict.fromkeys(a.ids)) if a.ids else ids
        with ProcessPoolExecutor(a.jobs) as workers:
            list(
                workers.map(
                    process, [(todo[j :: a.jobs], cache, lib, a.meshes, a.textures) for j in range(a.jobs)]
                )
            )
    if not a.ids:
        a.dest.mkdir(parents=True, exist_ok=True)
        pack(ids, a.dest, cache)


if __name__ == "__main__":
    main()
