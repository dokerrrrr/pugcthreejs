"""A read-only projection of schema-2 projects and reversible, addressed static edits.

The Toolkit project remains authoritative. No scene-only metadata is written to it.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from . import cli_protocol as cli
from .game_space import PROJECT_SCHEMA, SPACE, TRANSFORM
from .resources import PROFILE
from .source_ref import SOURCE_INDEX, is_sha256, source_ref
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import finite, project_errors

SCENE = "pugc-scene/1"
PATCH = "pugc-scene-patch/1"
FIELDS = {"at_cm": ("translation", "xyz"), "rotation_xyzw": ("rotation", "xyzw"),
          "scale": ("scale3D", "xyz")}


def _pairs(items):
    out = {}
    for key, value in items:
        if key in out:
            raise ValueError(f"Duplicate JSON key {key!r}.")
        out[key] = value
    return out


def _constant(token):
    raise ValueError(f"Not a finite JSON number: {token}.")


def _parse(data):
    return json.loads(data, object_pairs_hook=_pairs, parse_constant=_constant), sha256(data).hexdigest()


def _read(path):
    return _parse(Path(path).read_bytes())


def _fail(code, message, *, status=cli.INVALID, action="Read the scene from the exact base and correct the input."):
    raise cli.CliError(status, code, message, action)


def _exact(actual, expected):
    # Distinguish JSON booleans from numbers (and do not downcast integer coordinates).
    return json.dumps(actual, sort_keys=True, allow_nan=False, ensure_ascii=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False, ensure_ascii=False)


def _protected(entry, profile, protected):
    key, original = entry["id"], entry.get("game_original", {})
    if key in protected:
        return "approved_road_or_opaque"
    if (profile["objects"].get(str(entry["objectId"]), {}).get("type") != "Prop"
            or original.get("deviceIndex", -1) != -1):
        return "unknown_or_nonstatic"
    return None


def project_scene(project, digest, profile, profile_digest):
    """Project validated authoring data. A source index is never recovered by guessing."""
    problems = project_errors(project)
    if problems:
        _fail("invalid_project", problems[0])
    if project["schema"] != PROJECT_SCHEMA:
        _fail("unsupported_project", "Scene IR requires a native schema-2 project.",
              action="Migrate the legacy project with pugc migrate to a separate file.")
    provenance = project.get("import_source")
    import_digest = provenance.get("pugc_sha256") if isinstance(provenance, dict) else None
    if provenance is not None and not is_sha256(import_digest):
        _fail("source_ref_unconfirmed", "This import has no confirmed source SHA.",
              action="Re-import the original map with the current Toolkit.")
    if import_digest:
        import_digest = import_digest.lower()
    protected = {*project.get("opaque_instances", ()), *project.get("approved_road", {})}
    placements, indices = [], set()
    for entry in project["instances"]:
        key = entry["id"]
        ref = None
        if "game_original" in entry or SOURCE_INDEX in entry:
            index = entry.get(SOURCE_INDEX)
            if (not import_digest or "game_original" not in entry or type(index) is not int or index < 0):
                _fail("source_ref_unconfirmed", f"Unconfirmed source record for {key!r}.",
                      action="Re-import the original map with the current Toolkit.")
            if index in indices:
                _fail("ambiguous_source_ref", f"More than one placement claims source index {index}.")
            indices.add(index)
            ref = source_ref(import_digest, index)
        reason = _protected(entry, profile, protected)
        transform = entry[TRANSFORM]
        placements.append({"key": key, "placement_id": key, "asset_ref": {"objectId": entry["objectId"]},
                           "source_ref": ref, "readonly_reason": reason, "assembly": entry["assembly"],
                           "zone": entry["zone"], **({"role": entry["role"]} if "role" in entry else {}),
                           **{field: [transform[native][axis] for axis in axes]
                              for field, (native, axes) in FIELDS.items()}})
    return {"schema": SCENE, "project_sha256": digest, "coordinate_space": SPACE,
            "profile": {"id": profile["id"], "revision": profile["revision"], "sha256": profile_digest},
            "source_pugc_sha256": import_digest, "placements": placements}


def lower_patch(project, snapshot, patch):
    """Materialize a fresh project; validate the snapshot against the base *before* calling this."""
    if (not isinstance(patch, dict) or set(patch) != {"schema", "coordinate_space", "base_sha256", "changes"}
            or patch["schema"] != PATCH or patch["coordinate_space"] != SPACE
            or not isinstance(patch["changes"], list)):
        _fail("invalid_scene_patch", f"Expected {PATCH}, {SPACE}, base_sha256 and a changes array.")
    if patch["base_sha256"] != snapshot["project_sha256"]:
        _fail("revision_conflict", "Patch belongs to a different project revision.", status=cli.FAILED)
    out = deepcopy(project)
    lookup = {item["key"]: (item, entry) for item, entry in zip(snapshot["placements"], out["instances"], strict=True)}
    seen = set()
    for i, change in enumerate(patch["changes"]):
        if (not isinstance(change, dict) or set(change) - {"key", "source_ref", "set"}
                or not isinstance(change.get("key"), str) or not isinstance(change.get("set"), dict)
                or not change["set"] or not set(change["set"]) <= FIELDS.keys()):
            _fail("invalid_scene_patch", f"Invalid changes[{i}]; supply key, optional source_ref and a nonempty set.")
        key = change["key"]
        if key in seen:
            _fail("duplicate_key", f"Duplicate patch target {key!r}; combine its changes.")
        if key not in lookup:
            _fail("unknown_key", f"No placement with key {key!r}.")
        seen.add(key)
        item, entry = lookup[key]
        if not _exact(change.get("source_ref"), item["source_ref"]):
            _fail("source_ref_mismatch", f"Source reference does not match the observed placement {key!r}.",
                  status=cli.FAILED)
        if item["readonly_reason"] is not None:
            _fail("protected_placement", f"Cannot edit {key!r}: {item['readonly_reason']}.")
        for field, values in change["set"].items():
            native, axes = FIELDS[field]
            if not isinstance(values, list) or len(values) != len(axes) or not all(map(finite, values)):
                _fail("invalid_scene_patch", f"changes[{i}].set.{field} requires {len(axes)} finite numbers.")
            # Update components in situ; preserve unknown children *inside* the transform and vectors.
            entry[TRANSFORM][native].update(zip(axes, values, strict=True))
    return out


def add_arguments(commands):
    root = commands.add_parser("scene-ir", help="Read a versioned scene or lower addressed static transform edits")
    sub = root.add_subparsers(dest="ir_action", required=True)
    from . import scene_overrides, scene_views
    scene_overrides.add_arguments(sub)
    scene_views.add_arguments(sub)
    read = sub.add_parser("read", help="Project an immutable schema-2 JSON base into a separate scene snapshot")
    lower = sub.add_parser("lower", help="Validate a snapshot and patch and write a new Toolkit project")
    for parser in (read, lower):
        parser.add_argument("project", type=Path)
        parser.add_argument("--out", type=Path, required=True)
    lower.add_argument("scene", type=Path)
    lower.add_argument("patch", type=Path)


def run(args):
    from .ugc_project import check_project_output, _import_sources

    if args.ir_action == "replay":
        from . import scene_overrides
        return scene_overrides.run(args)
    if args.ir_action in ("session", "view", "plan"):
        from . import scene_views
        return scene_views.run(args)
    try:
        base_bytes = Path(args.project).read_bytes()
        base, digest = _parse(base_bytes)
        profile, profile_digest = _read(PROFILE)
        observed = project_scene(base, digest, profile, profile_digest)
        lower = args.ir_action == "lower"
        inputs = (args.project, PROFILE, *_import_sources(base),
                  *((args.scene, args.patch) if lower else ()))
        dest, = output_paths([args.out], inputs=inputs)
        # These commands only create authoring JSON, never a map or its receipt.
        if dest.suffix.lower() != ".json" or dest.name.lower().endswith(".pugc.json"):
            _fail("invalid_scene_output", "Choose a .json destination that is not a map receipt.")
        warnings = []
        if lower:
            saved, _ = _read(args.scene)
            patch, _ = _read(args.patch)
            if not isinstance(saved, dict) or saved.get("schema") != SCENE:
                _fail("unsupported_scene", f"Expected a {SCENE} snapshot.")
            if saved.get("project_sha256") != digest:
                _fail("revision_conflict", "The observed base project has changed.", status=cli.FAILED)
            if not _exact(saved, observed):
                _fail("scene_mismatch", "Scene does not match the current project, source IDs, units or profile.")
            generated = lower_patch(base, observed, patch)
            _, report = check_project_output(generated, profile)
            validated = cli.validation_response(report, args.project, "invalid_project")
            if not report["valid"]:
                if not args.json:
                    print(json.dumps(validated["diagnostics"], ensure_ascii=False))
                    return cli.INVALID
                return validated
            warnings = validated["diagnostics"]
            artifact = "project"
        else:
            generated, artifact = observed, "scene"
        encoded = base_bytes if lower and not patch["changes"] else json_bytes(generated)
        with lock_outputs((dest,)):
            atomic_write(dest, encoded)
        result = cli.response({"kind": artifact, "base_sha256": digest, "placements": len(observed["placements"]),
                               "sha256": sha256(encoded).hexdigest()}, artifacts={artifact: dest}, diagnostics=warnings)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.project, code="invalid_scene_input")
    if args.json:
        return result
    print(json.dumps(result["diagnostics"] if result["exit_code"] else result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
