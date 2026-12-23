"""Create portable native assembly definitions from an exact static selection."""
from collections import Counter
from hashlib import sha256
import json
from math import cos, radians, sin
from pathlib import Path

from . import cli_protocol as cli
from .batch_edit import MAX_GENERATED_PLACEMENTS, parse_assemblies
from .game_space import SPACE, TRANSFORM, prepend_yaw
from .recipe_diagnostics import MAX_REQUEST_BYTES, _read
from .resources import load_placement_geometry
from .source_ref import SOURCE_INDEX, is_sha256, read_source_ref, resolve_source_ref
from .ugc_project import _import_sources, load_json, xyz
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import budget_rows, finite

ASSEMBLY_SCHEMA = "pugc-assembly/1"
PART_FIELDS = {"objectId", "at_cm", "rotation_xyzw", "scale", "zone", "role"}


def _sha(data):
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode("utf-8")).hexdigest()


def _fail(code, message, *, path=None, status=cli.INVALID, id=None, field=None):
    raise cli.CliError(status, code, message, "Select a supported static assembly or correct the template.",
                       path=path, field=field, instance_id=id)


def part_id(source_id):
    # Percent must be escaped first. Existing simple IDs remain readable.
    return source_id.replace("%", "%25").replace("/", "%2F")


def _selection_state(rows):
    return [{key: row[key] for key in ("id", "objectId", TRANSFORM)}
            for row in sorted(rows, key=lambda row: row["id"])]


def selection_sha256(rows):
    # Same order-independent pose fingerprint as the #21 saved selection.
    return _sha(_selection_state(rows))


def _decoded_file(path):
    data, diagnostics = _read(path)
    if diagnostics:
        first = diagnostics[0]
        _fail(first["code"], first["message"], path=path, field=first.get("pointer"))
    return data


def read_selection_file(path, rows, revision):
    saved = _decoded_file(path)
    if (not isinstance(saved, dict) or type(saved.get("schema")) is not int or saved["schema"] != 1
            or not is_sha256(saved.get("project_sha256")) or not is_sha256(saved.get("selection_sha256"))
            or not isinstance(saved.get("ids"), list) or not 1 <= len(saved["ids"]) <= MAX_GENERATED_PLACEMENTS
            or not all(isinstance(key, str) and key for key in saved["ids"])
            or len(set(saved["ids"])) != len(saved["ids"])
            or saved.get("count") != len(saved["ids"])):
        _fail("invalid_assembly_selection", "Expected a complete saved inspection selection.", path=path)
    if saved["project_sha256"] != revision:
        _fail("revision_conflict", "The saved selection belongs to a different project revision.",
              path=path, status=cli.FAILED)
    state = saved.get("state")
    if (not isinstance(state, list) or not all(isinstance(row, dict) and {"id", "objectId", TRANSFORM} <= row.keys()
                                               for row in state)
            or saved["ids"] != [row["id"] for row in state]
            or saved["selection_sha256"] != selection_sha256(state)):
        _fail("invalid_assembly_selection", "Saved selection state or pose hash changed.", path=path)
    ids = set(saved["ids"])
    chosen = [row for row in rows if row["id"] in ids]
    if len(chosen) != len(ids) or saved["selection_sha256"] != selection_sha256(chosen):
        _fail("selection_changed", "The current selection does not match its confirmed poses.",
              path=path, status=cli.FAILED)
    return chosen


def _select(args, project, revision, geometry):
    rows = project["instances"]
    known = {"assembly": args.assembly, "id": args.id, "zone": args.zone,
             "objectId": getattr(args, "object_id", None), "role": getattr(args, "role", None)}
    known = {key: value for key, value in known.items() if value is not None}
    more_ids = getattr(args, "ids", None)
    if getattr(args, "row", None) or getattr(args, "near", None):
        _fail("assembly_requires_exact_selection", "First save the exact row or near selection with --save-selection.",
              path=args.project, status=cli.USAGE)
    if args.selection_file:
        if known or more_ids or args.bounds is not None or args.source_ref or args.list:
            _fail("assembly_selection_conflict", "Use a confirmed selection file or inline filters, not both.",
                  path=args.project, status=cli.USAGE)
        return read_selection_file(args.selection_file, rows, revision)
    if args.source_ref:
        if known or more_ids or args.bounds is not None or args.list:
            _fail("assembly_selection_conflict", "Use one source reference without other filters.",
                  path=args.project, status=cli.USAGE)
        known["id"] = resolve_source_ref(project, read_source_ref(args.source_ref), args.project)
    if more_ids is not None and ("id" in known or len(more_ids) != len(set(more_ids))):
        _fail("assembly_selection_conflict", "Use distinct IDs and choose --id or --ids.", path=args.project)
    if more_ids is not None and not set(more_ids) <= {row["id"] for row in rows}:
        _fail("assembly_selection_missing", "An explicit placement ID is absent.", path=args.project)
    if not (known or more_ids or args.bounds is not None or args.list):
        _fail("assembly_selection_empty", "Use an explicit placement or assembly filter.", path=args.project)
    bounds = args.bounds
    if bounds is not None and (not all(map(finite, bounds))
                               or any(low > high for low, high in zip(bounds[:3], bounds[3:], strict=True))):
        _fail("invalid_assembly_bounds", "Use finite ordered XYZ bounds.", path=args.project)
    by_mesh = getattr(args, "by", None) == "mesh" or (args.meshes is not None and getattr(args, "by", None) != "pivot")
    if bounds is not None and by_mesh and geometry is None:
        _fail("assembly_geometry_unavailable", "Mesh-area selection requires --meshes.", path=args.project,
              status=cli.RESOURCE)
    ids = set(more_ids) if more_ids is not None else None
    chosen = []
    for row in rows:
        if (ids is not None and row["id"] not in ids) or any(row.get(key) != value for key, value in known.items()):
            continue
        if bounds is not None:
            if by_mesh:
                from .placement_geometry import world_vertices

                points = world_vertices(geometry.mesh(row), row[TRANSFORM])
                low, high = points.min(0).tolist(), points.max(0).tolist()
            else:
                low = high = xyz(row[TRANSFORM]["translation"])
            if not all(a <= q and p <= b for a, b, p, q in zip(bounds[:3], bounds[3:], low, high, strict=True)):
                continue
        chosen.append(row)
    return chosen


def _protect(row, project, profile):
    key = row["id"]
    if key in project.get("approved_road", {}) or key in project.get("opaque_instances", ()):
        return "approved or protected placement"
    imported = row.get("game_original")
    if imported is not None and (not isinstance(imported, dict) or imported.get("deviceIndex") != -1):
        return "device record or unknown device status"
    obj = profile["objects"].get(str(row["objectId"]), {})
    if obj.get("type") != "Prop":
        return "unsupported or unknown static model"
    if "role" in row and (not isinstance(row["role"], str) or not row["role"]):
        return "unsupported role"
    return None


def local_part(row, frame):
    """Invert the same left yaw/translation used by place_assembly."""
    angle = -radians(frame["yaw_deg"])
    dx, dy, dz = (point - base for point, base in zip(xyz(row[TRANSFORM]["translation"]),
                                                     frame["origin_cm"], strict=True))
    rotate = prepend_yaw(row[TRANSFORM]["rotation"], sin(angle / 2), cos(angle / 2))
    return {"id": part_id(row["id"]), "fields": {
        "objectId": row["objectId"], "at_cm": [cos(angle) * dx - sin(angle) * dy,
                                               sin(angle) * dx + cos(angle) * dy, dz],
        "rotation_xyzw": [rotate[axis] for axis in "xyzw"], "scale": xyz(row[TRANSFORM]["scale3D"]),
        **{key: row[key] for key in ("zone", "role") if key in row},
    }}


def export(args):
    from .inspect_project import read_project

    if (not isinstance(args.name, str) or not args.name or args.origin_cm is None or args.yaw_deg is None
            or not all(map(finite, args.origin_cm)) or not finite(args.yaw_deg)):
        _fail("invalid_assembly_frame", "Supply a name, finite --origin-cm XYZ and finite --yaw-deg.",
              path=args.project, status=cli.USAGE)
    if args.offset or args.terrain or getattr(args, "save_selection", None):
        _fail("invalid_assembly_arguments", "Save the full selection without pagination or a separate terrain/selection output.",
              status=cli.USAGE)
    project, revision = read_project(args.project)
    if project["schema"] != 2:
        _fail("legacy_assembly_project", "Migrate to native game space before exporting.", path=args.project)
    expected = getattr(args, "expect_project_sha256", None)
    if expected is not None and expected.lower() != revision:
        _fail("revision_conflict", "The source project changed after inspection.", path=args.project, status=cli.FAILED)
    geometry = None
    diagnostics = []
    if args.meshes:
        try:
            geometry = load_placement_geometry(args.meshes, args.base_level)
        except cli.CliError as exc:
            if exc.exit_code != cli.RESOURCE:
                raise
            diagnostics.append({**exc.diagnostic, "severity": "warning"})
    rows = _select(args, project, revision, geometry)
    if not 1 <= len(rows) <= MAX_GENERATED_PLACEMENTS:
        _fail("assembly_selection_size", f"Export from 1 to {MAX_GENERATED_PLACEMENTS} parts.", path=args.project)
    profile = load_json(args.profile)
    for row in rows:
        if reason := _protect(row, project, profile):
            _fail("protected_assembly_part", f"Cannot extract {row['id']!r}: {reason}.",
                  id=row["id"], path=args.project)
    frame = {"origin_cm": args.origin_cm, "yaw_deg": args.yaw_deg}
    parts = [local_part(row, frame) for row in rows]
    assemblies = {args.name: parts}
    normalized = parse_assemblies(assemblies, args.project)
    source = project.get("import_source")
    source_hash = source.get("pugc_sha256") if isinstance(source, dict) else None
    record_indices = Counter(row[SOURCE_INDEX] for row in project["instances"]
                             if "game_original" in row and type(row.get(SOURCE_INDEX)) is int and row[SOURCE_INDEX] >= 0)
    provenance = {"project_sha256": revision, "source_pugc_sha256": source_hash if is_sha256(source_hash) else None,
                  "selection_sha256": selection_sha256(rows),
                  "part_ids": [{"source_id": row["id"], "part_id": part["id"],
                                **({"record_index": row[SOURCE_INDEX]} if is_sha256(source_hash)
                                   and "game_original" in row and type(row.get(SOURCE_INDEX)) is int
                                   and record_indices[row[SOURCE_INDEX]] == 1 else {})}
                               for row, part in zip(rows, parts, strict=True)]}
    template = {"schema": ASSEMBLY_SCHEMA, "coordinate_space": SPACE, "name": args.name, "assemblies": assemblies,
                "frame": frame, "frame_sha256": _sha({"coordinate_space": SPACE, **frame}),
                "definition_sha256": _sha(assemblies), "provenance": provenance}
    payload = json_bytes(template)
    if len(payload) > MAX_REQUEST_BYTES:
        _fail("assembly_size_limit", "The portable template exceeds the authoring byte limit.", path=args.project)
    method = "pivots"
    local = [part["fields"]["at_cm"] for part in parts]
    lows, highs = local, local
    if geometry:
        from .placement_geometry import world_vertices

        try:
            bounds = []
            for _, row in normalized[args.name]:
                points = world_vertices(geometry.mesh(row), row[TRANSFORM])
                bounds.append((points.min(0).tolist(), points.max(0).tolist()))
            lows, highs = zip(*bounds, strict=True)
            method = "mesh_aabb"
        except cli.CliError as exc:
            if exc.exit_code != cli.RESOURCE:
                raise
            diagnostics.append({**exc.diagnostic, "severity": "warning"})
    size = [round(max(row[i] for row in highs) - min(row[i] for row in lows), 3) for i in range(3)]
    budget = budget_rows(rows, profile, [row["zone"] for row in rows])[0]
    chosen = Path(args.save_assembly)
    if chosen.suffix.lower() != ".json" or chosen.name.lower().endswith(".pugc.json"):
        _fail("invalid_assembly_output", "Use a new JSON filename that is not a map receipt.", path=chosen)
    if chosen.exists() or chosen.is_symlink():
        _fail("assembly_output_exists", "Refusing to overwrite an existing file.", path=chosen, status=cli.FAILED)
    dest, = output_paths((chosen,), inputs=(args.project, args.profile, args.meshes, args.base_level, args.selection_file,
                                           args.source_ref, *_import_sources(project)))
    with lock_outputs((dest,)):
        if dest.exists():
            _fail("assembly_output_exists", "Refusing to overwrite an existing file.", path=dest, status=cli.FAILED)
        atomic_write(dest, payload)
    data = {"assembly": args.name, "parts": len(parts), "size_cm": size, "bounds_method": method,
            "copy_weight": budget["weight"], "project_sha256": revision,
            "source_pugc_sha256": provenance["source_pugc_sha256"],
            "selection_sha256": provenance["selection_sha256"], "definition_sha256": template["definition_sha256"],
            "examples": [part["id"] for part in parts[:3]]}
    return cli.response(data, artifacts={"assembly": dest}, diagnostics=diagnostics)


def read_template(path):
    """Verify a portable envelope, returning the ordinary definition and its history."""
    template = _decoded_file(path)
    keys = {"schema", "coordinate_space", "name", "assemblies", "frame", "frame_sha256", "definition_sha256", "provenance"}
    if (not isinstance(template, dict) or template.keys() != keys or template["schema"] != ASSEMBLY_SCHEMA
            or template["coordinate_space"] != SPACE or not isinstance(template["name"], str) or not template["name"]
            or not isinstance(template["assemblies"], dict) or set(template["assemblies"]) != {template["name"]}):
        _fail("invalid_assembly_template", "Expected one named static assembly from inspect.", path=path)
    frame = template["frame"]
    if (not isinstance(frame, dict) or frame.keys() != {"origin_cm", "yaw_deg"}
            or not isinstance(frame["origin_cm"], list) or len(frame["origin_cm"]) != 3
            or not all(map(finite, frame["origin_cm"])) or not finite(frame["yaw_deg"])
            or _sha({"coordinate_space": SPACE, **frame}) != template["frame_sha256"]):
        _fail("assembly_frame_changed", "The assembly frame differs from its recorded hash.", path=path)
    name = template["name"]
    parts = template["assemblies"][name]
    if (not isinstance(parts, list) or not 1 <= len(parts) <= MAX_GENERATED_PLACEMENTS
            or not all(isinstance(part, dict) and part.keys() == {"id", "fields"}
                       and isinstance(part["fields"], dict) and part["fields"].keys() <= PART_FIELDS for part in parts)):
        _fail("invalid_assembly_template", "Expected native static parts without foreign data.", path=path)
    parse_assemblies(template["assemblies"], path)
    if _sha(template["assemblies"]) != template["definition_sha256"]:
        _fail("assembly_definition_changed", "The definition differs from the recorded hash.", path=path)
    provenance = template["provenance"]
    if (not isinstance(provenance, dict)
            or provenance.keys() != {"project_sha256", "source_pugc_sha256", "selection_sha256", "part_ids"}
            or not all(is_sha256(provenance.get(key)) for key in ("project_sha256", "selection_sha256"))
            or provenance["source_pugc_sha256"] is not None and not is_sha256(provenance["source_pugc_sha256"])
            or not isinstance(provenance["part_ids"], list) or len(provenance["part_ids"]) != len(parts)):
        _fail("invalid_assembly_provenance", "Expected source and selection identity for the definition.", path=path)
    for mapping, part in zip(provenance["part_ids"], parts, strict=True):
        if (not isinstance(mapping, dict) or mapping.keys() - {"source_id", "part_id", "record_index"}
                or not isinstance(mapping.get("source_id"), str) or not mapping["source_id"]
                or mapping.get("part_id") != part["id"] or part_id(mapping["source_id"]) != part["id"]
                or ("record_index" in mapping and
                    (type(mapping["record_index"]) is not int or mapping["record_index"] < 0))):
            _fail("invalid_assembly_provenance", "Source IDs and native part IDs do not agree.", path=path)
    return name, parts, {**provenance, "frame": frame, "frame_sha256": template["frame_sha256"],
                         "definition_sha256": template["definition_sha256"]}


def include(request, paths):
    """Resolve explicit files once. The canonical recipe never relies on a locator."""
    if not isinstance(request, dict):
        return request, {}
    if "assemblies" in request and not isinstance(request["assemblies"], dict):
        return request, {}  # The authoring validator reports the malformed envelope.
    definitions = dict(request.get("assemblies", {}))
    history = {}
    total = sum(len(parts) for parts in definitions.values() if isinstance(parts, list))
    for path in paths:
        name, parts, provenance = read_template(path)
        if name in definitions:
            _fail("assembly_name_conflict", f"An assembly named {name!r} is already defined.", path=path)
        total += len(parts)
        if total > MAX_GENERATED_PLACEMENTS:
            _fail("assembly_part_limit", "The merged recipe defines too many assembly parts.", path=path)
        definitions[name] = parts
        history[name] = provenance
    merged = {**request, "assemblies": definitions}
    encoded = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_REQUEST_BYTES:
        _fail("assembly_recipe_size_limit", "The merged native recipe is larger than 4 MiB.")
    return merged, history


def validate_included(assemblies, history, profile, allowed_ids, path):
    allowed = set(allowed_ids) if allowed_ids is not None else None
    for name in history:
        for part in assemblies[name]:
            oid = part["fields"]["objectId"]
            model = profile["objects"].get(str(oid), {})
            if model.get("type") != "Prop" or allowed is not None and oid not in allowed:
                _fail("assembly_model_not_allowed", f"Model {oid} in assembly {name!r} is not an allowed static prop.",
                      id=part["id"], path=path, field="assemblies")
