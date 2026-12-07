"""Search whole catalog entries and report the evidence behind each asset card."""
from math import hypot, isfinite, sqrt
import re

from .ugc_validation import enterable_building

ALIASES = {
    "стена": "wall", "стены": "wall", "walls": "wall",
    "дом": "house", "здание": "house", "houses": "house",
    "скамья": "bench", "скамейка": "bench", "benches": "bench",
    "лестница": "stair", "stairs": "stair",
    "пол": "floor", "забор": "fence", "дверь": "door", "башня": "tower",
}

# Each row gives the signed source axes in game XYZ order and the matching
# game quaternion. Prefer the native pose, then a turn that keeps Z up.
_QUARTER_TURN_COMPONENT = sqrt(.5)
_SHAPE_ROTATIONS = (
    ((1, 2, 3), (0, 0, 0, 1)),
    ((-2, 1, 3), (0, 0, _QUARTER_TURN_COMPONENT, _QUARTER_TURN_COMPONENT)),
    ((1, -3, 2), (_QUARTER_TURN_COMPONENT, 0, 0, _QUARTER_TURN_COMPONENT)),
    ((3, 2, -1), (0, _QUARTER_TURN_COMPONENT, 0, _QUARTER_TURN_COMPONENT)),
    ((3, 1, 2), (.5, .5, .5, .5)),
    ((2, 3, 1), (-.5, -.5, -.5, .5)),
)


def _tokens(value):
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    return re.findall(r"[^\W_]+", words.casefold())


def _geometry(object_id, record, library):
    if library is not None and object_id in library.ids:
        mesh = library.load(object_id, 1)[0]
        details = mesh["dimensions"], "complete_mesh", mesh["materials"]
        return details, (mesh["bounds_min"], mesh["bounds_max"])
    dimensions = record.get("dimensions_m")
    details = dimensions, "catalog_sample" if dimensions is not None else None, record.get("mesh_materials", [])
    return details, None


def _materials(names, candidates, bindings):
    rows = []
    for name in names:
        candidate = candidates.get(name, {})
        path = bindings.get(name)
        guess = candidate.get("diffuse_guess")
        rows.append({
            "material": name,
            "texture": path or guess,
            "binding": "confirmed" if path else "name_similarity" if guess else "missing_binding",
            "confidence": None if path else candidate.get("confidence"),
        })
    return rows


def asset_card(object_id, profiles, index, library=None, *, profile=None, materials=None, bindings=None,
               geometry=None):
    oid = str(object_id)
    if oid not in profiles and oid not in index:
        raise KeyError(f"Unknown asset {oid}")
    card, mesh = profiles.get(oid, {}), index.get(oid, {})
    profile = profile or {}
    candidates = {row["source_material"]: row for row in (materials or {}).get(oid, [])}
    if geometry is None:
        geometry, _ = _geometry(object_id, mesh, library)
    dimensions, dimensions_source, names = geometry
    official_thumbnail = card.get("thumbnail")
    return {
        **card, "objectId": object_id, "category": card.get("category"), "weight": card.get("weight"),
        "profile_id": profile.get("id"), "profile_revision": profile.get("revision"),
        "profile_repository": profile.get("sources", {}).get("repository"),
        "placement_status": "listed" if oid in profiles else "not_in_profile",
        "prefer_native_scale": enterable_building(card),
        "geometry_indexed": oid in index, "mesh_available": None if library is None else object_id in library.ids,
        "dimensions_m": dimensions, "dimensions_source": dimensions_source,
        "thumbnail": official_thumbnail or mesh.get("thumbnail"),
        "thumbnail_source": ("editor_catalog" if official_thumbnail else
                             "name_similarity" if mesh.get("thumbnail") else None),
        "thumbnail_match_score": None if official_thumbnail else mesh.get("thumbnail_match_score"),
        "first_mesh_name": mesh.get("name"),
        "materials": _materials(names, candidates, bindings or {}),
    }


def _match(oid, tokens, profiles, index):
    if not tokens:
        return 0
    card = profiles.get(oid)
    if card is None:
        name = " ".join(_tokens(index[oid].get("name", "")))
        return 2 if all(token in name for token in tokens) else None
    category = _tokens(card.get("category") or "")
    if all(token in category for token in tokens):
        return 0
    target = " ".join(category + _tokens(card.get("name") or "") + _tokens(card.get("type") or ""))
    return 1 if all(token in target for token in tokens) else None


def _dimension_error(size, target, tolerance):
    distances = [abs(actual - wanted) for actual, wanted in zip(size, target, strict=True)]
    maximum = max(distances)
    if tolerance is not None and maximum > tolerance:
        return None
    return hypot(*(delta / max(wanted, .1) for delta, wanted in zip(distances, target, strict=True))), maximum


def search_catalog(purpose, dims, limit, profiles, index, library=None, *, tolerance=None, max_weight=None, **card_options):
    raw = _tokens(purpose)
    unsupported = sorted({token for token in raw if not token.isascii() and token not in ALIASES})
    if unsupported or (not raw and purpose.strip()):
        return {"query_status": "unsupported_term", "unsupported_terms": unsupported, "results": []}
    tokens = [ALIASES.get(token, token) for token in raw]
    ids = profiles.keys() | index.keys()
    exact_id = len(tokens) == 1 and tokens[0].isdecimal()
    rows = []
    for oid in ids:
        object_id = int(oid)
        weight = profiles.get(oid, {}).get("weight")
        if max_weight is not None and (weight is None or weight > max_weight):
            continue
        if exact_id:
            if oid.lstrip("0") != tokens[0].lstrip("0"):
                continue
            rank = 0
        else:
            rank = _match(oid, tokens, profiles, index)
            if rank is None:
                continue
        error, geometry = 0, None
        if dims is not None:
            geometry, _ = _geometry(object_id, index.get(oid, {}), library)
            size = geometry[0]
            if size is None:
                continue
            errors = _dimension_error(size, dims, tolerance)
            if errors is None:
                continue
            error, _ = errors
        rows.append((error, rank, object_id, geometry))
    results = [
        asset_card(oid, profiles, index, library, geometry=geometry, **card_options)
        for _, _, oid, geometry in sorted(rows, key=lambda row: row[:3])[:limit]
    ]
    return {"query_status": "empty" if not tokens else "matched" if results else "no_matches",
            "unsupported_terms": [], "results": results}


def _shape_fit(size, target, tolerance, upright):
    fits = []
    for axes, rotation in (_SHAPE_ROTATIONS[:2] if upright else _SHAPE_ROTATIONS):
        oriented = [size[abs(axis) - 1] for axis in axes]
        errors = _dimension_error(oriented, target, tolerance)
        if errors is not None:
            score, maximum = errors
            fits.append((score, axes, {"dimensions_m": oriented, "rotation_xyzw": rotation, "max_error_m": maximum}))
    return min(fits, key=lambda item: item[0], default=None)


def _oriented_bounds_cm(bounds, axes):
    minimum, maximum = bounds
    low, high = [], []
    for axis in axes:
        index = abs(axis) - 1
        lower, upper = (minimum[index], maximum[index]) if axis > 0 else (-maximum[index], -minimum[index])
        low.append(100 * lower)
        high.append(100 * upper)
    return [low, high]


def search_shapes(dims, limit, profiles, index, library=None, *, tolerance=None, max_weight=None, **card_options):
    """Fit the bounds of static props using native scale and right-angle rotations."""
    rows = []
    for oid, meta in profiles.items():
        if meta.get("type") != "Prop":
            continue
        weight = meta.get("weight")
        if max_weight is not None and (weight is None or weight > max_weight):
            continue
        object_id = int(oid)
        if library is not None and object_id not in library.ids:
            continue
        geometry, bounds = _geometry(object_id, index.get(oid, {}), library)
        size = geometry[0]
        if not size or not any(size) or not all(isfinite(value) for value in size):
            continue
        match = _shape_fit(size, dims, tolerance, enterable_building(meta))
        if match is not None:
            score, axes, fit = match
            rows.append((score, object_id, geometry, bounds, axes, fit))
    results = []
    for _, object_id, geometry, bounds, axes, fit in sorted(rows, key=lambda row: row[:2])[:limit]:
        if bounds is not None:
            fit["bounds_cm"] = _oriented_bounds_cm(bounds, axes)
        card = asset_card(object_id, profiles, index, library, geometry=geometry, **card_options)
        results.append({**card, "fit": fit})
    return {"query_status": "matched" if results else "no_matches", "unsupported_terms": [], "results": results}


def search_assets(purpose, dims, limit, profiles, index, library=None):
    """Return only the cards for callers of the previous Python API."""
    return search_catalog(purpose, dims, limit, profiles, index, library)["results"]


def coverage(profiles, index, materials, library):
    indexed, profiled, candidates = (set(map(int, data)) for data in (index, profiles, materials))
    return {
        "index_only_ids": sorted(indexed - profiled),
        "profile_only_ids": sorted(profiled - indexed),
        "unrecognized_material_ids": sorted(candidates - (indexed | profiled)),
        "unrecognized_archive_ids": sorted(library.ids - (indexed | profiled)) if library is not None else None,
    }
