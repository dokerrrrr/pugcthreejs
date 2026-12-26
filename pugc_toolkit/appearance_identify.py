"""Restricted stock-origin retrieval using retained triangle/corner correspondence.

No nearest-shape ranking, importer, dynamic shader reconstruction or map writes.
This deliberately abstains on regrouped, reordered or remeshed input that cannot
be registered with the complete native prop in the same triangle order.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from functools import lru_cache
from itertools import permutations
import json
import math

import numpy as np

from .appearance_palette import NativeAppearance
from .appearance_source_models import SurfaceTexture
from .mesh_library import MeshLibrary
from .resources import CATALOG, PROFILE, file_sha256

MAX_ROLES = 32
MAX_REQUESTED_IDS = 128
MAX_ROLE_TRIANGLES = 20_000
MAX_SCENE_TRIANGLES = 250_000
MAX_COMPARISON_TRIANGLES = 1_500_000  # before the six fixed corner permutations
MAX_POSES = 24
COLOR_SAMPLES = 512
COLOR_MATCH_MAE = 0.02
COLOR_TIE_MARGIN = 0.01
DEFAULT_VERTEX_TOLERANCE_CM = 0.02
_PERMUTATIONS = tuple(permutations(range(3)))


def _tolerance(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 < value <= 0.1):
        raise ValueError("Use a positive finite max vertex error of at most 0.1 cm.")
    return float(value)


def _quaternion(rotation):
    """Canonical XYZW for a proper 3x3 rotation, including 180-degree cases."""
    r = rotation
    trace = float(np.trace(r))
    if trace > 0:
        s = 2 * math.sqrt(trace + 1)
        q = [(r[2, 1] - r[1, 2]) / s, (r[0, 2] - r[2, 0]) / s,
             (r[1, 0] - r[0, 1]) / s, s / 4]
    else:
        i = int(np.argmax(np.diag(r)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = 2 * math.sqrt(1 + r[i, i] - r[j, j] - r[k, k])
        q = [0.] * 4
        q[i], q[j], q[k], q[3] = s / 4, (r[j, i] + r[i, j]) / s, (r[k, i] + r[i, k]) / s, (r[k, j] - r[j, k]) / s
    q = np.asarray(q) / np.linalg.norm(q)
    # Positive w normally; first significant XYZ component resolves exact 180°.
    sign = next(x for x in q[[3, 0, 1, 2]] if abs(x) > 1e-12)
    return (-q if sign < 0 else q).tolist()


def match_ordered_geometry(reference_cm, native_cm, *, max_vertex_error_cm=DEFAULT_VERTEX_TOLERANCE_CM):
    """Fit positive local XYZ scale, proper rotation and position to ordered corners.

    Both arrays are (triangle_count, 3 corners, 3 XYZ) in the same game-space
    basis and in centimeters. One global corner permutation is allowed for a
    different exporter winding; triangle order itself is not searched. Planar
    source geometry cannot identify a complete transform and returns no pose.
    """
    tol = _tolerance(max_vertex_error_cm)
    ref, native = (np.asarray(a, dtype=float) for a in (reference_cm, native_cm))
    if (ref.ndim != 3 or native.ndim != 3 or ref.shape[1:] != (3, 3)
            or native.shape[1:] != (3, 3)):
        raise ValueError("Expected arrays of triangle corners in XYZ cm.")
    if (not len(ref) or ref.shape != native.shape or len(ref) > MAX_ROLE_TRIANGLES
            or not np.isfinite(ref).all() or not np.isfinite(native).all()
            or np.max(np.abs(ref)) > 1e9 or np.max(np.abs(native)) > 1e9):
        return []
    source_mean = native.reshape(-1, 3).mean(axis=0)
    ref = ref.reshape(-1, 3)
    target_mean = ref.mean(axis=0)
    target = ref - target_mean
    matches = []
    for perm in _PERMUTATIONS:
        native_rows = native[:, perm, :].reshape(-1, 3)
        rows = native_rows - source_mean
        a, _residual, rank, singular = np.linalg.lstsq(rows, target, rcond=1e-9)
        if rank != 3 or singular[-1] < 1e-6:
            return []
        s = np.linalg.norm(a, axis=1)
        if not np.isfinite(s).all() or np.any((s < 1e-5) | (s > 1e4)):
            continue
        r = (a / s[:, None]).T
        if np.linalg.det(r) < 0.999 or np.max(np.abs(r.T @ r - np.eye(3))) > 2e-4:
            continue
        u, _, vh = np.linalg.svd(r)
        r = u @ vh
        if np.linalg.det(r) <= 0:
            continue
        a = (r * s).T
        p = target_mean - source_mean @ a
        distances = np.linalg.norm(rows @ a - target, axis=1)
        max_error = float(distances.max())
        if max_error <= tol:
            matches.append({"position_cm": p.tolist(), "rotation_xyzw": _quaternion(r),
                            "scale_xyz": s.tolist(), "max_vertex_error_cm": max_error,
                            "rms_vertex_error_cm": float(np.sqrt(np.mean(distances ** 2))),
                            "stock_corner_order": list(perm)})
    return matches


def _reference_samples(scene, triangles, indices, barycentrics):
    rows = np.full((len(indices), 3), np.nan)
    for j, (i, w) in enumerate(zip(indices, barycentrics, strict=True)):
        tri = triangles[i]
        mat = scene.materials.get(tri.material_id)
        if mat is not None and mat.alpha_mode == "OPAQUE":
            color = scene.sample_base_color_linear(tri, w)
            if color is not None:
                rows[j] = color[:3]
    return rows


def _unknown_color(reason):
    return {"status": "unknown", "reason": reason, "supported_samples": 0,
            "attempted_samples": COLOR_SAMPLES, "support_fraction": 0., "linear_rgb_mae": None}


def _measure_color(ref, native, indices, barycentrics, corner_order):
    uv, sections, textures = native
    stock_rows = np.full_like(ref, np.nan)
    for j, (i, w) in enumerate(zip(indices, barycentrics, strict=True)):
        s = int(sections[i])
        sr_uv = w @ uv[i, corner_order, :]
        if s >= 0 and textures[s] is not None and np.isfinite(sr_uv).all():
            stock_rows[j] = textures[s].sample_linear(sr_uv)[:3]
    supported = np.isfinite(ref).all(axis=1) & np.isfinite(stock_rows).all(axis=1)
    count = int(supported.sum())
    if count == 0:
        return _unknown_color("no_common_opaque_base_color_samples")
    mae = float(np.abs(stock_rows[supported] - ref[supported]).mean())
    status = ("partial" if count < len(ref) else
              "consistent" if mae <= COLOR_MATCH_MAE else "different")
    return {"status": status, "reason": None, "supported_samples": count,
            "attempted_samples": len(ref), "support_fraction": count / len(ref), "linear_rgb_mae": mae}


def _select(candidates):
    if len(candidates) == 1:
        return "matched", candidates[0], "unique_ordered_geometry_pose"
    if not candidates:
        return "no_match", None, "no_complete_ordered_proper_pose"
    if len(candidates) > MAX_POSES:
        return "ambiguous", None, "too_many_geometry_poses"
    # Never reward a candidate for having unmeasurable regions, and compare all
    # ties on the identical opaque sample set, not on separate favorable subsets.
    if not all(x["material"]["support_fraction"] == 1 for x in candidates):
        return "ambiguous", None, "not_all_geometry_ties_have_full_common_color_support"
    by_color = sorted(candidates, key=lambda x: x["material"]["linear_rgb_mae"])
    best, second = (x["material"]["linear_rgb_mae"] for x in by_color[:2])
    if best <= COLOR_MATCH_MAE and second - best >= COLOR_TIE_MARGIN:
        return "matched", by_color[0], "ordered_geometry_tie_resolved_by_sampled_color"
    return "ambiguous", None, "no_unique_color_consistent_geometry_pose"


def _role_keys(grouped, role_keys):
    keys = list(role_keys or [])
    if len(keys)!=1:raise ValueError("Choose exactly one source group to inspect; whole-scene stock recovery is not an authoring path.")
    if (not 1 <= len(keys) <= MAX_ROLES or
            any(not isinstance(key, str) or not 1 <= len(key) <= 128 for key in keys) or
            len(set(keys)) != len(keys)):
        raise ValueError(f"Select 1–{MAX_ROLES} distinct reference role keys.")
    missing = [key for key in keys if key not in grouped]
    if missing:
        raise ValueError("Unknown reference role: " + repr(missing[0]))
    return keys


def _candidate_ids(lib, requested):
    profile = json.loads(PROFILE.read_bytes())["objects"]
    ordinary = {i for i in lib.ids if profile.get(str(i), {}).get("type") == "Prop"}
    if requested is None:
        return sorted(ordinary)
    ids = list(requested)
    if (not 1 <= len(ids) <= MAX_REQUESTED_IDS or any(type(i) is not int or i < 1 for i in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError(f"Use 1–{MAX_REQUESTED_IDS} distinct positive native prop IDs.")
    unavailable = sorted(set(ids) - ordinary)
    if unavailable:
        raise ValueError(f"Native ID {unavailable[0]} is not an ordinary prop with an archived mesh.")
    return sorted(ids)


def identify_stock_scene(scene, *, meshes, textures=None, role_keys=None, candidate_ids=None,
                         max_vertex_error_cm=DEFAULT_VERTEX_TOLERANCE_CM):
    """Identify complete ordered stock props against a pre-aligned SurfaceScene.

    Load the source with split=False to keep original groups intact. Uses the
    canonical local mesh ZIP and, if supplied, canonical stock texture ZIP.
    Returns independent geometry and sampled base-color evidence. Blank/foreign
    appearance never resolves identical geometry candidates. Does not publish,
    infer a new global transform, find substitutes, or validate client physics.
    """
    tol = _tolerance(max_vertex_error_cm)
    if len(scene.triangles) > MAX_SCENE_TRIANGLES:
        raise ValueError(f"Normalized scene exceeds {MAX_SCENE_TRIANGLES:,} triangles.")
    groups = defaultdict(list)
    for tri in scene.triangles:
        groups[tri.role_key].append(tri)
    keys = _role_keys(groups, role_keys)
    stock_counts = json.loads((CATALOG / "pack_contents.json").read_bytes())
    pin_message = "Use the canonical local mesh ZIP and, when supplied, canonical stock texture ZIP."
    # Reject a wrong pack before parsing its ZIP metadata, and compare
    # the exact opened file identities below as a second independent check.
    if (file_sha256(meshes) != stock_counts["models_zip_sha256"] or
            textures is not None and file_sha256(textures) != stock_counts["textures_zip_sha256"]):
        raise ValueError(pin_message)
    with ExitStack() as stack:
        if textures is None:
            lib = stack.enter_context(MeshLibrary(meshes))
            mesh_digest = stack.enter_context(lib.archive_snapshot())
            texture_digest = None
            n = None
        else:
            n = stack.enter_context(NativeAppearance(meshes, textures))
            lib = n.library
            mesh_digest, texture_digest = n.identity["mesh_sha256"], n.identity["texture_sha256"]
        if (mesh_digest != stock_counts["models_zip_sha256"]
                or texture_digest is not None and texture_digest != stock_counts["textures_zip_sha256"]):
            raise ValueError(pin_message)

        ids = _candidate_ids(lib, candidate_ids)
        counts = {len(groups[key]) for key in keys if len(groups[key]) <= MAX_ROLE_TRIANGLES}
        buckets = defaultdict(list)
        for oid in ids:
            count = lib.metadata(oid)["triangleCount"]
            if count in counts:
                buckets[count].append(oid)
        planned = sum(len(groups[key]) * len(buckets.get(len(groups[key]), ())) for key in keys)
        if planned > MAX_COMPARISON_TRIANGLES:
            raise ValueError(f"Ordered search exceeds its {MAX_COMPARISON_TRIANGLES:,} triangle-comparison budget. "
                             "Select fewer reference roles or specify a smaller stock ID set.")

        @lru_cache(maxsize=2)
        def color_data(oid):
            geo = lib.geometry(oid)
            lookup = n.materials(oid)
            flags = np.full(len(geo.triangles), -1, dtype=np.int32)
            mats = []
            for slot, section in enumerate(geo.sections):
                row = lookup[section.material]
                mats.append(SurfaceTexture(row.texture, "", "", "") if
                            row.status == "textured" and row.alpha_mode == "opaque" else None)
                sl = slice(section.first_triangle, section.first_triangle + section.triangle_count)
                # A conflicting native section assignment is never trusted.
                flags[sl] = np.where(flags[sl] == -1, slot, -2)
            return n.uv_for_geometry(geo), flags, mats

        results = {}
        for key in keys:
            triangles = groups[key]
            count = len(triangles)
            if count > MAX_ROLE_TRIANGLES:
                results[key] = {"status": "unsupported", "reason": "role_triangle_cap",
                                "triangles": count, "geometry_match_count": 0,
                                "selected": None, "candidates": []}
                continue
            ref = np.asarray([tri.vertices_cm for tri in triangles])
            candidates = []
            ranked_ids = buckets.get(count, ())
            for oid in ranked_ids:
                g = lib.geometry(oid)
                a = g.vertices[g.triangles].astype(float) * 100
                for pose in match_ordered_geometry(ref, a, max_vertex_error_cm=tol):
                    candidates.append({"object_id": oid, **{k:v for k,v in pose.items() if k not in ("position_cm","rotation_xyzw","scale_xyz")}})
            # If even geometry is ambiguous beyond the output cap, do not use a
            # truncated candidate list to manufacture a material-based winner.
            if candidates and len(candidates) <= MAX_POSES and n is not None:
                area = np.linalg.norm(np.cross(ref[:, 1] - ref[:, 0], ref[:, 2] - ref[:, 0]), axis=1)
                if not np.isfinite(area).all() or not area.sum() > 0:
                    for row in candidates:
                        row["material"] = _unknown_color("no_non_degenerate_surface_samples")
                else:
                    rng = np.random.default_rng(38)
                    idx = rng.choice(count, size=COLOR_SAMPLES, p=area / area.sum())
                    bary = rng.dirichlet([1., 1., 1.], COLOR_SAMPLES)
                    rgb = _reference_samples(scene, triangles, idx, bary)
                    for row in candidates:
                        row["material"] = _measure_color(rgb, color_data(row["object_id"]), idx, bary,
                                                         row["stock_corner_order"])
            else:
                why = "too_many_geometry_poses" if len(candidates) > MAX_POSES else "stock_textures_not_supplied"
                for row in candidates[:MAX_POSES]:
                    row["material"] = _unknown_color(why)
            status, selected, reason = _select(candidates)
            results[key] = {"status": status, "reason": reason, "triangles": count,
                            "distinct_equal_count_stock_ids": len(ranked_ids),
                            "geometry_match_count": len(candidates), "selected": selected,
                            "candidates": candidates[:MAX_POSES]}
        color_data.cache_clear()
    return {"schema": "pugc.appearance.identify-evidence/2",
            "scope": "Complete ordered stock-origin prop rematch; not general shape search.",
            "geometry_sha256": scene.geometry_sha256,
            "mesh_sha256": mesh_digest, "texture_sha256": texture_digest,
            "stock_ids_considered": len(ids), "planned_candidate_triangle_count": planned,
            "max_vertex_error_cm": tol, "color_samples_per_pose": COLOR_SAMPLES,
            "color_match_linear_mae": COLOR_MATCH_MAE, "color_tie_margin_linear_mae": COLOR_TIE_MARGIN,
            "roles": results}
