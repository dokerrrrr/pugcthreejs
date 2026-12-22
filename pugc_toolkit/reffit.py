"""Rank native Props against a reference part without editing a map."""
from functools import lru_cache
import json
from math import cos, radians, sin
import os
from pathlib import Path
import re

import numpy as np
from PIL import Image, ImageDraw

from .catalog_assets import ALIASES, SEMANTIC_TERMS, _tokens
from .mesh_bounds_cache import mesh_summaries
from .mesh_library import MeshLibrary
from .resources import PROFILE
from .ugc_validation import building_access, finite

_GRID = 49
_VIEWS = ((0, 1), (0, 2), (1, 2))
# In each upright pose: reference-local axes as (native axis, sign).
_TURNS = (
    ((0, 1), (1, 1), (2, 1)), ((1, -1), (0, 1), (2, 1)),
    ((0, -1), (1, -1), (2, 1)), ((1, 1), (0, -1), (2, 1)),
)
_HOUSES = {"SmallHouse", "MediumHouse", "LargeHouse"}
_ROLES = {
    "house": "house building warehouse apartment garage shed hut",
    "wall": "wall walls стена стены", "fence": "fence fences rail railing забор",
    "floor": "floor floors deck flooring пол", "roof": "roof roofing крыша",
    "ramp": "ramp incline пандус", "stair": "stair stairs staircase steps лестница",
    "beam": "beam lintel балка", "column": "column pillar post колонна столб опора",
    "door": "door doorway gate дверь ворота", "window": "window окно",
    "arch": "arch archway арка", "bridge": "bridge мост",
    "road": "road sidewalk street дорога", "pier": "pier dock jetty wooddeck fishdeck пирс причал",
    "container": "container контейнер", "tree": "tree foliage дерево",
    "bench": "bench benches seat скамейка скамья",
    "rock": "rock rocks boulder камень",
}
_MATERIALS = {
    "wood": "wood wooden timber plywood дерево древесина деревянный",
    "metal": "metal metallic steel iron металл сталь металлический",
    "concrete": "concrete cement бетон цемент бетонный",
    "stone": "stone rock marble камень каменный",
    "brick": "brick brickwork кирпич кирпичный", "glass": "glass glazing стекло",
    "plastic": "plastic пластик", "fabric": "fabric cloth carpet ткань",
    "asphalt": "asphalt tarmac асфальт",
}
_ROLES = {k: set(v.split()) for k, v in _ROLES.items()}
_MATERIALS = {k: set(v.split()) for k, v in _MATERIALS.items()}


@lru_cache(maxsize=1)
def _profile():
    return json.loads(PROFILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=3)
def _index(_key):
    # Cache only summaries and three tiny masks per mesh, not triangle soup.
    return {}, {}


def _stamp(library):
    stat = os.fstat(library._z.fp.fileno())
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _labels(words, groups):
    return {key for key, names in groups.items() if words & names}


def _profile_words(meta):
    # "_ModHouse" is also a suffix on decorative pieces.
    name = re.sub(r"_mod_?house$", "", meta.get("name", ""), flags=re.IGNORECASE)
    words = _tokens(name)
    return (set(words) | {a + b for a, b in zip(words, words[1:])}
            | set(_tokens(meta.get("category") or "")))


def _yaw(angle):
    return (angle + 180) % 360 - 180


def _rotation(angle):
    c, s = cos(radians(angle)), sin(radians(angle))
    return np.array(((c, -s, 0.), (s, c, 0.), (0., 0., 1.)))


def _masks(points, faces, low, size):
    # Rasterize actual triangle projections, never their hull or box.
    unit = np.divide(points - low, size, out=np.full_like(points, .5), where=size > 1e-8)
    pixels = np.rint(unit.clip(0, 1) * (_GRID - 1)).astype(np.int16)
    result = []
    for axes in _VIEWS:
        image = Image.new("1", (_GRID, _GRID))
        draw = ImageDraw.Draw(image)
        projected = pixels[:, axes]
        for start in range(0, len(faces), 8192):
            for a, b, c in projected[faces[start:start + 8192]].tolist():
                draw.polygon((tuple(a), tuple(b), tuple(c)), fill=1)
        result.append(np.array(image, dtype=bool))
    return tuple(result)


def _reference(ref, part_id):
    parts = ref.get("parts") if isinstance(ref, dict) else None
    if not isinstance(part_id, str) or not part_id or not isinstance(parts, list):
        raise ValueError("A nonempty reference part ID and an array of parts are required.")
    found = [part for part in parts if isinstance(part, dict) and part.get("id") == part_id]
    if len(found) != 1:
        raise ValueError(f"Reference must contain exactly one part {part_id!r}.")
    part = found[0]
    try:
        points = np.asarray(part["vertices_cm"], dtype=np.float64)
        faces = np.asarray(part["faces"])
        yaw = part["obb"]["yaw_deg"]
        name, material = part["name"], part["material"]
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{part_id}: expected vertices_cm, triangle faces, obb.yaw_deg, name and material.") from exc
    if (points.ndim != 2 or points.shape[1:] != (3,) or len(points) < 3
            or not np.isfinite(points).all() or faces.ndim != 2 or faces.shape[1:] != (3,)
            or not len(faces) or faces.dtype.kind not in "iu" or faces.min() < 0
            or faces.max() >= len(points) or not finite(yaw)
            or not isinstance(name, str) or not isinstance(material, str)):
        raise ValueError(f"{part_id}: invalid finite triangle geometry, yaw, name or material.")
    yaw = _yaw(yaw)
    rotation = _rotation(yaw)
    # Recompute the full mesh envelope in the supplied OBB orientation.
    used, remapped = np.unique(faces, return_inverse=True)
    points = points[used]
    local = (points - points[0]) @ rotation
    low, high = local.min(0), local.max(0)
    axes = high - low
    triangles = local[remapped.reshape(-1, 3)]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    if not np.isfinite(normals).all() or not (np.abs(normals) > 1e-8).any():
        raise ValueError(f"{part_id}: no nondegenerate reference triangles.")
    return {
        "center": points[0] + ((low + high) / 2) @ rotation.T,
        "size": axes, "yaw": yaw, "masks": _masks(local, remapped.reshape(-1, 3), low, axes),
        "material": material, "material_hints": _labels(set(_tokens(material)), _MATERIALS),
        "roles": _labels(set(_tokens(name)), _ROLES),
    }


def _ids(value):
    if value is None:
        return None
    if isinstance(value, (str, bytes)):
        raise ValueError("object_ids must be an iterable of positive integer IDs.")
    try:
        entries = set(value)
    except TypeError as exc:
        raise ValueError("object_ids must be an iterable of positive integer IDs.") from exc
    if any(type(oid) is not int or oid < 1 for oid in entries):
        raise ValueError("object_ids must be an iterable of positive integer IDs.")
    return entries


def _query(query):
    if query is None:
        return [], set()
    if not isinstance(query, str) or len(query) > 160:
        raise ValueError("query must be at most 160 characters.")
    words = {ALIASES.get(token, token) for token in _tokens(query)}
    material = {word for word in words if _labels({word}, _MATERIALS) and not _labels({word}, _ROLES)}
    if query.strip() and not words:
        raise ValueError("query must contain words or an object ID.")
    return sorted(words - material), _labels(material, _MATERIALS)


def _query_match(terms, words, oid):
    for word in terms:
        synonyms = set().union(*(_ROLES[key] for key in _labels({word}, _ROLES)))
        if not (word in words or (word.isdecimal() and word.lstrip("0") == str(oid))
                or words & (synonyms | SEMANTIC_TERMS.get(word, set()))):
            return False
    return True


def _house_lock(meta):
    return meta["category"] in _HOUSES or building_access(meta) != "not_building"


def _scales(size, target, locked, profile, swap):
    native = (1., 1., 1.)
    yield native
    if locked:
        return
    valid = (size >= 15.) & (target >= 15.)
    if not valid.any():
        return
    raw = np.divide(target, size, out=np.ones(3), where=valid)
    lower, upper = max(.82, profile["scale_min"]), 1.22
    decimals = profile["scale_decimal_places"]
    uniform = round(float(np.clip(np.exp(np.log(raw[valid]).mean()), lower, upper)), decimals)
    if uniform != 1:
        yield (uniform,) * 3
    refined = np.where(valid, np.clip(raw, max(lower, uniform / 1.075),
                                     min(upper, uniform * 1.075)), uniform)
    if swap:
        refined = refined[[1, 0, 2]]
    refined = tuple(round(float(x), decimals) for x in refined)
    if refined != native and refined != (uniform,) * 3:
        yield refined


def _poses(native_size, target, locked, profile):
    for turn, mapping in enumerate(_TURNS):
        axes = [axis for axis, _ in mapping]
        size = native_size[axes]
        for scale in _scales(size, target, locked, profile, turn % 2):
            placed = size * np.asarray(scale)[axes]
            # Small thickness mismatches on flat references should not
            # overwhelm the other axes; thick fill still costs heavily.
            errors = abs(placed - target) / np.maximum(target, 20.)
            rms = float(np.sqrt(np.mean(errors ** 2)))
            yield turn, scale, placed, rms, float(np.max(abs(np.log(scale))))


def _oriented(masks, turn, axes):
    mapping = _TURNS[turn]
    (u, sign_u), (v, sign_v) = (mapping[ax] for ax in axes)
    mask = masks[_VIEWS.index((u, v))] if u < v else masks[_VIEWS.index((v, u))].T
    return mask[::sign_v, ::sign_u]


def _resample(mask, extent, canvas):
    # Both parts share a physical canvas: a smaller prop doesn't win by
    # occupying all of its own independently normalized bounding box.
    cm = np.linspace(-.5, .5, _GRID)[:, None] * canvas[None, :]
    inside = abs(cm) <= extent / 2 + canvas / (2 * (_GRID - 1)) + 1e-8
    unit = np.divide(cm, extent, out=np.zeros_like(cm), where=extent > 1e-8)
    indices = np.rint((unit + .5) * (_GRID - 1)).clip(0, _GRID - 1).astype(int)
    iu, iv = indices.T
    valid_u, valid_v = inside.T
    return mask[np.ix_(iv, iu)] & valid_u[None, :] & valid_v[:, None]


def _gaps(shape):
    spans = [np.maximum.accumulate(shape, axis=axis) &
             np.flip(np.maximum.accumulate(np.flip(shape, axis=axis), axis=axis), axis=axis)
             for axis in (0, 1)]
    gaps = (spans[0] | spans[1]) & ~shape
    pad = np.pad(gaps, 1, constant_values=False)
    # Ignore one-pixel cracks (raster resolution, not a metric clearance).
    return gaps & pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:]


def _shape(ref, masks, turn, placed):
    views = {}
    gap_risk = 0.
    for axes, source, name in zip(_VIEWS, ref["masks"], ("xy", "xz", "yz"), strict=True):
        size, target = placed[list(axes)], ref["size"][list(axes)]
        canvas = np.maximum(4., np.maximum(size, target))
        a = _resample(source, target, canvas)
        b = _resample(_oriented(masks, turn, axes), size, canvas)
        both, union = (a & b).sum(), (a | b).sum()
        a_count, b_count = int(a.sum()), int(b.sum())
        gaps = _gaps(a)
        gap_count, blocked = int(gaps.sum()), int((gaps & b).sum())
        if gap_count >= max(12, .025 * a_count):
            gap_risk = max(gap_risk, blocked / gap_count)
        views[name] = {
            "intersection_over_union": float(both / max(1, union)),
            "reference_coverage": float(both / max(1, a_count)),
            "candidate_spill": float((b_count - both) / max(1, b_count)),
            "projected_gap_pixels": gap_count, "candidate_gap_pixels": blocked,
        }
    ious = [row["intersection_over_union"] for row in views.values()]
    return float(np.mean(ious)), min(ious), gap_risk, views


def _card(ref, part_id, row, masks, profile):
    _, oid, meta, low, size, material, slots, role_loss, material_loss = row
    locked = _house_lock(meta)
    poses = []
    for turn, scale, placed, dim_loss, deformation in _poses(size, ref["size"], locked, profile):
        mean_iou, worst_iou, gap, views = _shape(ref, masks, turn, placed)
        score = (.42 * dim_loss + .52 * (.7 * (1 - mean_iou) + .3 * (1 - worst_iou))
                 + .35 * gap + .12 * deformation)
        poses.append((score, deformation, turn, scale, placed, dim_loss, gap, mean_iou, worst_iou, views))
    geometry, _, turn, scale, placed, dim_loss, gap, mean_iou, worst_iou, views = min(
        poses, key=lambda pose: pose[:4])
    yaw = _yaw(ref["yaw"] + 90 * turn)
    native_center = low + size / 2
    pivot = ref["center"] - (native_center * scale) @ _rotation(yaw).T
    alternative_yaws = sorted({_yaw(ref["yaw"] + 90 * p[2]) for p in poses
                               if p[2] != turn and p[0] - geometry <= .015})
    error = placed - ref["size"]
    relative_max = max(abs(error) / np.maximum(ref["size"], 20.))
    if mean_iou >= .90 and worst_iou >= .83 and relative_max <= .12 and gap <= .12:
        confidence = "high"
    elif mean_iou >= .72 and worst_iou >= .60 and relative_max <= .32 and gap < .35:
        confidence = "medium"
    else:
        confidence = "low"
    notes = []
    if gap >= .35:
        notes.append("Native mesh fills significant projected gap space; do not place as a drop-in fit.")
    if confidence == "low":
        notes.append("Poor geometric fit; consider a different part split or native composition.")
    if any(x != 1 for x in scale):
        notes.append("Non-house prop is scaled; confirm proportions, contact and collision.")
    if locked:
        notes.append("Building kept at native scale; entrances and interior routes are unverified.")
    if alternative_yaws:
        notes.append("Other upright turns score similarly; verify facing in preview.")
    if ref["material_hints"] and not (ref["material_hints"] & material):
        notes.append("Reference material has no matching native slot/name hint.")

    def rounded(values):
        return [round(float(x), 6) for x in values]

    return {
        "objectId": oid, "name": meta["name"], "category": meta["category"], "weight": meta["weight"],
        "score": round(geometry + .075 * role_loss + .035 * material_loss, 6),
        "score_components": {"geometry_loss": round(geometry, 6),
                             "role_loss": .075 * role_loss, "material_hint_loss": .035 * material_loss},
        "confidence": confidence, "recommendation": "manual_only" if confidence == "low" else "review_fit",
        "building_access": building_access(meta), "native_scale_locked": locked,
        "materials": {"reference": ref["material"], "reference_hints": sorted(ref["material_hints"]),
                      "native_slots": slots, "native_name_hints": sorted(material),
                      "matched_hints": sorted(ref["material_hints"] & material),
                      "evidence": "name_only; textures and appearance unverified"},
        "fit": {"native_size_cm": rounded(size), "native_center_from_pivot_cm": rounded(native_center),
                "target_center_cm": rounded(ref["center"]), "target_size_cm": rounded(ref["size"]),
                "placed_size_reference_axes_cm": rounded(placed), "size_error_cm": rounded(error),
                "bottom_delta_cm": round(float(-error[2] / 2), 6), "relative_size_rms": round(dim_loss, 6),
                "native_scale": all(x == 1 for x in scale), "reference_relative_turn_deg": 90 * turn,
                "other_near_tie_yaws_deg": alternative_yaws, "mean_projection_iou": round(mean_iou, 6),
                "worst_projection_iou": round(worst_iou, 6), "projected_gap_block_risk": round(gap, 6),
                "projections": views},
        "compose_add": {"op": "add", "id": part_id, "fields": {
            "objectId": oid, "assembly": "reference-remake", "at_cm": rounded(pivot), "yaw_deg": yaw,
            "scale": list(scale)}},
        "notes": notes,
    }


def _suggest(ref, part_id, library, *, query, object_ids, limit):
    if library.coordinate_basis != "game":
        raise ValueError("Fit requires a MeshLibrary in its native game XYZ basis.")
    target = _reference(ref, part_id)
    terms, material_terms = _query(query)
    profile = _profile()
    metas = profile["objects"]
    missing, selected = {}, []
    for oid in sorted(library.ids if object_ids is None else object_ids):
        meta = metas.get(str(oid))
        if not meta or meta["type"] != "Prop" or not finite(meta.get("weight")) or meta["weight"] <= 0:
            reason = "not_a_priced_native_prop"
        elif oid not in library.ids:
            reason = "mesh_missing"
        else:
            words = _profile_words(meta)
            if _query_match(terms, words, oid):
                selected.append((oid, meta, words))
                continue
            reason = "query_mismatch"
        if object_ids is not None:
            missing[str(oid)] = reason
    stamp = _stamp(library)
    summaries, silhouettes = _index(stamp)
    todo = [oid for oid, _, _ in selected if oid not in summaries]
    if todo:
        summaries.update(mesh_summaries(library, todo))
    pool = []
    for oid, meta, words in selected:
        summary = summaries[oid]
        low, high = np.asarray([summary["bounds_min"], summary["bounds_max"]], dtype=float) * 100
        size = high - low
        if np.count_nonzero(size > 1e-8) < 2:
            missing[str(oid)] = "degenerate_mesh_bounds"
            continue
        slots = summary["materials"]
        material = _labels(words | {word for name in slots for word in _tokens(name)}, _MATERIALS)
        if not material_terms.issubset(material):
            if object_ids is not None:
                missing[str(oid)] = "no_requested_material_name_hint"
            continue
        role_loss = int(bool(target["roles"] and not (target["roles"] & _labels(words, _ROLES))))
        material_loss = int(bool(target["material_hints"] and not (target["material_hints"] & material)))
        prescore = min(.42 * loss + .12 * deform for _, _, _, loss, deform in
                       _poses(size, target["size"], _house_lock(meta), profile))
        prescore += .075 * role_loss + .035 * material_loss
        pool.append((prescore, oid, meta, low, size, material, slots, role_loss, material_loss))
    pool.sort(key=lambda row: (row[0], row[1]))
    measurable = pool[:max(28, min(60, 3 * limit))]
    cards = []
    for row in measurable:
        _, oid, _, low, size, *_ = row
        if oid not in silhouettes:
            mesh = library.geometry(oid)
            silhouettes[oid] = _masks(mesh.vertices.astype(np.float64) * 100, mesh.triangles, low, size)
        cards.append(_card(target, part_id, row, silhouettes[oid], profile))
    cards.sort(key=lambda card: (card["recommendation"] == "manual_only", card["score"], card["objectId"]))
    if _stamp(library) != stamp:
        raise ValueError("The native mesh ZIP changed during fitting. Retry with a stable local archive.")
    return {
        "part_id": part_id, "profile_id": profile["id"], "profile_revision": profile["revision"],
        "status": ("review_candidates" if cards and cards[0]["recommendation"] == "review_fit"
                   else "manual_only" if cards else "no_candidates"),
        "query": query, "excluded_object_ids": missing,
        "eligible_mesh_count": len(pool), "measured_fit_count": len(measurable),
        "measurement": ("complete-mesh bounds; three deterministic 49px triangle projections; "
                        "four upright turns; not a texture, solid-intersection, or traversability test"),
        "budget_scope": "Native weight per candidate only; compose checks whole-map budgets.",
        "candidates": cards[:limit],
    }


def suggest(ref, part_id, meshes, *, query=None, object_ids=None, limit=4):
    """Measure candidates from a ZIP path or an already-open game MeshLibrary."""
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("limit must be an integer from 1 through 20.")
    options = {"query": query, "object_ids": _ids(object_ids), "limit": limit}
    if isinstance(meshes, MeshLibrary):
        return _suggest(ref, part_id, meshes, **options)
    with MeshLibrary(Path(meshes)) as library:
        return _suggest(ref, part_id, library, **options)
