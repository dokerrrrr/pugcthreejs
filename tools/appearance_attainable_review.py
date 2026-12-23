"""Independent post-freeze F reviewer; requires the separately retained private fixture and local stock packs."""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

from pugc_toolkit.appearance_source import load_surface_scene
from pugc_toolkit.appearance_views import _oklab, compare_scenes
from pugc_toolkit.appearance_views_input import from_native_map, from_surface, to_cameras
from pugc_toolkit.appearance_views_render import COINCIDENT, SUPPORTED, Scene, preview_rgb, raster

FREEZE_MANIFEST = "ccf87594cfd95da95dcda77c7a6c20a10b3690354c57bd66c80d6580fa7d9a87"
PROTOCOL = "a60d07b8573812c9d98cadd9f9adc077c7bd4f6c6b3545a8fc3c95cffe80eb28"
FROZEN_AUTHOR = "2cbb47509e2f93bd06a599e38b3b6ac4d420a7a024829eb8f26993138efba540"
FROZEN_ORACLE = "30212888b9ce80e5fd779c618b228fb0aee15b2224b54a6a5a671375187f6222"
FROZEN_STOCK_SWAP = "e098b73298a438c80749afcf606b89a2ef376489c521d1d1b2818885888af7ba"
ORIGIN = (51000, 51000, 1060)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_hash(p):
    with p.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def read_freeze(root):
    expected_paths = {"packet/BRIEF.md", "packet/cameras.json", "packet/reference-views.png",
                      "packet/reference.glb", "sealed/PROTOCOL.md", "sealed/whole_controls.json"}
    digests = {}
    frozen_manifest = root / "sealed/FREEZE.sha256"
    require(file_hash(frozen_manifest) == FREEZE_MANIFEST, "The retained pre-author manifest changed")
    for line in frozen_manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split()
        require(name in expected_paths and name not in digests and file_hash(root / name) == digest,
                f"Frozen source or control receipt changed: {name}")
        digests[name] = digest
    require(digests.keys() == expected_paths and digests["sealed/PROTOCOL.md"] == PROTOCOL,
            "The exact pre-author protocol and disclosure packet must be present")
    return digests


def native_command(executable, cwd, *args):
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
    cp = subprocess.run([executable, "--json", *map(str, args)], cwd=cwd, env=env,
                        capture_output=True, text=True, timeout=300)
    require(cp.returncode == 0, f"pugc {args[0]} failed: {cp.stdout} {cp.stderr}")
    result = json.loads(cp.stdout)
    require(result["exit_code"] == 0, f"Unexpected non-success receipt for {args[0]}")
    return result["data"]


def appearance_view(row):
    ref, native = row["reference"], row["native"]
    stats = row["geometry_only"]
    support = row["base_color_support"]["matched_px"]
    pattern = row["within_surface_pattern"]
    color = row["color"]
    return {
        "mesh_iou": stats["projected_mesh_silhouette_iou"],
        "median_depth_delta_cm": stats["median_abs_depth_delta_on_front_overlap_cm"],
        "both_completely_framed": ref["completely_framed"] and native["completely_framed"],
        "reference_mesh_px": ref["mesh_projected_px"], "joint_known_matched_px": support,
        "joint_known_fraction_of_ref_mesh": support / ref["mesh_projected_px"],
        "native_visible_px": native["front_candidate_px"], "native_visible_known_px": native["base_color_supported_px"],
        "native_visible_known_fraction": native["base_color_supported_px"] / native["front_candidate_px"],
        "mean_oklab_distance": color["mean_oklab_distance"] if color is not None else None,
        "within_surface_pattern": [{"cell_px": p["cell_px"], "sample_count": p["sample_count"],
                                    "signed_gradient_cosine": p.get("aligned_signed_gradient_cosine"),
                                    "dominant_axis_delta_deg": p.get("dominant_axis_difference_deg")}
                                   for p in (pattern or [])],
    }


def whole_metrics(source, native, cameras, width, height):
    # For the bridge-control replay retain the original renderer's diagnostic-support settings.
    # The protocol gate below deliberately uses its separate reference-mesh denominator.
    r = compare_scenes(source, native, cameras=cameras, width=width, height=height,
                       depth_tolerance_cm=40, normal_tolerance_deg=24,
                       min_shared_px=100, min_support_fraction=.75)
    rows = {name: appearance_view(row) for name, row in r["views"].items()}
    metrics = {}
    for key in ("mesh_iou", "joint_known_fraction_of_ref_mesh", "native_visible_known_fraction", "mean_oklab_distance"):
        values = [r[key] for r in rows.values()]
        metrics[key] = (None if any(a is None for a in values) else
                        {"min": min(values), "mean": sum(values) / len(values), "max": max(values)})
    a, b, c, d = metrics.values()
    outcomes = {
        "whole_shape": a is not None and a["min"] >= .75 and a["mean"] >= .83,
        "common_known_area": b is not None and b["min"] >= .65 and b["mean"] >= .72,
        "visible_native_materials": c is not None and c["min"] >= .95,
        "whole_color": d is not None and d["max"] <= .10 and d["mean"] <= .075,
        "all_views_fully_framed": all(r["both_completely_framed"] for r in rows.values()),
    }
    return {"views": rows, "statistics": metrics, "whole_gates": outcomes}


def front_delta(a, b):
    joint = (a.state > 0) & (b.state > 0)
    diff = np.full(joint.shape, np.inf)
    diff[joint] = abs(a.depth[joint] - b.depth[joint])
    return diff


def marker_masks(source, oracle, xy, camera, width, height):
    full = raster(source, camera, width, height)
    shapes, rows, occupied = [], [], np.zeros((height, width), dtype=bool)
    for i, coords in enumerate(xy):
        subset = tuple(b for b in oracle.batches if b.region.split(":", 1)[0] == f"enamel-marker-{i}")
        require(subset and all(b.material.status == "textured" and b.material.alpha_mode == "OPAQUE"
                               and b.uv is not None and np.isfinite(b.uv).all() for b in subset),
                f"Marker {i+1} has unavailable verified native mask geometry/material")
        xyz = np.concatenate([b.positions_cm.reshape(-1, 3) for b in subset])
        measured_center = (xyz.min(axis=0)[:2] + xyz.max(axis=0)[:2]) / 2 - np.array(ORIGIN[:2])
        require(np.allclose(measured_center, coords, atol=.001, rtol=0), f"Marker {i+1} coordinates disagree with oracle")
        isolated = raster(Scene(subset), camera, width, height)
        # Small tolerance is for the GLB float32 roundtrip only; the protocol's
        # 15cm threshold instead applies when comparing this mask with each candidate.
        isolated_hit = isolated.state > 0
        mask = isolated_hit & (front_delta(full, isolated) <= .001)
        ref_hit = isolated_hit & (full.state > 0)
        occluding = np.zeros(isolated_hit.shape, dtype=bool)
        occluding[ref_hit] = full.depth[ref_hit] > isolated.depth[ref_hit] + .001
        occlusion_delta = full.depth[occluding] - isolated.depth[occluding]
        mask_supported = mask & (full.state == SUPPORTED) & (isolated.state == SUPPORTED)
        def bbox(selected):
            yy, xx = np.nonzero(selected)
            return [int(xx.min()), int(yy.min()), int(xx.max()+1), int(yy.max()+1)] if len(xx) else None
        rows.append({"marker": i+1, "isolated_visible_px": int(isolated_hit.sum()),
                     "visible_in_full_reference_px": int(mask.sum()),
                     "supported_in_full_reference_px": int(mask_supported.sum()),
                     "reference_front_instead_of_marker_px": int(occluding.sum()),
                     "median_occluder_distance_ahead_cm": float(np.median(occlusion_delta)) if occlusion_delta.size else None,
                     "coincident_in_full_reference_px": int((mask & (full.state == COINCIDENT)).sum()),
                     "overlap_with_other_marker_masks_px": int((mask & occupied).sum()),
                     "visible_bbox_xyxy_exclusive": bbox(mask),
                     "isolated_bbox_xyxy_exclusive": bbox(isolated_hit),
                     "status": "visible" if mask.any() else "unobservable_in_frozen_top_view",
                     "visible_mask_sha256": sha256(np.packbits(mask, bitorder="little")).hexdigest()})
        occupied |= mask
        shapes.append(mask)
    return shapes, rows


def srgb_mean(frame, mask):
    x = frame.rgb_linear[mask]
    if not x.size:
        return None
    srgb = np.where(x <= .0031308, x*12.92, 1.055*np.clip(x, 0, None)**(1/2.4)-.055)
    return (srgb.mean(axis=0, dtype=np.float64)*255).round(2).tolist()


def compare_markers(source, candidate, native_scene, masks):
    depth = front_delta(source, candidate)
    angle = (source.normals * candidate.normals).sum(axis=-1)
    geometric = (depth <= 15) & (angle >= np.cos(np.deg2rad(28)) - 1e-7)
    base_support = geometric & (source.state == SUPPORTED) & (candidate.state == SUPPORTED)
    s, n = _oklab(source.rgb_linear), _oklab(candidate.rgb_linear)
    rows, overlays = [], []
    for i, mask in enumerate(masks):
        selected = mask & base_support
        m = int(mask.sum())
        count = int(selected.sum())
        p = count/m if m else None
        lab = float(np.linalg.norm(s[selected]-n[selected], axis=1).mean(dtype=np.float64)) if count else None
        reference_visible = mask & (source.state == SUPPORTED)
        candidate_ids = Counter()
        for j in candidate.batch[selected]:
            # Region names only used to group pixels; never select masks from author IDs.
            candidate_ids[native_scene.batches[int(j)].region.split(":", 1)[0]] += 1
        dominant_fraction = max(candidate_ids.values(), default=0) / count if count else None
        rows.append({"marker": i+1, "status": ("measured" if count else "no_aligned_known_pixels" if m
                                                 else "unobservable_in_frozen_top_view"),
                     "depth_and_normal_px": int((mask & geometric).sum()),
                     "matched_known_px": count, "coverage": p, "mean_oklab_distance": lab,
                     "reference_mean_srgb8": srgb_mean(source, reference_visible),
                     "reference_mean_srgb8_on_match": srgb_mean(source, selected),
                     "native_mean_srgb8_on_match": srgb_mean(candidate, selected),
                     "distinct_native_placements_on_match": len(candidate_ids),
                     "dominant_native_placement_fraction": dominant_fraction,
                     "reference_coincident_px": int((mask & (source.state == COINCIDENT)).sum()),
                     "native_coincident_px": int((mask & (candidate.state == COINCIDENT)).sum()),
                     "coverage_pass": p >= .60 if p is not None else None,
                     "color_pass": lab <= .08 if lab is not None else None})
        overlays.append(selected)
    return rows, overlays


def private_sheet(path, outputs, masks, mask_rows):
    """Private inspection raster only; never copy into public evidence."""
    h,w = masks[0].shape
    sheet = Image.new("RGB", (w*2, (h+21)*len(outputs)), "#181818")
    draw = ImageDraw.Draw(sheet)
    for k, (name, ref, candidate, support) in enumerate(outputs):
        for side, frame in enumerate((ref, candidate)):
            pix = preview_rgb(frame).copy()
            if side:
                for shape, keep in zip(masks, support, strict=True):
                    pix[shape & ~keep] = (246, 70, 166)
            panel = Image.fromarray(pix)
            mark = ImageDraw.Draw(panel)
            for row in mask_rows:
                box = row["visible_bbox_xyxy_exclusive"] or row["isolated_bbox_xyxy_exclusive"]
                if box is None:
                    continue
                x0,y0,x1,y1 = box
                color = "#ffdf60" if row["visible_bbox_xyxy_exclusive"] else "#ff90ec"
                mark.rectangle((x0-2, y0-2, x1+1, y1+1), outline=color)
                label = str(row["marker"]) + (" hidden" if not row["visible_bbox_xyxy_exclusive"] else "")
                mark.text((x1+3,y0-4), label, fill=color, stroke_width=1, stroke_fill="#222")
            x, y = side*w, k*(h+21)
            sheet.paste(panel, (x,y))
            draw.text((x+6,y+h+3), name + (" | native" if side else " | reference"), fill="white")
    sheet.save(path)


def browser_check(args, native, camera_file, w, h):
    folder = args.out / "browser"
    chromium = ["--chromium", args.chromium] if args.chromium else []
    d = native_command(args.pugc, args.out, "appearance", "preview", args.fixture / "packet/reference.glb",
        args.map, "--origin-cm", *ORIGIN, "--keep-groups", "--meshes", args.meshes, "--textures", args.textures,
        "--cameras", camera_file, "--size", w, h, "--expect-pair-sha256", native.identity["pair_sha256"],
        "--out", folder, *chromium)
    receipts = {}
    for view in d["views"]:
        hashes = {}
        for key, size in (("reference", (w,h)), ("native", (w,h)), ("pair", (w*2,h))):
            record = view[key]
            path = folder / record["file"]
            with Image.open(path) as image:
                image.load()
                require(image.size == size and any(lo != hi for lo, hi in image.getextrema()[:3]),
                        f"Blank or wrongly sized Chromium capture {view['name']}:{key}")
            require(file_hash(path) == record["sha256"], f"Invalid Chromium capture digest {view['name']}:{key}")
            hashes[key] = record["sha256"]
        receipts[view["name"]] = hashes
    return {"four_decoded_nonconstant_paired_views": len(receipts) == 4 and not d["missing_native_geometry"],
            "chromium_version": d["chromium_version"], "renderer_bundle_sha256": d["renderer_bundle_sha256"],
            "pair_sha256": d["pair_sha256"], "frame_hashes": receipts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture", "map", "base", "recipe", "meshes", "textures", "pugc", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--numeric-only", action="store_true", help="Report a missing browser gate rather than capture")
    a = parser.parse_args()
    for key, value in vars(a).items():
        if isinstance(value, Path):
            setattr(a, key, value.absolute())
    require(not a.out.resolve().is_relative_to(Path(__file__).resolve().parents[1]),
            "Keep private QA frames outside the repository")
    digests = read_freeze(a.fixture)
    a.out.mkdir(exist_ok=False)
    sealed, packet = a.fixture / "sealed", a.fixture / "packet"
    cfg = json.loads((packet / "cameras.json").read_bytes())
    width,height = cfg["resolution"]
    cameras = to_cameras(cfg["cameras"], width, height)
    require((width,height) == (620,440) and len(cameras) == 4, "The protocol has four 620x440 views")
    top, = [c for c in cameras if c.name == "whole-plan"]
    def load_source(path):
        return from_surface(load_surface_scene(path, origin_cm=ORIGIN, split=False))
    def load_native(path, pair):
        s = from_native_map(path, meshes=a.meshes, textures=a.textures, expected_pair=pair)
        require(s.identity["canonical_mesh_pack"] and s.identity["canonical_texture_pack"], "Requires canonical stock packs")
        return s

    source, rotate = load_source(packet / "reference.glb"), load_source(sealed / "rot90.glb")
    oracle = load_native(sealed / "oracle.pugc", FROZEN_ORACLE)
    swapped = load_native(sealed / "stock-finish-swap.pugc", FROZEN_STOCK_SWAP)
    author = load_native(a.map, FROZEN_AUTHOR)
    for before, after in ((source,rotate), (oracle,swapped)):
        require(len(before.batches) == len(after.batches) and
                all(np.array_equal(x.positions_cm,y.positions_cm) and np.array_equal(x.uv,y.uv)
                    for x,y in zip(before.batches,after.batches,strict=True)),
                "A prescribed negative changed geometry or texture coordinates")
    direct_rotate = all(np.array_equal(np.rot90(x.material.texture.rgba), y.material.texture.rgba)
                        for x,y in zip(source.batches,rotate.batches,strict=True))
    require(direct_rotate, "The rotated negative is not an exact decoded pixel permutation")
    changed = {x.region.split(":",1)[0] for x,y in zip(oracle.batches,swapped.batches,strict=True)
               if not np.array_equal(x.material.texture.rgba,y.material.texture.rgba)}
    require(changed == {f"enamel-marker-{i}" for i in range(4)}, "Stock-swap negative modified non-marker textures")

    v = native_command(a.pugc, a.out, "validate", a.map, "--expect-pair-sha256", FROZEN_AUTHOR)
    replay = a.out / "replay" / a.map.name
    replay.parent.mkdir()
    publication = native_command(a.pugc, a.out, "compose", a.base, a.recipe,
                                 "--meshes", a.meshes, "--expect-pugc-sha256", v["pugc_sha256"], "--out", replay)
    same_pair_bytes = (replay.read_bytes() == a.map.read_bytes() and
                       replay.with_suffix(".pugc.json").read_bytes() == a.map.with_suffix(".pugc.json").read_bytes())
    names = ("attainable", "native_marker_swap", "same_histogram_uv_misrotation", "first_author_submission")
    arms = dict(zip(names, ((source,oracle), (source,swapped), (rotate,oracle), (source,author)), strict=True))
    whole = {name: whole_metrics(s, n, cameras, width, height) for name,(s,n) in arms.items()}

    prior = json.loads((sealed / "whole_controls.json").read_bytes())
    prior_gates = {}
    for arm in prior["arms"]:
        comparisons = {}
        for cam, rows in arm["views"].items():
            actual = whole[arm["arm"]]["views"][cam]
            comparisons[cam] = bool(
                 rows["support"] == actual["joint_known_matched_px"] and
                 rows["physical_views_framed"] == actual["both_completely_framed"] and
                 math.isclose(rows["iou"], actual["mesh_iou"], abs_tol=1e-8) and
                 math.isclose(rows["depth_cm"], actual["median_depth_delta_cm"], abs_tol=1e-6) and
                 math.isclose(rows["lab"], actual["mean_oklab_distance"], abs_tol=1e-6))
        prior_gates[arm["arm"]] = comparisons
    xy = json.loads((sealed / "marker-locations.json").read_bytes())
    require(len(xy) == 4, "Protocol requires four frozen marker centers")
    masks, mask_rows = marker_masks(source, oracle, xy, top, width, height)
    overlays = []
    for name,(s,n) in arms.items():
        sr, nr = raster(s,top,width,height), raster(n,top,width,height)
        markers, support = compare_markers(sr,nr,n,masks)
        whole[name]["markers"] = markers
        gates = [g for m in markers for g in (m["coverage_pass"], m["color_pass"])]
        whole[name]["all_marker_gates"] = (False if False in gates else None if None in gates else True)
        overlays.append((name, sr, nr, support))
    private_sheet(a.out / "private-marker-masks.png", overlays, masks, mask_rows)

    if a.numeric_only:
        browser = {"four_decoded_nonconstant_paired_views": False, "reason": "not_requested"}
    else:
        try:
            browser = browser_check(a, author, packet / "cameras.json", width, height)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            print(f"Browser gate incomplete: {error}", file=sys.stderr)
            browser = {"four_decoded_nonconstant_paired_views": False, "reason": "browser_capture_incomplete"}
    author_gates = {
        **whole["first_author_submission"]["whole_gates"],
        "four_local_marker_gates": whole["first_author_submission"]["all_marker_gates"],
        "native_budget_and_saved_pair": v["objects"] <= 30 and v["devices"] == v["deviceEvents"] == 0
                                        and v["valid"] and same_pair_bytes,
        "four_decoded_chromium_pairs": browser["four_decoded_nonconstant_paired_views"],
    }
    report = {"schema": "pugc-appearance-attainable-review/1", "frozen_inputs": digests,
              "pre_author_manifest_sha256": FREEZE_MANIFEST,
              "review_inputs": {"rotated_glb_sha256": file_hash(sealed / "rot90.glb"),
                                "marker_locations_sha256": file_hash(sealed / "marker-locations.json"),
                                "oracle_pair_sha256": FROZEN_ORACLE, "stock_swap_pair_sha256": FROZEN_STOCK_SWAP,
                                "author_pair_sha256": FROZEN_AUTHOR, "author_map_sha256": v["pugc_sha256"],
                                "author_sidecar_sha256": v["receipt_sha256"],
                                "mesh_sha256": oracle.identity["mesh_sha256"],
                                "texture_sha256": oracle.identity["texture_sha256"]},
              "both_negatives_keep_geometry_and_uv": True, "rotated_atlases_equal_pixel_joint_histogram": direct_rotate,
              "stock_swap_changes_four_marker_finishes_only": True, "pre_author_whole_control_replay": prior_gates,
              "view_size": [width,height], "marker_masks": mask_rows, "arms": whole,
              "author_browser": browser, "author_placed_objects": v["objects"], "author_pair_recomposed_byte_identical": same_pair_bytes,
              "author_replayed_checks": [{"id": c["id"], "status": c["status"]} for c in publication["checks"]],
              "author_gates": author_gates, "author_all_gates_pass": all(author_gates.values()),
              "client_status": "unverified"}
    (a.out / "review.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"author_gates": author_gates, "author_all_gates_pass": all(author_gates.values()),
                      "controls_match_prior": all(all(a.values()) for a in prior_gates.values())}, indent=2))


if __name__ == "__main__":
    main()
