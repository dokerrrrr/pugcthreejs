"""Role-based catalog suggestions with a reproducible native fit selection."""
from collections import defaultdict
from contextlib import nullcontext
from hashlib import sha256
import json
from math import log
from pathlib import Path
import re

from . import cli_protocol as cli
from .catalog_assets import _tokens, asset_card, search_catalog, search_shapes, shape_scale_limits
from .game_space import SPACE, game_rotation_matrix, transform_cm
from .resources import CATALOG, PROFILE, file_sha256
from .source_ref import is_sha256
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import budget_rows, finite

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
ROLE_TERMS = {
    "pier": ("pier", "dock", "deck"), "pillar": ("pillar", "column", "post", "support"),
    "bench": ("bench", "seat"), "beam": ("beam", "lintel"),
    "barrel": ("barrel",), "tire": ("tire",),
}
WORDS = {
    **{key: "blue" for key in ("синий", "синяя", "синюю")},
    **{key: "red" for key in ("красный", "красная", "красную")},
    **{key: "barrel" for key in ("бочка", "бочку", "бочки", "barrels")},
    **{key: "tire" for key in ("шина", "шины", "покрышка", "покрышки")},
    **{key: "pier" for key in ("причал", "причала", "пирс", "пирса", "настил", "настила", "dock", "deck", "pier")},
    **{key: "pillar" for key in ("колонна", "колонны", "столб", "стойка", "опора", "опоры", "pillar", "post", "column")},
    **{key: "bench" for key in ("скамья", "скамью", "скамейка", "скамейки", "лавка", "bench", "benches", "seat")},
    **{key: "beam" for key in ("балка", "балки", "поперечина", "beam", "lintel")},
}
MATERIALS = {
    **{key: "wood" for key in ("wood", "wooden", "timber", "деревянный", "деревянная", "деревянное",
                                "деревянного", "древесина", "дерево")},
    **{key: "metal" for key in ("металлическую", "metal", "metallic", "steel", "металл", "металлический", "металлическая", "стальной")},
    **{key: "concrete" for key in ("concrete", "цемент", "бетон", "бетонный", "бетонная", "цементный")},
    **{key: "stone" for key in ("stone", "rock", "каменный", "камень", "каменная")},
}


def _error(field, message, *, code="palette_invalid", exit_code=cli.INVALID):
    raise cli.CliError(exit_code, code, message, "Correct the brief or rerun palette before composing.", field=field)


def _vector(value, size, *, positive=False):
    return (isinstance(value, list) and len(value) == size
            and all(finite(x) and (not positive or x > 0) for x in value))


def _digest(value):
    return is_sha256(value) and value == value.lower()


def _brief(value):
    if (not isinstance(value, dict) or value.keys() - {"schema", "roles", "limit_per_role"}
            or type(value.get("schema")) is not int or value["schema"] != 1):
        _error("schema", "Expected a schema 1 palette brief.")
    rows, limit = value.get("roles"), value.get("limit_per_role", 3)
    if type(limit) is not int or not 1 <= limit <= 3:
        _error("limit_per_role", "Expected one to three proposals per role.")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
        _error("roles", "Expected 1–20 roles.")
    used = set()
    for i, row in enumerate(rows):
        path = f"roles[{i}]"
        if not isinstance(row, dict) or row.keys() - {
            "id", "query", "prefer", "shape_cm", "scale_range", "tolerance_cm", "max_weight", "copies", "mode"
        }:
            _error(path, "Unknown role fields.")
        name, query = row.get("id"), row.get("query", "")
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in used:
            _error(path + ".id", "Expected a unique short role name without a slash.")
        used.add(name)
        if not isinstance(query, str) or len(query) > 160 or (not query.strip() and "shape_cm" not in row):
            _error(path + ".query", "Give a short search or a target shape.")
        if row.get("mode", "literal") not in ("literal", "auto", "form"):
            _error(path + ".mode", "Choose auto, form or literal.")
        if row.get("mode") in ("auto", "form") and "shape_cm" not in row:
            _error(path + ".shape_cm", "Cross-category palette search requires a size.")
        prefer = row.get("prefer", [])
        if (not isinstance(prefer, list) or len(prefer) > 4
                or any(not isinstance(x, str) or x.casefold() not in MATERIALS for x in prefer)):
            _error(path + ".prefer", "Use wood, metal, concrete or stone preferences.")
        if "shape_cm" in row:
            if not _vector(row["shape_cm"], 3, positive=True):
                _error(path + ".shape_cm", "Expected three positive game dimensions in centimetres.")
        elif row.keys() & {"scale_range", "tolerance_cm"}:
            _error(path + ".shape_cm", "Tolerance and scale range require a target shape.")
        if "scale_range" in row and (not _vector(row["scale_range"], 2, positive=True)
                                     or row["scale_range"][0] > row["scale_range"][1]):
            _error(path + ".scale_range", "Expected positive ordered scale limits.")
        for field in ("tolerance_cm", "max_weight"):
            if field in row and (not finite(row[field]) or row[field] < 0):
                _error(f"{path}.{field}", "Expected a nonnegative finite value.")
        copies = row.get("copies", 1)
        if type(copies) is not int or not 1 <= copies <= 10000:
            _error(path + ".copies", "Expected 1–10000 copies.")
    return rows, limit


def _token_preferences(query, prefs, vocabulary):
    terms, unmatched = [], []
    preferred = {MATERIALS[x.casefold()] for x in prefs}
    distinct = list(dict.fromkeys(_tokens(query)))
    for token in distinct:
        if token in MATERIALS:
            preferred.add(MATERIALS[token])
        elif token in WORDS:
            terms.append(WORDS[token])
        elif token in vocabulary or token.isdecimal():
            terms.append(token)
        else:
            unmatched.append(token)
    return list(dict.fromkeys(terms)), sorted(preferred), unmatched


def _term_candidates(terms, profiles, index):
    if not terms:
        return set(profiles), {}
    combined = None
    grades = defaultdict(int)
    ranks = {"object_id": 0, "category": 0, "name": 1, "semantic": 2, "substring": 3}
    for term in terms:
        found = {}
        for synonym in ROLE_TERMS.get(term, (term,)):
            for card in search_catalog(synonym, None, len(profiles), profiles, index, compact=True)["results"]:
                oid, rank = str(card["objectId"]), ranks[card["match_type"]]
                # A direct occurrence of the author's English term is stronger, without
                # giving any fixed object ID special treatment.
                rank = 2 * rank + int(synonym != term)
                found[oid] = min(found.get(oid, rank), rank)
        combined = set(found) if combined is None else combined & found.keys()
        for oid, rank in found.items():
            grades[oid] += rank
    return combined, grades


def _blocked_budget(profile, baseline, oid, copies):
    if baseline is None:
        return [], False
    add = budget_rows([{"objectId": int(oid)}], profile)
    reasons = [row["key"] for row, unit in zip(baseline, add, strict=True)
               if unit["weight"] and row["remaining"] is not None and unit["weight"] * copies > row["remaining"]]
    return reasons, all(row["complete"] for row in baseline)


def _material_names(card, index):
    raw = [card["name"], *index.get(str(card["objectId"]), {}).get("mesh_materials", [])]
    return {MATERIALS[word] for text in raw for word in _tokens(text) if word in MATERIALS}


def _diversity_key(row, library):
    if library is None:
        # Catalog dimensions can separate coarse shapes, not certify silhouette coverage.
        family = tuple(x for x in _tokens(row["name"]) if re.search(r"[a-z]", x) and not re.search(r"\d", x))
        return family, tuple(round(x, 1) for x in row["size_cm"]) if row["size_cm"] else None
    import numpy as np
    native = library.geometry(row["objectId"])
    fit = row["fit"]
    matrix = game_rotation_matrix(transform_cm([0, 0, 0], scale=fit["scale"]) |
                                  {"rotation": dict(zip("xyzw", fit["rotation_xyzw"], strict=True))})
    points = native.vertices @ matrix.T
    extent = np.ptp(points, axis=0)
    largest = max(extent)
    if largest <= 0:
        return None
    bins = np.rint((points - points.min(0)) / largest * 30).astype(int)
    return tuple(tuple(np.unique(bins[:, i] * 31 + bins[:, 2]).tolist()) for i in (0, 1))


def _ranked(role, profile, index, library, baseline, limit, vocabulary):
    terms, prefer, unmatched = _token_preferences(role.get("query", ""), role.get("prefer", []), vocabulary)
    shape = role.get("shape_cm")
    single = any(w in {"single", "одна", "один", "одну", "одиночная"} for w in _tokens(role.get("query", "")))
    if single:
        unmatched = [w for w in unmatched if w not in {"single", "одна", "один", "одну", "одиночная"}]
        terms = [w for w in terms if w != "single"]
    if not terms and not shape:
        return {"id": role["id"], "status": "clarify", "unmatched_terms": unmatched, "slots": [],
                "hints": ["Type: pier, column or bench", "Shape: three dimensions in cm", "Specific numeric objectId"]}
    eligible, term_rank = _term_candidates(terms, profile["objects"], index)
    # Role words describe the desired use. Keep explicit IDs and compound filters strict.
    default_mode = "auto" if shape and len(terms) == 1 and terms[0] in ("beam", "pillar") else "literal"
    mode = role.get("mode", default_mode)
    if any(token.isdecimal() for token in terms):
        mode = "literal"
    named = eligible if terms and mode != "form" else set()
    if mode != "literal":
        eligible = profile["objects"].keys()
    wanted, blocked = {}, defaultdict(int)
    absent = 0
    copies = role.get("copies", 1)
    for oid in sorted(eligible, key=int):
        prop = profile["objects"].get(oid)
        if prop is None or prop.get("type") != "Prop":
            continue
        if not finite(prop.get("weight")) or prop["weight"] <= 0:
            blocked["unpriced"] += 1
            continue
        if "max_weight" in role and prop["weight"] > role["max_weight"]:
            blocked["max_weight"] += 1
            continue
        reasons, _ = _blocked_budget(profile, baseline, oid, copies)
        if reasons:
            for reason in reasons:
                blocked[reason] += 1
            continue
        if library is not None and int(oid) not in library.ids:
            absent += 1
            continue
        wanted[oid] = prop
    options = {"profile": profile, "compact": True}
    if shape:
        scale = shape_scale_limits(role["scale_range"], profile) if "scale_range" in role else None
        dims = [x / 100 for x in shape]
        tolerance = role.get("tolerance_cm")
        cards = search_shapes(dims, len(wanted), wanted, index, library, cache_meshes=True,
                              tolerance=None if tolerance is None else tolerance / 100,
                              scale_limits=scale, **options)["results"]
    else:
        cards = [asset_card(int(oid), wanted, index, library, **options) for oid in wanted]
    ranked = []
    for card in cards:
        oid = card["objectId"]
        source = card["dimensions_source"]
        prefer_fit = [word for word in prefer if word in _material_names(card, index)]
        primary_hints = sorted({MATERIALS[word] for word in _tokens(card["name"])
                                if word in MATERIALS and MATERIALS[word] in prefer})
        fit = dict(card.get("fit", {}))
        fit.setdefault("scale", [1, 1, 1])
        fit.setdefault("rotation_xyzw", [0, 0, 0, 1])
        if "bounds_cm" in card:
            fit.setdefault("bounds_cm", card["bounds_cm"])
        deformation = max(abs(log(x)) for x in fit["scale"])
        name = card.get("name", str(oid))
        size_m = fit.get("dimensions_m", card["dimensions_m"])
        available = source == "complete_mesh" and fit.get("bounds_cm") is not None
        if library is not None and not available:
            absent += 1
            continue
        budget = "fits_role_alone" if baseline and all(row["complete"] for row in baseline) else "unknown"
        row = {"objectId": oid, "name": name, "category": card["category"], "weight": card["weight"],
               "size_cm": [x * 100 for x in size_m] if size_m else None, "dimensions_source": source,
               "native_bounds_cm": card.get("bounds_cm"), "fit": fit, "exact": available,
               "budget": budget, "material_hints": prefer_fit, "material_name_hints": primary_hints,
               "appearance": "not_verified",
               "prefer_native_scale": card["prefer_native_scale"],
               "strategy": "scaled" if deformation else "native_scale",
               "orientation": "native" if fit["rotation_xyzw"] == [0, 0, 0, 1] else "rotated"}
        if prefer:
            row["material_match"] = "catalog_name_hint" if prefer_fit else "not_verified"
        direct = str(oid) in named
        row["match"] = "identity" if direct else "properties"
        grouped = any(t in _tokens(name) for t in ("group", "stack", "stacked", "pile", "set", "merged"))
        if single and grouped:
            blocked["group_size"] += 1
            continue
        if mode != "literal":
            # Penalise distortion in addition to extent error: unrestricted scaling
            # otherwise makes almost every shape a numerical match.
            factors = fit["scale"]
            relative = sum(abs(s - target) / target for s, target in zip(row["size_cm"], shape))
            loss = relative + .18 * log(max(factors) / min(factors)) + .042 * deformation
            rank = (int(not direct), -len(primary_hints), -len(prefer_fit), loss, oid)
        else:
            rank = (term_rank.get(str(oid), 0), int(grouped and terms == ["barrel"]),
                    -len(primary_hints), -len(prefer_fit), fit.get("max_error_m", 0), deformation, oid)
        ranked.append((rank, row))
    ranked.sort(key=lambda pair: pair[0])
    if mode == "auto" and ranked and ranked[0][1]["match"] == "identity":
        for pos, (_, candidate) in enumerate(ranked):
            if candidate["match"] == "properties":
                ranked.insert(1, ranked.pop(pos))
                break
    slots, fallback, seen = [], [], set()
    for _, row in ranked:
        signature = _diversity_key(row, library)
        if "barrel" in terms:
            signature = signature, tuple(k for k in _tokens(row["name"]) if k in ("blue", "red"))
        if signature in seen:
            # Matching signatures are withheld instead of filling the role with clones.
            fallback.append(row)
            continue
        seen.add(signature)
        if len(slots) < limit:
            slots.append({**row, "slot": f"{role['id']}/{len(slots)}"})
        if len(slots) == limit:
            break
    status = "ready" if slots and library else "provisional" if slots else "unavailable"
    return {"id": role["id"], "mode": mode, "terms": terms, "unmatched_terms": unmatched, "status": status, "copies": copies,
            "measurement_coverage": "partial" if absent or not library else "complete",
            "missing_mesh_count": absent, "excluded": dict(blocked), "skipped_similar": len(fallback), "slots": slots}


def make_palette(brief, profile, profile_revision, index, library, baseline=None, project_revision=None):
    rows, limit = _brief(brief)
    vocabulary = {token for prop in profile["objects"].values()
                  for line in (prop.get("name") or "", prop.get("category") or "") for token in _tokens(line)}
    with library.archive_snapshot() if library is not None else nullcontext() as mesh_revision:
        roles = [_ranked(role, profile, index, library, baseline, limit, vocabulary) for role in rows]
    body = {"schema": 1, "coordinate_space": SPACE, "profile_sha256": profile_revision,
            "profile_id": profile["id"], "mesh_sha256": mesh_revision, "project_sha256": project_revision,
            "budget_scope": "each_slot_alone; the entire assembled map is checked by compose",
            "roles": roles}
    return {"palette_id": sha256(json_bytes(body)).hexdigest(), **body}


def add_arguments(parser):
    parser.add_argument("brief", type=cli.request_path, help="Palette brief JSON or '-'")
    parser.add_argument("--meshes", type=Path, help="Local native ZIP; otherwise results are provisional")
    parser.add_argument("--profile", type=Path, default=PROFILE)
    parser.add_argument("--project", type=Path, help="Check configured role copies against a saved project budget")
    parser.add_argument("--out", type=Path, required=True, help="Write full palette JSON")
    parser.add_argument("--sheet", type=Path, help="Write an untextured common-scale native silhouette PNG")


def run(args):
    try:
        from .inspect_project import read_project
        from .ugc_project import _game_records, load_json

        profile_data = args.profile.read_bytes()
        profile = json.loads(profile_data)
        index = load_json(CATALOG / "texture_id_index.json")
        baseline = revision = None
        if args.project:
            project, revision = read_project(args.project)
            baseline = budget_rows(_game_records(project)["objects"], profile)
        context = nullcontext()
        if args.meshes:
            cli.archive_input(args.meshes, "--meshes", machine=True)
            try:
                from .mesh_library import MeshLibrary
            except ModuleNotFoundError as exc:
                raise cli.CliError(cli.RESOURCE, "geometry_dependencies_missing", str(exc),
                                   "Install the toolkit with the [geometry] extra.") from exc
            context = MeshLibrary(args.meshes)
        brief = cli.read_request(args.brief)
        sheet = None
        with context as lib:
            palette = make_palette(brief, profile, sha256(profile_data).hexdigest(), index, lib, baseline, revision)
            if args.sheet is not None:
                if args.sheet.suffix.lower() != ".png":
                    _error("--sheet", "Choose a PNG path.")
                try:
                    from .palette_sheet import render_sheet
                    # Bind the projected geometry to exactly the revision represented by the JSON.
                    with lib.archive_snapshot() if lib is not None else nullcontext() as revision:
                        if revision != palette["mesh_sha256"]:
                            _error("--meshes", "Mesh ZIP changed between ranking and projection.",
                                   code="palette_mesh_changed", exit_code=cli.RESOURCE)
                        sheet = render_sheet(palette, lib)
                except ModuleNotFoundError as exc:
                    raise cli.CliError(cli.RESOURCE, "sheet_dependencies_missing", str(exc),
                                       "Install the toolkit with the [geometry] extra.") from exc
        payload = json_bytes(palette)
        destinations = output_paths((args.out, args.sheet) if sheet is not None else (args.out,),
                                    inputs=(args.brief, args.meshes, args.profile, args.project))
        artifacts = {"palette": destinations[0]}
        with lock_outputs(destinations):
            if sheet is not None:
                atomic_write(destinations[1], sheet)
                artifacts["sheet"] = destinations[1]
            atomic_write(destinations[0], payload)
        roles = []
        columns = ["slot", "objectId", "name", "size_cm", "weight", "source", "fit"]
        for role in palette["roles"]:
            rows = []
            for item in role["slots"]:
                size = [round(x, 1) for x in item["size_cm"]] if item["size_cm"] else None
                method = "+".join([label for label, flag in (("rotated", item["orientation"] == "rotated"),
                                                              ("scaled", item["strategy"] == "scaled")) if flag])
                rows.append([item["slot"], item["objectId"], item["name"], size, item["weight"],
                             "mesh" if item["exact"] else "catalog", method or "native"])
            summary = {key: role[key] for key in ("id", "status")}
            for field in ("unmatched_terms", "excluded", "missing_mesh_count", "hints"):
                if role.get(field):
                    summary[field] = role[field]
            if rows:
                summary["budget"] = role["slots"][0]["budget"]
            if rows:
                summary["matches"] = [s["match"] for s in role["slots"]]
            roles.append({**summary, "slots": rows})
        result = cli.response({"palette_sha256": sha256(payload).hexdigest(), "mesh_sha256": palette["mesh_sha256"],
                               "columns": columns, "roles": roles, "appearance": "not_verified"},
                              artifacts=artifacts)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.brief, code="palette_invalid")
    if args.json:
        return result
    print(json.dumps(result["data"] or result["diagnostics"], ensure_ascii=False, indent=2))
    return result["exit_code"]
