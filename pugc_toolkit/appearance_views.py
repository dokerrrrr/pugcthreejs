"""Evidence-oriented comparison of full reference and native UV-textured views.

For ordinary use: python -m pugc_toolkit.appearance_views --help
Only the common, geometric, base-color observation is scored. No external
screenshots (exposure/lighting unknown), background or hidden faces are scored.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image, ImageDraw

from .appearance_views_render import (
    Camera, Material, Scene, Texture, TriangleBatch, fit_cameras, raster, preview_rgb,
    SUPPORTED, COLOR_UNKNOWN, ALPHA_UNKNOWN, BLENDED, COINCIDENT, SUN_DIRECTION,
)


DEFAULT_SCALES = (1, 2, 4, 8, 16)
STATE_NAMES = {COLOR_UNKNOWN: "color_unresolved", ALPHA_UNKNOWN: "visibility_unresolved",
               BLENDED: "blend_unresolved", COINCIDENT: "conflicting_coincident_surfaces"}
SUPPORT_CODES = {
    "background": [207, 207, 207],
    "native_only": [38, 118, 189],
    "reference_only": [210, 84, 49],
    "shared_but_not_aligned": [142, 144, 151],
    "aligned_but_not_supported": [150, 104, 166],
    "supported": [14, 143, 114],
}


def _fraction(a, b):
    return float(a / b) if b else None


def _oklab(rgb):
    """Oklab distances on linear sRGB, not a game-validated perceptual scale."""
    lms = rgb @ np.array([
        [.4122214708, .2119034982, .0883024619],
        [.5363325363, .6806995451, .2817188376],
        [.0514459929, .1073969566, .6299787005],
    ], dtype=np.float32)
    return np.cbrt(lms) @ np.array([
        [.2104542553, 1.9779984951, .0259040371],
        [.7936177850, -2.4285922050, .7827717662],
        [-.0040720468, .4505937099, -.8086757660],
    ], dtype=np.float32)


def _color(a, b):
    d = b - a
    delta = np.linalg.norm(d, axis=-1)
    return {"mean_oklab_distance": float(np.mean(delta,dtype=np.float64)),
            "p50_oklab_distance": float(np.quantile(delta, .5)),
            "p90_oklab_distance": float(np.quantile(delta, .9)),
            "mean_oklab_native_minus_reference": np.mean(d, axis=0,dtype=np.float64).tolist(),
            "reference_mean_oklab": np.mean(a, axis=0,dtype=np.float64).tolist(),
            "native_mean_oklab": np.mean(b, axis=0,dtype=np.float64).tolist()}


def _cells(array, size, h, w):
    return array[:h*size, :w*size].reshape(h, size, w, size, *array.shape[2:])


def _axis(g):
    """Dominant gradient axis (not stripe direction) modulo 180 degrees."""
    gx, gy = g[:, 0], g[:, 1]
    xx, yy, xy = float(np.sum(gx*gx)), float(np.sum(gy*gy)), float(np.sum(gx*gy))
    energy = xx + yy
    anisotropy = np.hypot(xx-yy, 2*xy) / energy if energy > 1e-20 else 0.
    angle = (np.degrees(np.arctan2(2*xy, xx-yy)) / 2) % 180 if anisotropy >= .12 else None
    return {"angle_deg_screen_x_to_down": None if angle is None else float(angle),
            "anisotropy": float(anisotropy)}


def _structure(a, b, support, scales, pitch, minimum, *, batch_a=None, batch_b=None):
    rows = []
    for scale in scales:
        h, w = (n//scale for n in support.shape)
        row = {"cell_px": scale, "cell_width_cm": scale*pitch}
        if h < 2 or w < 2:
            rows.append({**row, "sample_count": 0, "status": "insufficient_common_support"})
            continue
        cells = _cells(support, scale, h, w).all(axis=(1,3))
        adjacent = cells[:-1,:-1] & cells[1:,:-1] & cells[:-1,1:]
        if batch_a is not None and batch_b is not None:
            for batch in (batch_a,batch_b):
                g = _cells(batch, scale, h, w)
                v = g[:,0,:,0]
                single = (g == v[:,None,:,None]).all(axis=(1,3))
                adjacent &= (single[:-1,:-1] & single[1:,:-1] & single[:-1,1:]
                             & (v[:-1,:-1] == v[1:,:-1]) & (v[:-1,:-1] == v[:-1,1:]))
        n = int(adjacent.sum())
        row["sample_count"] = n
        if n < minimum:
            rows.append({**row, "status": "insufficient_common_support"})
            continue
        grad = []
        for color in (a,b):
            m = _cells(color, scale, h, w).mean(axis=(1,3))
            gx = (m[:-1,1:] - m[:-1,:-1])[adjacent]
            gy = (m[1:,:-1] - m[:-1,:-1])[adjacent]
            grad.append(np.stack([gx,gy], axis=1).astype(np.float64))
        ga, gb = grad
        ea, eb = (float(np.sqrt(np.mean(g ** 2))) for g in grad)
        # 0.0005 in Oklab / cell is below the reported resolvable-pattern floor.
        on_a, on_b = ea >= .0005, eb >= .0005
        status = ("observed_both" if on_a and on_b else "pattern_on_one_side" if on_a or on_b
                  else "no_resolvable_pattern_on_either_side")
        axis_a, axis_b = _axis(ga) if on_a else None, _axis(gb) if on_b else None
        ang_a = None if axis_a is None else axis_a["angle_deg_screen_x_to_down"]
        ang_b = None if axis_b is None else axis_b["angle_deg_screen_x_to_down"]
        rows.append({**row, "status": status, "reference_gradient_rms": ea,
                     "native_gradient_rms": eb,
                     "gradient_rms_difference": float(np.sqrt(np.mean((gb-ga)**2))),
                     "aligned_signed_gradient_cosine": (
                         float(np.clip(np.sum(ga*gb) / (ga.size * ea * eb), -1, 1))
                         if on_a and on_b else None),
                     "reference_gradient_axis": axis_a,
                     "native_gradient_axis": axis_b,
                     "dominant_axis_difference_deg": None if ang_a is None or ang_b is None
                     else float(abs((ang_b-ang_a + 90) % 180 - 90))})
    return rows


def _counts(frame):
    return {
        "mesh_projected_px": int(np.isfinite(frame.mesh_depth).sum()),
        "front_candidate_px": int((frame.state > 0).sum()),
        "base_color_supported_px": int((frame.state == SUPPORTED).sum()),
        **{key + "_px": int((frame.state == state).sum()) for state,key in STATE_NAMES.items()},
    }


def _scene_identity(scene):
    # Shared materials may be used by many props. Distinct evidence remains distinct
    # even when the same display name was supplied by unrelated producers.
    ids, rows, tags = {}, [], []
    for batch in scene.batches:
        m = batch.material
        k = id(m)
        if k not in ids:
            ids[k] = len(rows)
            row = {"label": m.label, "status": m.status, "alpha_mode": m.alpha_mode,
                   "alpha_cutoff": m.alpha_cutoff, "double_sided": m.double_sided,
                   "factor_linear_rgba": None if m.factor is None else m.factor.tolist(),
                   "evidence": m.evidence, "triangles": 0}
            if m.texture is not None:
                a = m.texture.rgba
                row["base_color_texture"] = {
                    "rgba8_sha256": sha256(np.ascontiguousarray(a)).hexdigest(),
                    "dimensions": [a.shape[1], a.shape[0]], "wrap_s": m.texture.wrap_s,
                    "wrap_t": m.texture.wrap_t, "within_level_filter": m.texture.filter}
            rows.append(row)
        idx = ids[k]
        tags.append(idx)
        rows[idx]["triangles"] += len(batch.positions_cm)
    return {**scene.identity, "triangles": sum(row["triangles"] for row in rows),
            "material_evidence": rows}, np.asarray(tags)


def _visible_materials(frame, tags):
    hits = frame.state > 0
    ok = frame.state == SUPPORTED
    front = np.bincount(tags[frame.batch[hits]], minlength=int(tags.max()+1))
    known = np.bincount(tags[frame.batch[ok]], minlength=int(tags.max()+1))
    return [{"material_index": i, "front_candidate_px": int(v), "supported_px": int(known[i])}
            for i,v in enumerate(front) if v]


def _regions(frame, scene, other_hits, aligned, support, a, b, minimum):
    region_names = list(dict.fromkeys(x.region for x in scene.batches if x.region is not None))
    group_ids = {name: i for i,name in enumerate(region_names)}
    mapping = np.array([group_ids.get(x.region, -1) for x in scene.batches], dtype=np.int32)
    with_front = frame.batch >= 0
    grid = np.full(frame.state.shape, -1, dtype=np.int32)
    grid[with_front] = mapping[frame.batch[with_front]]
    rows = []
    for j, name in enumerate(region_names):
        any_ref = grid == j
        visible = int(any_ref.sum())
        spec = any_ref & support
        n = int(spec.sum())
        status = "not_observed" if not visible else "insufficient_common_support" if n < minimum else "measured"
        rows.append({"reference_region": name, "status": status, "reference_front_px": visible,
                     "native_overlap_px": int((other_hits & any_ref).sum()),
                     "geometric_support_px": int((aligned & any_ref).sum()),
                     "joint_base_color_px": n, "joint_support_fraction_of_reference_front": _fraction(n,visible),
                     "color": _color(a[spec], b[spec]) if n >= minimum else None})
    return rows


def _compare_frames(ref, native, reference_scene, ref_tags, native_tags, camera, *,
                    depth_tolerance_cm, normal_tolerance_deg, minimum, min_fraction, scales):
    a, b = ref, native
    mesh_a, mesh_b = np.isfinite(a.mesh_depth), np.isfinite(b.mesh_depth)
    hit_a, hit_b = a.state > 0, b.state > 0
    joint = hit_a & hit_b
    delta = np.full(joint.shape, np.inf)
    delta[joint] = abs(a.depth[joint] - b.depth[joint])
    # Both facing directions point toward the camera even when double-sided.
    # Unknown sidedness has already abstained where visibility or color is unknown.
    aligned_depth = joint & (delta <= depth_tolerance_cm)
    angular = np.sum(a.normals*b.normals, axis=-1)
    aligned = aligned_depth & (angular >= np.cos(np.deg2rad(normal_tolerance_deg)) - 1e-7)
    support = aligned & (a.state == SUPPORTED) & (b.state == SUPPORTED)
    metric_n = int(support.sum())
    union = int((hit_a | hit_b).sum())
    joint_n = int(joint.sum())
    geometric_n = int(aligned.sum())
    support_fraction = _fraction(metric_n, union)
    fully_framed = a.framing["completely_framed"] and b.framing["completely_framed"]
    if metric_n < minimum:
        status = "abstain_insufficient_common_observation"
    elif not fully_framed:
        status = "partial_view_clipped"
    elif support_fraction is None or support_fraction < min_fraction:
        status = "partial_view_low_common_support"
    else:
        status = "measured_on_common_visible_support"
    unknown_a = np.isin(a.state, (ALPHA_UNKNOWN, BLENDED, COINCIDENT))
    unknown_b = np.isin(b.state, (ALPHA_UNKNOWN, BLENDED, COINCIDENT))
    unknown_visibility = int((unknown_a | unknown_b).sum())
    known_sil_a, known_sil_b = hit_a & ~(unknown_a | unknown_b), hit_b & ~(unknown_a | unknown_b)
    aa, bb = _oklab(a.rgb_linear), _oklab(b.rgb_linear)
    result = {
        "status": status,
        "reference": {**a.framing, **_counts(a), "visible_materials": _visible_materials(a, ref_tags)},
        "native": {**b.framing, **_counts(b), "visible_materials": _visible_materials(b, native_tags)},
        "geometry_only": {
            "projected_mesh_silhouette_iou": _fraction(int((mesh_a & mesh_b).sum()), int((mesh_a | mesh_b).sum())),
            "front_candidate_overlap_px": joint_n, "front_candidate_union_px": union,
            "front_candidate_iou": _fraction(joint_n, union),
            "resolved_visibility_iou_where_both_visibility_known": _fraction(
                int((known_sil_a & known_sil_b).sum()), int((known_sil_a | known_sil_b).sum())),
            "unresolved_visibility_union_px": unknown_visibility,
            "reference_only_front_candidate_px": int((hit_a & ~hit_b).sum()),
            "native_only_front_candidate_px": int((hit_b & ~hit_a).sum()),
            "median_abs_depth_delta_on_front_overlap_cm": float(np.median(delta[joint])) if joint_n else None,
            "p90_abs_depth_delta_on_front_overlap_cm": float(np.quantile(delta[joint], .9)) if joint_n else None,
            "within_depth_tolerance_px": int(aligned_depth.sum()),
            "within_depth_and_normal_tolerance_px": geometric_n,
        },
        "base_color_support": {
            "matched_px": metric_n, "fraction_of_front_candidate_union": support_fraction,
            "fraction_of_depth_normal_supported": _fraction(metric_n, geometric_n),
            "fraction_of_reference_front": _fraction(metric_n, int(hit_a.sum())),
            "fraction_of_native_front": _fraction(metric_n, int(hit_b.sum())),
            "aligned_but_color_or_visibility_unresolved_px": geometric_n - metric_n,
        },
        "color": _color(aa[support],bb[support]) if metric_n >= minimum else None,
    }
    if metric_n >= minimum:
        pitch = camera.width_cm / a.state.shape[1]
        result["whole_frame_pattern"] = _structure(aa,bb,support,scales,pitch,minimum)
        # Same-material interior on each side rejects texture contrast created only
        # by comparing unrelated adjacent props, role borders or clipped silhouettes.
        result["within_surface_pattern"] = _structure(
            aa,bb,support,scales,pitch,minimum,batch_a=a.batch,batch_b=b.batch)
    else:
        result["whole_frame_pattern"] = None
        result["within_surface_pattern"] = None
    result["reference_regions"] = _regions(a, reference_scene, hit_b, aligned, support, aa, bb, minimum)
    layer = np.empty((*joint.shape,3), np.uint8)
    for mask, label in (
        (np.ones(joint.shape,dtype=bool), "background"),
        (hit_a & ~hit_b, "reference_only"), (hit_b & ~hit_a, "native_only"),
        (joint & ~aligned, "shared_but_not_aligned"), (aligned & ~support, "aligned_but_not_supported"),
        (support, "supported"),
    ):
        layer[mask] = SUPPORT_CODES[label]
    err = layer.copy()
    # Residual on valid material only. Black = exact match, warm = larger distance.
    error = np.clip(np.linalg.norm(aa[support] - bb[support], axis=-1) / .35, 0, 1)
    err[support] = np.round(255 * np.stack([error, error**2 * .67, error**3 * .06], axis=-1)).astype(np.uint8)
    return result, layer, err


def _artifact(image, path):
    p = Path(path)
    image.save(p, format="PNG", compress_level=7)
    rgba = image.convert("RGBA")
    return {"file": p.name, "resolution": list(rgba.size),
            "png_sha256": sha256(p.read_bytes()).hexdigest(),
            "decoded_rgba_sha256": sha256(rgba.tobytes()).hexdigest()}


def _triptych(tiles, labels, *, footer):
    w,h = tiles[0].size
    sheet = Image.new("RGB", (3*w,h+48), (242,242,242))
    draw = ImageDraw.Draw(sheet)
    for i,(tile, caption) in enumerate(zip(tiles,labels,strict=True)):
        sheet.paste(tile,(i*w,24))
        draw.text((i*w+5,5),caption,fill=(21,32,43))
    draw.text((5,h+30),footer,fill=(21,32,43))
    return sheet


def _capture(a,b,layer,error,camera,out):
    aa, bb = Image.fromarray(preview_rgb(a)), Image.fromarray(preview_rgb(b))
    ca, cb = Image.fromarray(preview_rgb(a, shaded=True)), Image.fromarray(preview_rgb(b, shaded=True))
    support, residual = Image.fromarray(layer), Image.fromarray(error)
    images = {
        "reference-albedo": aa, "native-albedo": bb, "support": support, "residual": residual,
        "reference-controlled-shade": ca, "native-controlled-shade": cb,
        "paired-albedo": _triptych((aa,bb,residual), ("Reference", "Native", "Aligned base-color error"),
                                  footer="Same camera; purple hatching = unknown color or visibility. Error only inside common support."),
        "paired-controlled-shade": _triptych((ca,cb,support), ("Reference (fixed light)",
                                  "Native (fixed light)", "Measurement support"),
                                  footer="Geometry normals and fixed directional Lambert light. Not PUBG PBR or a game screenshot."),
    }
    return {kind: _artifact(img,out / f"{camera.name}-{kind}.png") for kind,img in images.items()}


def compare_scenes(reference: Scene, native: Scene, *, cameras=None, out_dir=None, width=640, height=448,
                   depth_tolerance_cm=35., normal_tolerance_deg=40., min_shared_px=32,
                   min_support_fraction=.25, scales=DEFAULT_SCALES):
    """Compare aligned subjects under identical projection and appearance sampling.

    Standard output is descriptive statistics, not a combined similarity grade.
    No metric is generated for rows with less than the declared common support.
    """
    if (type(width) is not int or type(height) is not int or not 32 <= width <= 1600
            or not 32 <= height <= 1600 or width*height > 2_000_000):
        raise ValueError("Image dimension bounds: 32–1600 pixels, at most 2 MP")
    if not (0 <= depth_tolerance_cm <= 1e5 and 0 <= normal_tolerance_deg <= 90
            and 4 <= min_shared_px <= width*height and 0 <= min_support_fraction <= 1):
        raise ValueError("Invalid common-support tolerances")
    scales = tuple(scales)
    if not scales or any(not isinstance(s,int) or not 1<=s<=64 for s in scales) or tuple(sorted(set(scales))) != scales:
        raise ValueError("Pattern cell scales must be increasing unique integers in 1–64")
    official_defaults = cameras is None
    cameras = fit_cameras((reference,native),width,height) if official_defaults else tuple(cameras)
    if not 1 <= len(cameras) <= 16 or len({x.name.casefold() for x in cameras}) != len(cameras):
        raise ValueError("Supply 1–16 uniquely named cameras")
    out = Path(out_dir) if out_dir is not None else None
    if out is not None:
        if out.is_symlink():
            raise ValueError("Export destination may not be a symbolic link")
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            raise ValueError("Export destination must be a new or empty directory")
    reference_id, tags_a = _scene_identity(reference)
    native_id, tags_b = _scene_identity(native)
    report = {
        "schema": "pugc-appearance-views/1",
        "reference_identity": reference_id, "native_identity": native_id,
        "scope": "all supplied subject triangles; no ROI crop, no terrain/water/sky in appearance score",
        "camera_source": "auto_fit_union" if official_defaults else "explicit_shared_camera_list",
        "conditions": {
            "coordinates": "game XYZ cm; one sample per pixel center, common orthographic projection",
            "surface_color": "unlit linear sRGB base color × material factor × vertex color; PNG sRGB display",
            "exposure": "one fixed transfer on both arms; no exposure adjustment; external screenshots are not accepted for scoring",
            "textures": "top-left image UV, affine interpolation in orthographic projection, material wrap, linear-space mip filtering by projected isotropic UV footprint",
            "controlled_shade_diagnostic": {
                "metrics_use_this": False, "light_direction_world": SUN_DIRECTION.tolist(),
                "formula": "base color × (0.47+0.53×max(0,n·l)) using visible face normal",
                "not_game_pbr": True,
            },
            "align_depth_cm": depth_tolerance_cm,
            "align_normal_deg": normal_tolerance_deg,
            "min_matched_px_for_metrics": min_shared_px,
            "min_matched_fraction_for_measured_view_label": min_support_fraction,
            "pattern_cell_sizes_px": list(scales),
            "pattern_min_energy_oklab_rms_per_cell": .0005,
            "residual_display_saturates_at_oklab_distance": .35,
            "support_legend_srgb": SUPPORT_CODES,
        },
        "limits": [
            "Hidden, backfacing, clipped, subpixel and texture/alpha-unresolved surfaces are unobserved or unscored.",
            "A high supported-region match never covers missing silhouette, unmatched geometry, unknown alpha or missing textures.",
            "Blended layers with fractional opacity and contradictory coplanar colors abstain; no behind-layer substitution.",
            "Scored pattern is the aligned projected base-color structure, including chromatic gradients; within-surface rows additionally exclude triangle-batch/material boundaries.",
            "Source image appearance is treated as declared base color; baked illumination cannot be unbaked. Arbitrary shaded captures/exposures are not comparable.",
            "No PBR normal, metallic, roughness, emissive, shadow, ambient occlusion, environment lighting or PUBG client fidelity is established by these frames.",
            "Scale-dependent observations can be spatially correlated; counts across cameras are repeated projected observations, not independent surfaces or a confidence interval.",
        ],
        "views": {},
    }
    # Stage artifacts beside the requested export directory. A failed render never
    # leaves a report with hashes that point to an incomplete PNG set.
    def run(destination):
        samplers = {}
        for c in cameras:
            fa = raster(reference,c,width,height,samplers=samplers)
            fb = raster(native,c,width,height,samplers=samplers)
            row, layer, residual = _compare_frames(fa,fb,reference,tags_a,tags_b,c,
                depth_tolerance_cm=depth_tolerance_cm, normal_tolerance_deg=normal_tolerance_deg,
                minimum=min_shared_px, min_fraction=min_support_fraction, scales=scales)
            row["camera"] = c.json(width,height)
            if destination is not None:
                row["artifacts"] = _capture(fa,fb,layer,residual,c,destination)
            report["views"][c.name] = row
        rows = list(report["views"].values())
        m = sum(x["base_color_support"]["matched_px"] for x in rows)
        u = sum(x["geometry_only"]["front_candidate_union_px"] for x in rows)
        report["summary"] = {
            "views_total": len(rows), "views_with_numeric_base_color": sum(x["color"] is not None for x in rows),
            "fully_framed_views": sum(x["reference"]["completely_framed"] and x["native"]["completely_framed"] for x in rows),
            "views_meeting_reported_support_rule": sum(x["status"] == "measured_on_common_visible_support" for x in rows),
            "matched_pixel_observations": m, "front_union_pixel_observations": u,
            "matched_fraction_of_front_candidate_union": _fraction(m,u),
            "overall_similarity_score": None,
        }
    if out is None:
        run(None)
    else:
        with tempfile.TemporaryDirectory(prefix=".appearance-",dir=out.parent) as stage:
            staged = Path(stage)
            run(staged)
            p = staged / "report.json"
            p.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n",encoding="utf-8")
            for artifact in sorted(staged.iterdir()):
                if artifact != p:
                    # Link atomically with no overwrite: another process may
                    # have created a file after the initial empty-dir check.
                    os.link(artifact,out / artifact.name)
            os.link(p,out / p.name)
    return report


from .appearance_views_input import compare_native, from_surface, from_native_map


def main(argv=None):
    from .appearance_views_input import compare_files
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, help="Reference OBJ or GLB/glTF bundle entry file")
    parser.add_argument("map", type=Path, help="Saved .pugc with its exact validating .pugc.json receipt")
    parser.add_argument("--meshes", required=True, type=Path, help="Local native meshes ZIP")
    parser.add_argument("--textures", required=True, type=Path, help="Local native textures ZIP")
    parser.add_argument("--bindings", type=Path, help="Optional native texture binding override JSON")
    parser.add_argument("--out", required=True, type=Path, help="New or empty directory for evidence PNGs and report")
    parser.add_argument("--cameras", type=Path, help="List of {name,eye_cm,target_cm,ortho_height_cm} camera objects")
    parser.add_argument("--bundle-root", type=Path)
    parser.add_argument("--bundle-texture", action="append", default=[], metavar="NAME=PATH", help="Bind one source image name to an explicitly supplied local file")
    parser.add_argument("--material-file", type=Path)
    parser.add_argument("--obj-color-space", choices=("linear","srgb"))
    parser.add_argument("--units-cm", type=float)
    parser.add_argument("--up-axis")
    parser.add_argument("--source-origin", type=float, nargs=3, default=(0,0,0))
    parser.add_argument("--origin-cm", type=float, nargs=3, default=(0,0,0))
    parser.add_argument("--yaw-deg", type=float, default=0)
    parser.add_argument("--mirror-x", action="store_true")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=448)
    parser.add_argument("--depth-tolerance-cm", type=float, default=35.)
    parser.add_argument("--normal-tolerance-deg", type=float, default=40.)
    parser.add_argument("--min-shared-px", type=int, default=32)
    parser.add_argument("--min-support-fraction", type=float, default=.25)
    args = parser.parse_args(argv)
    try:
        texture_files = {}
        for entry in args.bundle_texture:
            name,sep,path = entry.partition("=")
            if not sep or not path or not name or name in texture_files:
                raise ValueError("--bundle-texture expects distinct NAME=PATH bindings")
            texture_files[name] = Path(path)
        report = compare_files(
            args.reference,args.map, meshes=args.meshes,textures=args.textures,bindings=args.bindings,
            source_options=dict(bundle_root=args.bundle_root, texture_files=texture_files or None,
                obj_color_space=args.obj_color_space, units_cm=args.units_cm, up_axis=args.up_axis,
                source_origin=args.source_origin, origin_cm=args.origin_cm, yaw_deg=args.yaw_deg,
                mirror_x=args.mirror_x, material_file=args.material_file),
            out_dir=args.out,camera_path=args.cameras,width=args.width,height=args.height,
            depth_tolerance_cm=args.depth_tolerance_cm,normal_tolerance_deg=args.normal_tolerance_deg,
            min_shared_px=args.min_shared_px,min_support_fraction=args.min_support_fraction,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(report["summary"], ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
