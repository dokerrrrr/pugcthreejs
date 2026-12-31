"""Validate and apply a revision-bound list of instance edits."""
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
import json
from math import cos, prod, radians, sin
from pathlib import Path
import re

from . import cli_protocol as cli, transform_set
from .game_space import HORIZONTAL_AXES, TRANSFORM, prepend_yaw, transform_cm, transform_key
from .joint_refs import digest_valid, oriented, selector_error, vector
from .resources import PROFILE, load_placement_geometry
from .ugc_project import BuildValidationError, check_project_output, load_json, xyz
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import ZONES, finite, project_errors

TRANSFORMS = {
    "at_cm": ("translation", "xyz", 1),
    "at_m": ("translation", "xyz", 100),
    "rotation_xyzw": ("rotation", "xyzw", 1),
    "scale": ("scale3D", "xyz", 1),
}
METADATA = {"objectId", "assembly", "zone", "source", "role"}
DEFAULT_FIELDS = {"zone": "near", "rotation_xyzw": [0, 0, 0, 1], "scale": [1, 1, 1]}
MISSING = object()
MAX_GENERATED_PLACEMENTS = 10_000


def add_arguments(parser):
    parser.add_argument("project", type=Path, help="Editable game-space or legacy project")
    parser.add_argument("request", type=cli.request_path, help="Batch request path or '-' for standard input")
    parser.add_argument("--dry-run", action="store_true", help="Validate and list changes without writing")
    parser.add_argument("--profile", default=PROFILE, help="Placement profile used to validate the resulting map")
    parser.add_argument("--meshes", type=Path, help="Mesh ZIP for relative placement")
    parser.add_argument("--base-level", type=Path, help="Local verified island GLB")
    parser.add_argument("--allowed-ids", nargs="*", type=int, help="Restrict catalog object IDs")


def _invalid(path, field, message, *, instance_id=None):
    raise cli.CliError(cli.INVALID, "invalid_edit", message, "Correct the batch request and retry.",
                       path=path, field=field, instance_id=instance_id)


def parse_request(request, path):
    if not isinstance(request, dict) or request.keys() != {"schema", "base_sha256", "operations"}:
        _invalid(path, "request", "Expected exactly schema, base_sha256 and operations.")
    if type(request["schema"]) is not int or request["schema"] != 1:
        _invalid(path, "schema", "Expected batch request schema 1.")
    digest = request["base_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        _invalid(path, "base_sha256", "Expected a 64-digit SHA-256 of the current project file.")
    if not isinstance(request["operations"], list):
        _invalid(path, "operations", "Expected an array of operations.")
    return digest.lower(), request["operations"]


def _triple(values):
    return isinstance(values, list) and len(values) == 3 and all(map(finite, values))


def _array_axes(op, path, label):
    required = {"op", "id", "fields", "axes"}
    if not required <= op.keys() or op.keys() - required - {"support"}:
        _invalid(path, label, "An array requires op, id, fields and axes, with optional support.")
    if "support" in op and op["support"] not in ("terrain", "water"):
        _invalid(path, f"{label}.support", "Expected terrain or water.")
    prefix, fields, axes = op["id"], op["fields"], op["axes"]
    if not isinstance(prefix, str) or not prefix:
        _invalid(path, f"{label}.id", "Expected a nonempty placement ID prefix.")
    if not isinstance(fields, dict) or not _triple(fields.get("at_cm")):
        _invalid(path, f"{label}.fields.at_cm", "Expected a game XYZ origin in centimetres.")
    if not isinstance(axes, list) or not 1 <= len(axes) <= 3:
        _invalid(path, f"{label}.axes", "Expected one to three array axes.")
    for index, axis in enumerate(axes):
        if (not isinstance(axis, dict) or axis.keys() != {"count", "step_cm"}
                or type(axis["count"]) is not int or axis["count"] < 1 or not _triple(axis["step_cm"])):
            _invalid(path, f"{label}.axes[{index}]", "Expected a positive integer count and XYZ step_cm.")
    return axes


def _array_operations(op, axes, label):
    prefix, fields = op["id"], op["fields"]
    for indices in product(*(range(axis["count"]) for axis in axes)):
        point = list(fields["at_cm"])
        for step_index, axis in zip(indices, axes, strict=True):
            point = [start + step_index * step for start, step in zip(point, axis["step_cm"], strict=True)]
        key = "-".join([prefix, *map(str, indices)])
        origin = {"operation": label, "array_indices": list(indices)}
        yield label, {"op": "add", "id": key, "fields": {**fields, "at_cm": point}}, origin
        if "support" in op:
            yield label, {"op": "seat", "id": key, "support": op["support"]}, origin


def _assembly_placement(op, assemblies, path, label):
    required = {"op", "id", "assembly", "at_cm"}
    if not required <= op.keys() or op.keys() - required - {"yaw_deg"}:
        _invalid(path, label, "A copy requires op, id, assembly and at_cm, with optional yaw_deg.")
    if not isinstance(op["id"], str) or not op["id"]:
        _invalid(path, f"{label}.id", "Expected a nonempty copy ID.")
    name = op["assembly"]
    if not isinstance(name, str) or name not in assemblies:
        _invalid(path, f"{label}.assembly", "Select a named local assembly.")
    if not _triple(op["at_cm"]):
        _invalid(path, f"{label}.at_cm", "Expected a game XYZ origin in centimetres.")
    if not finite(op.get("yaw_deg", 0)):
        _invalid(path, f"{label}.yaw_deg", "Expected a finite game yaw.")
    return assemblies[name]


def _assembly_operations(op, parts, label):
    x, y, z = op["at_cm"]
    angle = radians(op.get("yaw_deg", 0))
    sine, cosine = sin(angle), cos(angle)
    half_sine, half_cosine = sin(angle / 2), cos(angle / 2)
    for part_path, part in parts:
        local = part[TRANSFORM]
        dx, dy, dz = xyz(local["translation"])
        rotation = prepend_yaw(local["rotation"], half_sine, half_cosine)
        fields = {key: value for key, value in part.items() if key in METADATA}
        fields.update(assembly=op["id"], at_cm=[x + cosine * dx - sine * dy, y + sine * dx + cosine * dy, z + dz],
                      rotation_xyzw=[rotation[axis] for axis in "xyzw"], scale=xyz(local["scale3D"]))
        key = f"{op['id']}/{part['id']}"
        if "attachment" in part:
            attachment = part["attachment"]
            fields.pop("at_cm")
            target = {**attachment["to"], "id": f"{op['id']}/{attachment['to']['id']}"}
            expanded = {**attachment, "op": "attach", "id": key, "fields": fields, "to": target}
        else:
            expanded = {"op": "add", "id": key, "fields": fields}
        yield part_path, expanded, {"operation": label, "part": part_path}


def _repeat_ops(prefix, stations, assemblies, profile_part, label):
    for index, variant, point, yaw, coordinate, offset in stations:
        copy = {"id": f"{prefix}-{index}", "at_cm": point, "yaw_deg": yaw}
        for path, op, origin in _assembly_operations(copy, assemblies[variant], label):
            part = op["id"].rsplit("/", 1)[1]
            if part == profile_part:
                op["fields"]["at_cm"][2] += offset
            yield path, op, {**origin, "slot": index, "variant": variant, "part_id": part, **coordinate}


def _scatter_parts(parts, geometry, profile, path, label):
    """Resolve local attachment pivots before computing rigid scatter footprints."""
    if not any("attachment" in part for _, part in parts):
        return parts
    copy = {"id": "scatter-local", "at_cm": [0, 0, 0]}
    local = {}
    for part_path, placement, _ in _assembly_operations(copy, parts, label):
        if placement["op"] == "attach":
            _binding_operation(placement, local, geometry, part_path, path, (), TRANSFORM, {}, profile)
        else:
            _apply_operation(local, placement, part_path, path, (), TRANSFORM, {})
    return [(part_path, local[f"{copy['id']}/{part['id']}"]) for part_path, part in parts]


def _scatter_ops(op, stations, parts, label):
    from .scatter_layout import ALGORITHM

    name = op["assembly"]
    for slot, point, yaw, attempt in stations:
        copy = {"id": f"{op['id']}-{slot}", "at_cm": point, "yaw_deg": yaw}
        for path, placement, origin in _assembly_operations(copy, parts, label):
            yield path, placement, {**origin, "slot": slot, "variant": name, "algorithm": ALGORITHM,
                                    "scatter_seed": op["seed"], "attempt": attempt, "copy_at_cm": point,
                                    "copy_yaw_deg": yaw, "part_id": placement["id"].rsplit("/", 1)[1]}


def _expand_operations(operations, path, transform_field, assemblies, *, profile=None, allowed_ids=None,
                       meshes=None, base_level=None, geometry=None):
    from .scatter_layout import MAX_REQUEST_TRIALS, trial_budget

    if trial_budget(operations) > MAX_REQUEST_TRIALS:
        _invalid(path, "operations", f"Reserve at most {MAX_REQUEST_TRIALS} scatter trials per request.")
    generated = slots = 0
    for index, op in enumerate(operations):
        label = f"operations[{index}]"
        kind = op.get("op") if isinstance(op, dict) else None
        if kind == "array":
            if transform_field != TRANSFORM:
                _invalid(path, label, "Migrate the project to game space before using an array.")
            axes = _array_axes(op, path, label)
            generated += prod(axis["count"] for axis in axes)
            expanded, limit_field = _array_operations(op, axes, label), f"{label}.axes"
        elif kind == "repeat" and assemblies is not None:
            from .repeat_layout import plan
            if transform_field != TRANSFORM:
                _invalid(path, label, "Migrate the project to game space before repeating an assembly.")
            try:
                n, stations, profile_part = plan(op, {name: {part["id"] for _, part in parts}
                                                      for name, parts in assemblies.items()},
                                                 budget=MAX_GENERATED_PLACEMENTS - slots)
                slots += n
            except ValueError as exc:
                _invalid(path, label, str(exc))
            active = {variant for _, variant, *_ in stations}
            if profile_part is not None and any(
                    part["id"] == profile_part and "attachment" in part
                    for variant in active for _, part in assemblies[variant]):
                _invalid(path, f"{label}.profile.part", "Use offset_z_cm on a part with an explicit local at_cm.")
            generated += sum(len(assemblies[variant]) for _, variant, *_ in stations)
            expanded = _repeat_ops(op["id"], stations, assemblies, profile_part, label)
            limit_field = label
        elif kind == "scatter" and assemblies is not None:
            from .scatter_layout import plan, spec

            if transform_field != TRANSFORM:
                _invalid(path, label, "Migrate the project to game space before scattering an assembly.")
            try:
                spec(op, assemblies)
            except ValueError as exc:
                _invalid(path, label, str(exc))
            requested = op["count"] * len(assemblies[op["assembly"]])
            if generated + requested > MAX_GENERATED_PLACEMENTS:
                _invalid(path, label, f"One request can generate up to {MAX_GENERATED_PLACEMENTS} placements.")
            generated += requested
            if geometry is None:
                geometry = load_placement_geometry(meshes, base_level)
            name = op["assembly"]
            parts = _scatter_parts(assemblies[name], geometry, profile, path, label)
            stations = plan(op, {name: parts}, geometry, profile, allowed_ids, path=path, label=label)
            expanded, limit_field = _scatter_ops(op, stations, assemblies[op["assembly"]], label), label
        elif kind == "place_assembly" and assemblies is not None:
            if transform_field != TRANSFORM:
                _invalid(path, label, "Migrate the project to game space before placing an assembly.")
            parts = _assembly_placement(op, assemblies, path, label)
            generated += len(parts)
            expanded, limit_field = _assembly_operations(op, parts, label), label
        else:
            yield label, op, {"operation": label}
            continue
        if generated > MAX_GENERATED_PLACEMENTS:
            _invalid(path, limit_field, f"One request can generate up to {MAX_GENERATED_PLACEMENTS} placements.")
        yield from expanded


def _updated(entry, fields, error, transform_field):
    updated = {**entry, transform_field: dict(entry[transform_field])}
    if "yaw_deg" in fields:
        yaw = fields["yaw_deg"]
        if transform_field == "transform" or not finite(yaw) or "rotation_xyzw" in fields:
            error("yaw_deg", "Expected a finite game yaw without rotation_xyzw.")
        rotation = transform_cm((0, 0, 0), yaw)["rotation"]
        fields = {**{key: value for key, value in fields.items() if key != "yaw_deg"},
                  "rotation_xyzw": [rotation[axis] for axis in "xyzw"]}
    for field, value in fields.items():
        if ((field == "at_m" and transform_field != "transform") or
                (field == "at_cm" and transform_field == "transform")):
            error(field, "Use game at_cm for schema 2 and authoring at_m for schema 1.")
        if field in TRANSFORMS:
            name, axes, ratio = TRANSFORMS[field]
            if (not isinstance(value, list) or len(value) != len(axes)
                    or not all(finite(component) and finite(component * ratio) for component in value)):
                error(field, f"Expected {len(axes)} finite numeric components.")
            coordinates = {axis: component * ratio for axis, component in zip(axes, value, strict=True)}
            transform = updated[transform_field]
            transform[name] = {**transform.get(name, {}), **coordinates}
        elif field == "objectId" and type(value) is int:
            updated[field] = value
        elif field == "zone" and value in ZONES:
            updated[field] = value
        elif field in {"assembly", "source", "role"} and isinstance(value, str) and value:
            updated[field] = value
        elif field in {"source", "role"} and value is None:
            updated.pop(field, None)
        else:
            error(field, f"Invalid value for {field}.")
    return updated


def parse_assemblies(request, path):
    if not isinstance(request, dict):
        _invalid(path, "assemblies", "Expected an object of named assemblies.")
    assemblies = {}
    for name, parts in request.items():
        label = f"assemblies[{json.dumps(name, ensure_ascii=False)}]"
        if not name or not isinstance(parts, list) or not parts:
            _invalid(path, label, "Each named assembly requires at least one part.")
        ids = set()
        normalized = []
        for index, part in enumerate(parts):
            part_path = f"{label}[{index}]"
            if (not isinstance(part, dict) or not {"id", "fields"} <= part.keys()
                    or part.keys() - {"id", "fields", "attach"}):
                _invalid(path, part_path, "Expected a part with id, fields and optional attach.")
            key, fields = part["id"], part["fields"]
            if not isinstance(key, str) or not key or "/" in key or key in ids:
                _invalid(path, f"{part_path}.id", "Expected a unique nonempty local ID without '/'.",
                         instance_id=key if isinstance(key, str) else None)
            attached = "attach" in part
            if (not isinstance(fields, dict) or "objectId" not in fields or ("at_cm" in fields) == attached
                    or {"assembly", "at_m"} & fields.keys()):
                _invalid(path, f"{part_path}.fields", "Expected objectId and exactly one local at_cm or attach.")
            metadata = {"id": key, TRANSFORM: transform_cm((0, 0, 0))}
            if attached:
                attachment = part["attach"]
                if not isinstance(attachment, dict):
                    _invalid(path, f"{part_path}.attach", "Expected a local attachment object.")
                if attachment.keys() & {"op", "id", "fields"}:
                    _invalid(path, f"{part_path}.attach", "Local attachment has no op, id or fields keys.")
                _binding_spec({**attachment, "op": "attach", "id": key, "fields": {**fields, "assembly": name}},
                              path, f"{part_path}.attach")
                if attachment["to"]["id"] not in ids:
                    _invalid(path, f"{part_path}.attach.to.id", "Reference a previous part of this assembly.")
                metadata["attachment"] = attachment
            ids.add(key)

            def error(field, message):
                _invalid(path, f"{part_path}.fields.{field}", message, instance_id=key)

            normalized.append((part_path, _updated(metadata, fields, error, TRANSFORM)))
        assemblies[name] = normalized
    return assemblies


def _apply_operation(entries, op, label, path, original_ids, transform_field, origins):
    if not isinstance(op, dict):
        _invalid(path, label, "Expected an operation object.")
    kind, key = op.get("op"), op.get("id")
    if kind not in ("add", "update", "delete"):
        _invalid(path, f"{label}.op", "Expected add, update, delete, array, seat, place_relative, attach or span.")
    if not isinstance(key, str) or not key:
        _invalid(path, f"{label}.id", "Expected a nonempty stable instance ID.")
    fields_required = kind != "delete"
    if op.keys() != ({"op", "id", "fields"} if fields_required else {"op", "id"}):
        message = ("Put placement values such as objectId, at_cm and yaw_deg inside fields."
                   if fields_required else "A delete operation accepts only op and id.")
        _invalid(path, label, message, instance_id=key)
    if (key in entries) == (kind == "add"):
        message = "Instance already exists." if kind == "add" else "Instance does not exist."
        part = origins.get(key, {}).get("part")
        if part and part != label:
            _invalid(path, f"{part}.id", f"{message} Conflicting operation: {label}.", instance_id=key)
        _invalid(path, f"{label}.id", message, instance_id=key)
    if kind == "add" and key in original_ids:
        _invalid(path, f"{label}.id", "An original ID cannot be reused after deletion in the same batch.",
                 instance_id=key)
    if kind == "delete":
        del entries[key]
    else:
        fields = op["fields"]
        if not isinstance(fields, dict) or fields.keys() - (METADATA | TRANSFORMS.keys() | {"yaw_deg"}):
            _invalid(path, f"{label}.fields", "Expected an object containing supported fields.", instance_id=key)
        position = "at_m" if transform_field == "transform" else "at_cm"
        if kind == "add" and not {"objectId", position, "assembly"} <= fields.keys():
            _invalid(path, f"{label}.fields", f"Adding an instance requires objectId, {position} and assembly.",
                     instance_id=key)
        if kind == "add":
            defaults = DEFAULT_FIELDS if "yaw_deg" not in fields else {
                key: value for key, value in DEFAULT_FIELDS.items() if key != "rotation_xyzw"
            }
            fields = {**defaults, **fields}

        def error(field, message):
            _invalid(path, f"{label}.fields.{field}", message, instance_id=key)

        entries[key] = _updated(entries.get(key, {"id": key, transform_field: {}}), fields, error, transform_field)
    return key


def _changes(before, after, touched, transform_field):
    changes = []
    for key in dict.fromkeys(touched):
        prior, current = before.get(key), after.get(key)
        if prior == current:
            continue
        if prior is None or current is None:
            changes.append({"id": key, "change": "add" if prior is None else "delete", "fields": ["instance"]})
            continue
        fields = sorted(name for name in METADATA if prior.get(name, MISSING) != current.get(name, MISSING))
        fields.extend(f"{transform_field}.{name}" for name in ("translation", "rotation", "scale3D")
                      if prior[transform_field][name] != current[transform_field][name])
        changes.append({"id": key, "change": "update", "fields": fields})
    return changes


def edit(project_path, request_path, *, dry_run=False, profile=PROFILE, allowed_ids=None, geometry=None,
         meshes=None, base_level=None):
    try:
        request = cli.read_request(request_path)
    except ValueError as exc:
        _invalid(request_path, "request", str(exc))
    return edit_request(project_path, request, request_path=request_path, dry_run=dry_run,
                        profile=profile, allowed_ids=allowed_ids, geometry=geometry,
                        meshes=meshes, base_level=base_level)


def _geometry_operation(operation, entries, geometry, label, path, original_ids, transform_field, origins):
    from copy import deepcopy

    if transform_field != TRANSFORM:
        _invalid(path, label, "Migrate the project to game space before using relative operations.")
    kind, key = operation["op"], operation.get("id")
    support = operation.get("support")
    if support not in (None, "terrain", "water"):
        _invalid(path, f"{label}.support", "Expected terrain or water.")
    if kind == "seat":
        if operation.keys() != {"op", "id", "support"} or support is None or not isinstance(key, str) or key not in entries:
            _invalid(path, label, "Seat requires an existing ID and support.")
        entries[key] = deepcopy(entries[key])
        contact = geometry.seat(entries[key], support)
        return key, {"id": key, TRANSFORM: entries[key][TRANSFORM], "contact": contact}
    if operation.keys() - {"op", "id", "objectId", "anchor_id", "axis", "gap_cm", "support",
                           "assembly", "zone", "yaw_deg", "rotation_xyzw", "scale"}:
        _invalid(path, label, "Unexpected relative placement field.")
    anchor_id, axis, distance = (operation.get(name) for name in ("anchor_id", "axis", "gap_cm"))
    if axis not in HORIZONTAL_AXES:
        _invalid(path, f"{label}.axis", "Expected +X, -X, +Y or -Y.")
    if not isinstance(anchor_id, str) or anchor_id not in entries or not finite(distance):
        _invalid(path, label, "Expected an existing anchor and a finite gap_cm. Negative values embed the prop.")
    fields = {key: operation[key] for key in ("objectId", "assembly", "zone", "yaw_deg", "rotation_xyzw", "scale")
              if key in operation}
    normalized = {"op": "add", "id": key, "fields": {**fields, "at_cm": [0, 0, 0]}}
    _apply_operation(entries, normalized, label, path, original_ids, transform_field, origins)
    measure, contact = geometry.place_relative(entries[key], entries[anchor_id], axis, distance, support)
    return key, {"id": key, "anchor_id": anchor_id, TRANSFORM: entries[key][TRANSFORM],
                 "gap": measure, "contact": contact}


def _binding_spec(op, path, label):
    kind = op["op"]
    required = {"op", "id", "fields", "to", "from"}
    if kind == "span":
        required.add("stretch")
    allowed = ({"gap_cm", "offset_cm", "angle_tolerance_deg"} if kind == "attach" else {"tolerance_cm", "yaw_deg"})
    if not required <= op.keys() or op.keys() - required - allowed - {"mesh_sha256"}:
        _invalid(path, label, f"Missing required or unsupported {kind} fields.")
    fields = op["fields"]
    if (not isinstance(fields, dict) or not {"objectId", "assembly"} <= fields.keys()
            or {"at_cm", "at_m"} & fields.keys()):
        _invalid(path, f"{label}.fields", "Specify objectId and assembly, without explicit pivot coordinates.")
    if "mesh_sha256" in op and not digest_valid(op["mesh_sha256"]):
        _invalid(path, f"{label}.mesh_sha256", "Expected a lowercase SHA-256.")
    if kind == "attach":
        for field in ("to", "from"):
            if error := selector_error(op[field], addressed=field == "to"):
                _invalid(path, f"{label}.{field}", error)
        if "offset_cm" in op and not vector(op["offset_cm"]):
            _invalid(path, f"{label}.offset_cm", "Expected three finite local centimetres.")
        gap, angle = op.get("gap_cm", 0), op.get("angle_tolerance_deg", .5)
        if not finite(gap) or (gap != 0 and not oriented(op["to"])):
            _invalid(path, f"{label}.gap_cm", "A nonzero finite gap requires a target normal.")
        if not finite(angle) or not 0 <= angle <= 10:
            _invalid(path, f"{label}.angle_tolerance_deg", "Expected a tolerance from 0 to 10 degrees.")
        return
    if fields.keys() & {"yaw_deg", "rotation_xyzw"}:
        _invalid(path, f"{label}.fields", "Span computes game yaw; do not supply another rotation.")
    for field in ("to", "from"):
        values = op[field]
        if not isinstance(values, list) or len(values) != 2:
            _invalid(path, f"{label}.{field}", "Expected exactly two ordered reference points.")
        for i, value in enumerate(values):
            if error := selector_error(value, addressed=field == "to"):
                _invalid(path, f"{label}.{field}[{i}]", error)
    if op["to"][0]["id"] == op["to"][1]["id"]:
        _invalid(path, f"{label}.to", "Select two distinct supports.")
    stretch = op["stretch"]
    if (not isinstance(stretch, dict) or stretch.keys() != {"axis", "range"} or stretch["axis"] not in ("X", "Y", "Z")
            or not vector(stretch["range"], 2) or not 0 < stretch["range"][0] <= stretch["range"][1]):
        _invalid(path, f"{label}.stretch", "Expected an X, Y or Z stretch axis and positive ordered scale limits.")
    if stretch["axis"] == "Z":
        if not finite(op.get("yaw_deg")) or abs(op["yaw_deg"]) > 360:
            _invalid(path, f"{label}.yaw_deg", "Z stretch requires explicit fixed yaw_deg between -360 and 360.")
    elif "yaw_deg" in op:
        _invalid(path, f"{label}.yaw_deg", "Only Z stretch accepts fixed yaw_deg; horizontal span derives yaw.")
    tol = op.get("tolerance_cm", .1)
    if not finite(tol) or tol < 0:
        _invalid(path, f"{label}.tolerance_cm", "Expected a nonnegative finite centimetre tolerance.")


def _binding_operation(op, entries, geometry, label, path, original_ids, transform_field, origins, profile):
    from .joint_geometry import align, solve_span

    if transform_field != TRANSFORM:
        _invalid(path, label, "Migrate the project to game XYZ before binding native parts.")
    _binding_spec(op, path, label)
    targets = [op["to"]] if op["op"] == "attach" else op["to"]
    for target in targets:
        if target["id"] not in entries:
            _invalid(path, f"{label}.to", f"Reference an already placed target: {target['id']}.",
                     instance_id=target["id"])
    key = op["id"]
    normalized = {"op": "add", "id": key, "fields": {**op["fields"], "at_cm": [0, 0, 0]}}
    _apply_operation(entries, normalized, label, path, original_ids, transform_field, origins)
    item = entries[key]
    references = [entries[ref["id"]] for ref in targets]
    try:
        result = (align(op, item, references[0], geometry) if op["op"] == "attach"
                  else solve_span(op, item, references, geometry, profile))
    except cli.CliError as exc:
        if exc.diagnostic.get("field") is None:
            exc.diagnostic["field"] = label
        raise
    except ValueError as exc:
        _invalid(path, label, str(exc), instance_id=key)
    return key, result


def read_revision(path, wanted):
    original = Path(path).read_bytes()
    revision = sha256(original).hexdigest()
    if revision != wanted:
        raise cli.CliError(cli.FAILED, "revision_conflict", f"Expected {wanted}, found {revision}.",
                           "Run pugc --json inspect PROJECT --id ID for each affected placement, "
                           "prepare the request with data.project_sha256, and preview it again.",
                           path=path, field="base_sha256", expected_sha256=wanted, current_sha256=revision)
    return original


@dataclass
class PreparedEdit:
    project: dict
    payload: dict
    report: dict
    changes: list
    measurements: list
    selections: list
    support_observations: list


def prepare_edit(original, operations, *, request_path, profile, allowed_ids=None,
                 meshes=None, base_level=None, geometry=None, origins=None, assemblies=None):
    """Apply a plan to a private snapshot; all file publication belongs to the caller."""
    from .manual_reference import check_operations
    try:
        project = json.loads(original)
    except ValueError as exc:
        raise BuildValidationError({"valid": False, "errors": [str(exc)], "warnings": []}) from exc
    check_operations(project,operations,assemblies=assemblies)
    errors = project_errors(project)
    if errors:
        raise BuildValidationError({"valid": False, "errors": errors, "warnings": []})
    transform_field = transform_key(project)
    before = {row["id"]: row for row in project["instances"]}
    after = before.copy()
    touched, measurements, selections = [], [], []
    support_steps = []
    revision = sha256(original).hexdigest()
    track_origins = origins is not None or bool(assemblies)
    if origins is None:
        origins = {}
    for label, op, origin in _expand_operations(
            operations, request_path, transform_field, assemblies, profile=profile, allowed_ids=allowed_ids,
            meshes=meshes, base_level=base_level, geometry=geometry):
        if isinstance(op, dict) and op.get("op") == "transform_set":
            if transform_field != TRANSFORM:
                _invalid(request_path, label, "Migrate the project to game space before transforming a set.")
            keys, summary, geometry = transform_set.apply(op, after, path=request_path, label=label, revision=revision,
                                               approved=project.get("approved_road", {}), meshes=meshes,
                                               base_level=base_level, geometry=geometry)
            touched.extend(keys)
            selections.append(summary)
            if track_origins:
                for key in keys:
                    origins.setdefault(key, {})["last_operation"] = label
            continue
        if isinstance(op, dict) and op.get("op") in ("attach", "span"):
            if geometry is None:
                geometry = load_placement_geometry(meshes, base_level)
            key, measurement = _binding_operation(op, after, geometry, label, request_path,
                                                   before.keys(), transform_field, origins, profile)
            measurements.append(measurement)
        elif isinstance(op, dict) and op.get("op") in ("place_relative", "seat"):
            if geometry is None:
                geometry = load_placement_geometry(meshes, base_level)
            key, measurement = _geometry_operation(op, after, geometry, label, request_path,
                                                   before.keys(), transform_field, origins)
            measurements.append(measurement)
            if measurement["contact"] is not None:
                # The sample was measured at this operation, not on the final binary.
                # Preserve its geometry even if a later operation moves or replaces it.
                support_steps.append((label, key, after[key]["objectId"],
                                      deepcopy(after[key][TRANSFORM]), measurement["contact"]))
        else:
            key = _apply_operation(after, op, label, request_path, before.keys(), transform_field, origins)
        if track_origins:
            if op["op"] in ("add", "place_relative", "attach", "span"):
                origins[key] = origin
            elif op["op"] == "delete":
                origins.pop(key, None)
            elif key in origins and "last_operation" in origins[key]:
                origins[key]["last_operation"] = label
        touched.append(key)
        if key in project.get("approved_road", {}):
            previous, current = before[key], after.get(key)
            if current is None or any(previous[field] != current[field]
                                      for field in ("objectId", "zone", transform_field)):
                raise cli.CliError(cli.INVALID, "approved_road_changed", "The edit changes an approved road.",
                                   "Keep the approved road placement in this batch.",
                                   path=request_path, field=label, instance_id=key)
    changes = _changes(before, after, touched, transform_field)
    project["instances"] = list(after.values())
    payload, report = check_project_output(project, profile, allowed_ids)
    if not report["valid"]:
        raise BuildValidationError(report)
    observations = []
    for label, key, object_id, transform, contact in support_steps:
        final = after.get(key)
        if final is None:
            state = "deleted"
        elif (final["objectId"], final[TRANSFORM]) == (object_id, transform):
            state = "same_geometry"
        else:
            state = "changed_geometry"
        observations.append({"operation": label, "id": key, "objectId": object_id,
                             "at_cm": xyz(transform["translation"]), "surface": contact["surface"],
                             "samples": contact["samples"],
                             "min_height_cm": contact["min_height_cm"], "max_height_cm": contact["height_cm"],
                             "sampled_relief_cm": contact["height_cm"] - contact["min_height_cm"],
                             "bottom_offset_cm": contact["bottom_offset_cm"], "final_state": state})
    return PreparedEdit(project, payload, report, changes, measurements, selections, observations)


def edit_request(project_path, request, *, request_path=None, dry_run=False, profile=PROFILE, allowed_ids=None,
                 geometry=None, meshes=None, base_level=None, _original=None):
    revision, operations = parse_request(request, request_path)
    (path,) = output_paths((project_path,), inputs=(request_path, profile, meshes, base_level, *transform_set.inputs(operations)))
    with nullcontext() if dry_run else lock_outputs((path,)):
        original = _original if dry_run and _original is not None else read_revision(path, revision)
        try:
            plan = prepare_edit(original, operations, request_path=request_path, profile=load_json(profile),
                                allowed_ids=allowed_ids, geometry=geometry, meshes=meshes, base_level=base_level)
        except BuildValidationError as exc:
            return cli.validation_response(exc.report, path, "invalid_project")
        changes = plan.changes
        staged = json_bytes(plan.project) if changes else original
        if changes and not dry_run:
            atomic_write(path, staged)
        data = {
            "edit_status": "preview" if dry_run else "applied" if changes else "unchanged",
            "base_sha256": revision,
            "result_sha256": sha256(staged).hexdigest(),
            "changes": changes,
        }
        if plan.measurements:
            data.update(measurements=plan.measurements, coverage="complete")
        if plan.selections:
            data["selections"] = plan.selections
        return cli.validation_response(plan.report, path, "invalid_project", data=data,
                                       artifacts={"project": path} if changes and not dry_run else None)


def run(args):
    try:
        if getattr(args, "agent", False) and args.dry_run:
            from .recipe_diagnostics import read_authoring_request

            request, original, result = read_authoring_request("edit", args.project, args.request)
            if result is None:
                result = edit_request(args.project, request, request_path=args.request, dry_run=True,
                                      profile=args.profile, allowed_ids=args.allowed_ids, meshes=args.meshes,
                                      base_level=args.base_level, _original=original)
        else:
            result = edit(args.project, args.request, dry_run=args.dry_run, profile=args.profile,
                          allowed_ids=args.allowed_ids, meshes=args.meshes, base_level=args.base_level)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.project, code="invalid_edit")
        if result["exit_code"] == cli.RESOURCE:
            result["data"]["coverage"] = "partial"
    if args.json:
        return result
    print(json.dumps(result["data"] if result["exit_code"] == 0 else result["diagnostics"],
                     ensure_ascii=False, indent=2))
    if result["exit_code"] == 0 and result["diagnostics"]:
        import sys

        print(json.dumps(result["diagnostics"], ensure_ascii=False), file=sys.stderr)
    return result["exit_code"]
