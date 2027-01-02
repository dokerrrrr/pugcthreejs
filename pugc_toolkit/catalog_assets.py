"""Search whole catalog entries and report the evidence behind each asset card."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from math import hypot, inf, isfinite, log, nextafter, sqrt
import re

from .ugc_validation import building_access, enterable_building, finite

ALIASES = {
    "стена": "wall", "стены": "wall", "walls": "wall",
    "дом": "house", "здание": "house", "houses": "house",
    "скамья": "bench", "скамейка": "bench", "benches": "bench",
    "лестница": "stair", "stairs": "stair",
    "пол": "floor", "забор": "fence", "дверь": "door", "башня": "tower",
    "дерево": "tree", "деревья": "tree", "дорога": "road", "причал": "pier",
    "балка": "beam", "колонна": "column", "бочка": "barrel", "бочки": "barrel",
    "арка": "arch", "покрышка": "tire", "шина": "tire", "мост": "bridge", "крыша": "roof",
    "порт": "harbor", "контейнер": "container", "камни": "rock",
}

SEMANTIC_TERMS = {
    "pier": {"pier", "dock", "jetty", "quay", "fishdeck", "wooddeck", "catwalk", "fishing"},
    "dock": {"dock", "pier", "jetty", "quay", "wooddeck", "fishing", "shipyard"},
    "harbor": {"harbor", "harbour", "dock", "pier", "gantry", "shipyard", "lighthouse"},
    "path": {"path", "walkway", "footpath", "sidewalk", "road", "catwalk", "deck"},
    "road": {"road", "asphalt", "street", "pavement", "highway"},
    "rock": {"rock", "rocks", "stone", "boulder", "cliff"},
    "container": {"container", "streetcontainer", "shippingcontainer"},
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


def _geometry(object_id, record, library, summary=None):
    if library is not None and object_id in library.ids:
        mesh = library.load(object_id, 1)[0] if summary is None else summary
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
               geometry=None, bounds=None, resolver=None, compact=False):
    oid = str(object_id)
    if oid not in profiles and oid not in index:
        raise KeyError(f"Unknown asset {oid}")
    card, mesh = profiles.get(oid, {}), index.get(oid, {})
    profile = profile or {}
    candidates = {row["source_material"]: row for row in (materials or {}).get(oid, [])}
    if geometry is None:
        geometry, bounds = _geometry(object_id, mesh, library)
    dimensions, dimensions_source, names = geometry
    official_thumbnail = card.get("thumbnail")
    rows = resolver.rows(object_id, names) if resolver else _materials(names, candidates, bindings or {})
    if resolver:
        for row in rows:
            row["texture_available"] = resolver.exists(row["texture"]) if resolver.archives else None
    result = {
        **card, "objectId": object_id, "category": card.get("category"), "weight": card.get("weight"),
        "profile_id": profile.get("id"), "profile_revision": profile.get("revision"),
        "profile_repository": profile.get("sources", {}).get("repository"),
        "placement_status": "listed" if oid in profiles else "not_in_profile",
        "prefer_native_scale": enterable_building(card),
        "building_access": building_access(card),
        "geometry_indexed": oid in index, "mesh_available": None if library is None else object_id in library.ids,
        "dimensions_m": dimensions, "dimensions_source": dimensions_source,
        "thumbnail": official_thumbnail or mesh.get("thumbnail"),
        "thumbnail_source": ("editor_catalog" if official_thumbnail else
                             "name_similarity" if mesh.get("thumbnail") else None),
        "thumbnail_match_score": None if official_thumbnail else mesh.get("thumbnail_match_score"),
        "first_mesh_name": mesh.get("name"),
        "material_summary": {"slots": len(rows), "paths_known": sum(bool(row["texture"]) for row in rows),
                             "textures_in_archive": sum(row.get("texture_available") is True for row in rows)
                             if resolver and resolver.archives else None},
    }
    from .underside import native_asset
    audited = native_asset(object_id, profile, card, profiles)
    if audited is not None:
        result["underside"] = audited
    if bounds is not None:
        axes = (-1, 2, 3) if library.authoring else (1, 2, 3)
        result["bounds_cm"] = _oriented_bounds_cm(bounds, axes)
        result["bounds_space"] = "native-game-xyz-about-pivot"
    if not compact:
        result["materials"] = rows
    return result


def _match(oid, tokens, profiles, index, substring):
    if not tokens:
        return 0
    card = profiles.get(oid, {})
    category = set(_tokens(card.get("category") or ""))
    if category.issuperset(tokens):
        return 0
    name = card.get("name") or index.get(oid, {}).get("name") or ""
    target = category | set(_tokens(name) + _tokens(card.get("type") or ""))
    if target.issuperset(tokens):
        return 1
    if all(token in target or target.intersection(SEMANTIC_TERMS.get(token, ())) for token in tokens):
        return 2
    if substring and all(any(token in word for word in target) for token in tokens):
        return 3
    return None


def _dimension_error(size, target, tolerance):
    distances = [abs(actual - wanted) for actual, wanted in zip(size, target, strict=True)]
    maximum = max(distances)
    if tolerance is not None and maximum > tolerance:
        return None
    return hypot(*(delta / max(wanted, .1) for delta, wanted in zip(distances, target, strict=True))), maximum


def search_catalog(purpose, dims, limit, profiles, index, library=None, *, tolerance=None, max_weight=None,
                   offset=0, substring=False, **card_options):
    raw = _tokens(purpose)
    unsupported = sorted({token for token in raw if not token.isascii() and token not in ALIASES})
    if unsupported or (not raw and purpose.strip()):
        return {"query_status": "unsupported_term", "unsupported_terms": unsupported, "results": [],
                "total": 0, "next_offset": None}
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
            rank = _match(oid, tokens, profiles, index, substring)
            if rank is None:
                continue
        error, geometry, bounds = 0, None, None
        if dims is not None:
            geometry, bounds = _geometry(object_id, index.get(oid, {}), library)
            size = geometry[0]
            if size is None:
                continue
            errors = _dimension_error(size, dims, tolerance)
            if errors is None:
                continue
            error, _ = errors
        rows.append((error, rank, object_id, geometry, bounds))
    results = [
        {**asset_card(oid, profiles, index, library, geometry=geometry, bounds=bounds, **card_options),
         "match_type": "object_id" if exact_id else ("category", "name", "semantic", "substring")[rank]}
        for _, rank, oid, geometry, bounds in sorted(rows, key=lambda row: row[:3])[offset:offset + limit]
    ]
    return {"query_status": "empty" if not tokens else "matched" if rows else "no_matches",
            "unsupported_terms": [], "results": results, "total": len(rows),
            "next_offset": offset + limit if offset + limit < len(rows) else None}


def _round_bound(value, places, direction):
    decimal = Decimal(str(value))
    if decimal.as_tuple().exponent >= -places:
        return value
    return float(decimal.quantize(Decimal(1).scaleb(-places), rounding=direction))


def shape_scale_limits(scale_range, profile):
    minimum, maximum = scale_range
    if not all(finite(value) and value > 0 for value in scale_range) or minimum > maximum:
        raise ValueError("--scale-range expects positive finite MIN and MAX in ascending order.")
    profile_min = profile.get("scale_min")
    places = profile.get("scale_decimal_places")
    if not finite(profile_min) or type(places) is not int or places < 0:
        raise ValueError("The placement profile must specify a valid scale_min and scale_decimal_places.")
    lower = _round_bound(max(minimum, profile_min), places, ROUND_CEILING)
    upper = _round_bound(maximum, places, ROUND_FLOOR)
    if lower > upper:
        raise ValueError("--scale-range contains no scale allowed by this placement profile.")
    return lower, upper, places


def _clamp(value, lower, upper):
    return max(lower, min(upper, value))


def _scale_choices(size, target, tolerance, limits):
    lower, upper, places = limits
    nearest = tuple(round(_clamp(wanted / extent if extent else 1, lower, upper), places)
                    for extent, wanted in zip(size, target, strict=True))
    if tolerance is None:
        return (nearest,)

    windows = []
    for extent, wanted in zip(size, target, strict=True):
        low, high = lower, upper
        if extent:
            low = max(lower, nextafter((wanted - tolerance) / extent, -inf))
            high = min(upper, nextafter((wanted + tolerance) / extent, inf))
        if low > high:
            return (nearest,)
        low = _round_bound(low, places, ROUND_CEILING)
        high = _round_bound(high, places, ROUND_FLOOR)
        # Confirm the rounded endpoints under the same floating-point
        # comparison used for the returned dimensions.
        if low < high and abs(extent * low - wanted) > tolerance:
            low = _round_bound(nextafter(low, inf), places, ROUND_CEILING)
        if low < high and abs(extent * high - wanted) > tolerance:
            high = _round_bound(nextafter(high, -inf), places, ROUND_FLOOR)
        if low > high or any(abs(extent * factor - wanted) > tolerance for factor in (low, high)):
            return (nearest,)
        windows.append((low, high))
    common_low = max(lo for lo, _ in windows)
    common_high = min(hi for _, hi in windows)
    if common_low <= common_high:
        preferred = _clamp(1, common_low, common_high)
        least_distorted = (preferred,) * len(size)
    else:
        # The limiting endpoints fix the least possible stretch ratio. Pick
        # the closest size within that span for each remaining axis.
        least_distorted = tuple(
            _clamp(value, max(lo, common_high), min(hi, common_low))
            for value, (lo, hi) in zip(nearest, windows, strict=True)
        )
    return (least_distorted, nearest) if least_distorted != nearest else (nearest,)


def _shape_fit(size, target, tolerance, upright, scale_limits=None):
    if upright and scale_limits is not None and not scale_limits[0] <= 1 <= scale_limits[1]:
        return None
    fits = []
    for axes, rotation in (_SHAPE_ROTATIONS[:2] if upright else _SHAPE_ROTATIONS):
        native_axes = [abs(axis) - 1 for axis in axes]
        oriented = [size[index] for index in native_axes]
        choices = ((1, 1, 1),) if scale_limits is None or upright else _scale_choices(
            oriented, target, tolerance, scale_limits)
        for factors in choices:
            placed = [extent * factor for extent, factor in zip(oriented, factors, strict=True)]
            if not all(map(isfinite, placed)):
                continue
            errors = _dimension_error(placed, target, tolerance)
            if errors is None:
                continue
            error, maximum = errors
            fit = {"dimensions_m": placed, "rotation_xyzw": rotation, "max_error_m": maximum}
            score = (error,)
            if scale_limits is not None:
                local_scale = [1, 1, 1]
                for index, factor in zip(native_axes, factors, strict=True):
                    local_scale[index] = factor
                fit["scale"] = local_scale
                logs = [log(factor) for factor in factors]
                deformation = (max(logs) - min(logs), max(map(abs, logs)))
                score = (*deformation, error) if tolerance is not None else (error, *deformation)
            fits.append((score, axes, fit))
    return min(fits, key=lambda item: item[0], default=None)


def _oriented_bounds_cm(bounds, axes, scale=(1, 1, 1)):
    minimum, maximum = bounds
    low, high = [], []
    for axis in axes:
        index = abs(axis) - 1
        lower, upper = (minimum[index], maximum[index]) if axis > 0 else (-maximum[index], -minimum[index])
        low.append(lower * scale[index] * 100)
        high.append(upper * scale[index] * 100)
    return [low, high]


def search_shapes(dims, limit, profiles, index, library=None, *, tolerance=None, max_weight=None, offset=0,
                  scale_limits=None, cache_meshes=False, **card_options):
    """Fit static prop bounds using right-angle rotations and optional local scale."""
    candidates = []
    eligible = 0
    for oid, meta in profiles.items():
        if meta.get("type") != "Prop":
            continue
        weight = meta.get("weight")
        if max_weight is not None and (weight is None or weight > max_weight):
            continue
        object_id = int(oid)
        eligible += 1
        if library is not None and object_id not in library.ids:
            continue
        candidates.append((oid, object_id, meta))
    summaries, mesh_digest = {}, None
    if library is not None:
        if cache_meshes:
            from .mesh_bounds_cache import mesh_summaries

            summaries, mesh_digest = mesh_summaries(
                library, [object_id for _, object_id, _ in candidates], with_digest=True)
        else:
            with library.archive_snapshot() as mesh_digest:
                summaries = {object_id: library.load(object_id, 1)[0] for _, object_id, _ in candidates}
    rows = []
    measured = 0
    for oid, object_id, meta in candidates:
        geometry, bounds = _geometry(object_id, index.get(oid, {}), library, summaries.get(object_id))
        size = geometry[0]
        if scale_limits is not None and bounds is not None:
            size = [hi - lo for lo, hi in zip(*bounds, strict=True)]
        if not size or not any(size) or not all(isfinite(value) and value >= 0 for value in size):
            continue
        measured += int(bounds is not None)
        match = _shape_fit(size, dims, tolerance, enterable_building(meta), scale_limits)
        if match is not None:
            score, axes, fit = match
            if bounds is not None:
                transformed = _oriented_bounds_cm(bounds, axes, fit.get("scale", (1, 1, 1)))
                if not all(isfinite(value) for corner in transformed for value in corner):
                    continue
                fit["bounds_cm"] = transformed
                fit["bottom_offset_cm"] = transformed[0][2]
            fit["coverage"] = "complete" if bounds is not None else "partial"
            rows.append((score, object_id, geometry, bounds, fit))
    results = []
    for _, object_id, geometry, bounds, fit in sorted(rows, key=lambda row: row[:2])[offset:offset + limit]:
        card = asset_card(object_id, profiles, index, library, geometry=geometry, bounds=bounds, **card_options)
        results.append({**card, "fit": fit})
    return {"query_status": "matched" if rows else "no_matches", "unsupported_terms": [], "results": results,
            "total": len(rows), "next_offset": offset + limit if offset + limit < len(rows) else None,
            "geometry": {"coordinate_space": "game-xyz-cm", "dimension_units": "m", "bounds_units": "cm",
                         "coverage": "complete" if library is not None and measured == eligible else "partial",
                         "mesh_sha256": mesh_digest,
                         "tolerance_m": tolerance, "eligible_count": eligible, "measured_count": measured,
                         "details": "pugc fit OBJECT_ID --meshes PATH"}}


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
