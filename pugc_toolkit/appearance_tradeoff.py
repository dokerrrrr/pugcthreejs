"""Compare native alternatives on an identical observed reference/color cohort."""
from __future__ import annotations

from hashlib import sha256
from itertools import islice
from numbers import Real

import numpy as np

from .appearance_views import _counts, _fraction, _oklab
from .appearance_views_input import from_native_map, from_surface, to_cameras
from .appearance_views_render import SUPPORTED, raster

MIN_COMMON_PIXELS = 32
MIN_COMMON_FRACTION = .25
TIE_OKLAB = 1e-6
MAX_CAMERAS = 16
MAX_PIXELS_PER_VIEW = 2_000_000
MAX_PIXEL_VISITS = 48_000_000
MAX_TRIANGLES_PER_SCENE = 1_500_000
MAX_TRIANGLE_VISITS = 18_000_000


def _aligned_pair(ref, native, ref_mesh, ref_front, depth_cm, min_normal_dot):
    """Match the existing appearance comparison's depth and facing-normal rules."""
    mesh = np.isfinite(native.mesh_depth)
    front = native.state > 0
    overlapping = ref_front & front
    aligned = np.zeros_like(front)
    delta = np.abs(ref.depth[overlapping] - native.depth[overlapping])
    normal_dot = np.sum(ref.normals[overlapping] * native.normals[overlapping], axis=-1)
    aligned[overlapping] = (delta <= depth_cm) & (normal_dot >= min_normal_dot)
    known = aligned & (ref.state == SUPPORTED) & (native.state == SUPPORTED)
    front_union = int((ref_front | front).sum())
    return {
        "framing": native.framing,
        "pixels": _counts(native),
        "geometry_only": {
            "projected_mesh_silhouette_iou": _fraction(int((ref_mesh & mesh).sum()),
                                                      int((ref_mesh | mesh).sum())),
            "reference_only_front_candidate_px": int((ref_front & ~front).sum()),
            "native_only_front_candidate_px": int((front & ~ref_front).sum()),
            "front_candidate_union_px": front_union,
            "depth_normal_aligned_px": int(aligned.sum()),
        },
        "base_color_support": {
            "matched_px": int(known.sum()),
            "fraction_of_front_candidate_union": _fraction(int(known.sum()), front_union),
            "fraction_of_reference_front": _fraction(int(known.sum()), int(ref_front.sum())),
        },
    }, front, aligned, known


def _paired_color(ref, before, after, common):
    ref_lab = _oklab(ref.rgb_linear[common])
    eb = np.linalg.norm(_oklab(before.rgb_linear[common]) - ref_lab, axis=-1)
    ea = np.linalg.norm(_oklab(after.rgb_linear[common]) - ref_lab, axis=-1)
    change = ea.astype(np.float64) - eb
    n = len(change)
    lower = int((change < -TIE_OKLAB).sum())
    higher = int((change > TIE_OKLAB).sum())
    return {
        "before": {"mean_oklab_distance": float(eb.mean(dtype=np.float64)),
                   "median_oklab_distance": float(np.median(eb))},
        "after": {"mean_oklab_distance": float(ea.mean(dtype=np.float64)),
                  "median_oklab_distance": float(np.median(ea))},
        "mean_oklab_distance_after_minus_before": float(change.mean()),
        "median_paired_oklab_change_after_minus_before": float(np.median(change)),
        "fraction_improved": lower / n,
        "fraction_worsened": higher / n,
        "fraction_tied": (n-lower-higher) / n,
    }


def _view(ref, before, after, depth_cm, min_normal_dot):
    ref_mesh = np.isfinite(ref.mesh_depth)
    ref_front = ref.state > 0
    old, bfront, balign, bknown = _aligned_pair(ref, before, ref_mesh, ref_front,
                                                depth_cm, min_normal_dot)
    new, afront, aalign, aknown = _aligned_pair(ref, after, ref_mesh, ref_front,
                                                depth_cm, min_normal_dot)
    jointly_aligned = balign & aalign
    common = bknown & aknown
    n = int(common.sum())
    union = int((ref_front | bfront | afront).sum())
    f = _fraction(n, union)
    reasons = []
    if not all(frame.framing["completely_framed"] for frame in (ref, before, after)):
        reasons.append("clipped_reference_or_native_view")
    if n < MIN_COMMON_PIXELS:
        reasons.append("too_few_common_pixels")
    if f is None or f < MIN_COMMON_FRACTION:
        reasons.append("common_fraction_below_threshold")
    return {
        "status": "unavailable" if reasons else "measured_on_three_way_common_support",
        "reasons": reasons,
        "reference": {"framing": ref.framing, "pixels": _counts(ref)},
        "before": old,
        "after": new,
        "common_support": {
            "matched_px": n,
            "front_candidate_union_px": union,
            "fraction_of_front_candidate_union": f,
            "fraction_of_reference_front": _fraction(n, int(ref_front.sum())),
            "depth_normal_aligned_all_px": int(jointly_aligned.sum()),
            "aligned_but_color_or_visibility_unresolved_px": int(jointly_aligned.sum())-n,
            "known_on_before_pair_only_px": int((bknown & ~aknown).sum()),
            "known_on_after_pair_only_px": int((aknown & ~bknown).sum()),
            "mask_sha256_row_major_uint8": sha256(common.astype(np.uint8).tobytes()).hexdigest(),
        },
        "color": None if reasons else _paired_color(ref, before, after, common),
    }


def _validate(cameras, width, height, depth_tolerance_cm, normal_tolerance_deg):
    if (type(width) is not int or type(height) is not int or not 32 <= width <= 1600
            or not 32 <= height <= 1600 or width*height > MAX_PIXELS_PER_VIEW):
        raise ValueError("Image dimensions must be 32–1600 pixels and no more than 2 MP")
    for value, upper in ((depth_tolerance_cm, 1e5), (normal_tolerance_deg, 90)):
        if isinstance(value, bool) or not isinstance(value, Real) or not 0 <= value <= upper:
            raise ValueError("Invalid depth or normal tolerance")
    if cameras is None:
        raise ValueError("Explicit shared orthographic cameras are required")
    cameras = tuple(islice(cameras, MAX_CAMERAS+1))
    if not 1 <= len(cameras) <= MAX_CAMERAS:
        raise ValueError("Supply 1–16 explicit shared orthographic cameras")
    if 3 * width * height * len(cameras) > MAX_PIXEL_VISITS:
        raise ValueError("Three-scene pixel budget exceeded; no views silently dropped")
    actual = to_cameras(cameras, width, height)
    if len({c.name.casefold() for c in actual}) != len(actual):
        raise ValueError("Supply unique camera names")
    return actual


def compare_alternatives(surface, before, after, *, meshes, textures, bindings=None,
                         cameras, width, height, depth_tolerance_cm=45., normal_tolerance_deg=28.,
                         expected_before=None, expected_after=None):
    """Compare saved native pairs using one full-scene reference and shared cameras.

    Surface is the loaded SurfaceScene (see appearance_source.load_surface_scene).
    Before/after are paths to saved .pugc maps with their verified companions.
    Cameras are the existing editor orthographic pose records or renderer Cameras.
    The result separates geometry and coverage from unlit color on the same pixels.
    """
    actual = _validate(cameras, width, height, depth_tolerance_cm, normal_tolerance_deg)
    if len(surface.triangles) > MAX_TRIANGLES_PER_SCENE:
        raise ValueError("Reference triangle budget exceeded; no subset compared")
    ref = from_surface(surface)
    old = from_native_map(before, meshes=meshes, textures=textures, bindings=bindings,
                          expected_pair=expected_before)
    new = from_native_map(after, meshes=meshes, textures=textures, bindings=bindings,
                          expected_pair=expected_after)
    triangles = [sum(len(batch.positions_cm) for batch in s.batches) for s in (ref, old, new)]
    if max(triangles) > MAX_TRIANGLES_PER_SCENE or sum(triangles)*len(actual) > MAX_TRIANGLE_VISITS:
        raise ValueError("Three-scene triangle budget exceeded; no subset compared")

    ids = [{**s.identity, "triangles": n} for s, n in zip((ref, old, new), triangles, strict=True)]
    # Preserve provenance without repeating the whole source surface/material inventory.
    ids[0].pop("surface_evidence", None)
    report = {
        "schema": "pugc-appearance-tradeoff/1",
        "reference_identity": ids[0], "before_identity": ids[1], "after_identity": ids[2],
        "conditions": {
            "resolution": [width, height],
            "camera_source": "explicit_shared_camera_list",
            "align_depth_cm": float(depth_tolerance_cm), "align_normal_deg": float(normal_tolerance_deg),
            "min_common_px": MIN_COMMON_PIXELS, "min_common_fraction": MIN_COMMON_FRACTION,
            "common_fraction_denominator": "union of front candidates across reference, before and after",
            "require_all_three_completely_framed": True,
            "oklab_distance_tie_tolerance": TIE_OKLAB,
            "scope": "same fully supported unlit base-color pixels; each native front matches reference depth and normal",
            "limits": [
                "Missing, hidden, and unresolved front surfaces are not assigned color errors.",
                "Geometry and coverage are separate from color; no overall grade or PUBG PBR/client proof.",
                "Pixels and camera views are related observations, not independent samples.",
            ],
        },
        "views": {},
    }
    min_dot = float(np.cos(np.deg2rad(normal_tolerance_deg)) - 1e-7)
    samplers = {}
    for camera in actual:
        frames = [raster(s, camera, width, height, samplers=samplers) for s in (ref, old, new)]
        row = _view(*frames, depth_tolerance_cm, min_dot)
        row["camera"] = camera.json(width, height)
        report["views"][camera.name] = row
        del frames
    rows = list(report["views"].values())
    report["summary"] = {
        "views_total": len(rows),
        "views_with_paired_color": sum(row["color"] is not None for row in rows),
    }
    return report
