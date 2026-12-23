"""Resume an explicit candidate and derive a guarded child through compose."""
from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
import re

from . import cli_protocol as cli
from .candidate import load_candidate, revision_resources
from .compose import compile_recipe
from .recipe_diagnostics import MAX_ROWS, _read, diagnose, pointer, problem
from .ugc_project import raw_with_receipt


def add_arguments(commands):
    resume = commands.add_parser("resume", help="Read and verify one explicit candidate")
    resume.add_argument("candidate", type=Path)
    resume.add_argument("--candidate-sha256")
    resume.add_argument("--pugc-sha256")
    resume.add_argument("--record-index", type=int)
    revise = commands.add_parser("revise", help="Compile a new candidate from a guarded recipe patch")
    revise.add_argument("candidate", type=Path)
    revise.add_argument("patch", type=cli.request_path)
    output = revise.add_mutually_exclusive_group(required=True)
    output.add_argument("--save-candidate", type=Path)
    output.add_argument("--suggest", type=Path, help="Save bounded, checked repair patches without creating a map")
    output.add_argument("--dry-run", action="store_true", help="Verify and show affected parts without saving a child")
    revise.add_argument("--meshes", type=Path)
    revise.add_argument("--base-level", type=Path)
    revise.add_argument("--profile", type=Path)


def _resume(args):
    item = load_candidate(args.candidate)
    manifest = item.manifest
    prior = item.report
    ref = (args.candidate_sha256, args.pugc_sha256, args.record_index)
    selection = None
    if any(value is not None for value in ref):
        if any(value is None for value in ref) or args.record_index < 0:
            raise cli.CliError(cli.USAGE, "invalid_arguments",
                               "A selection needs candidate SHA, map SHA and a nonnegative record index.",
                               "Pass --candidate-sha256, --pugc-sha256 and --record-index together.")
        if ref[:2] != (manifest["candidate_sha256"], manifest["pugc_sha256"]):
            raise cli.CliError(cli.FAILED, "candidate_selection_mismatch",
                               "The selection refers to a different candidate or map.",
                               "Select from evidence for this exact candidate.", path=args.candidate)
        receipt = json.loads(item.read("map.pugc.json"))
        if args.record_index >= len(receipt["instances"]):
            raise cli.CliError(cli.INVALID, "invalid_record_index", "No such record in this candidate.",
                               "Select a record index from the matching receipt.", path=item.file("map.pugc.json"))
        selection = {"id": receipt["instances"][args.record_index]["id"], "record_index": args.record_index,
                     "pugc_sha256": manifest["pugc_sha256"], "candidate_sha256": manifest["candidate_sha256"]}

    statuses = prior["data"].get("checks", [])
    problems = [row for row in statuses if row["status"] != "pass"]
    command = "publish CANDIDATE --out MAP.pugc" if not problems else "revise CANDIDATE PATCH --save-candidate NEW"
    data = {"name": item.directory.name, "candidate_sha256": manifest["candidate_sha256"],
            "parent_sha256": manifest["parent_sha256"], "pugc_sha256": manifest["pugc_sha256"],
            "publication": manifest["result"]["publication"], "original_exit_code": manifest["result"]["exit_code"],
            "changes": prior["data"].get("revision", prior["data"].get("changes", {})),
            "checks": {"total": len(statuses), "unresolved": len(problems),
                       "first": [{"id": row["id"], "status": row["status"]} for row in problems[:3]]},
            "next": "pugc --agent " + command}
    if context := item.context:
        data["intent"] = context["intent"]
        data["variant"] = context["variant"]
        data["protected_count"] = len(context.get("protect", []))
        data["camera_count"] = len(context.get("cameras", []))
        data["paths"] = {"project": "project.json", "checks": "checks.json" if statuses else None,
                         "recipe": "recipe.json", "context": "context.json"}
    if selection is not None:
        data["selection"] = selection
    return cli.response(data, artifacts={"candidate": item.directory})


def _decode_pointer(address):
    if not isinstance(address, str) or not address.startswith("/") or re.search(r"~(?![01])", address):
        raise ValueError("Expected an RFC 6901 pointer.")
    return tuple(part.replace("~1", "/").replace("~0", "~") for part in address[1:].split("/"))


def _key(container, segment):
    if isinstance(container, list) and re.fullmatch(r"0|[1-9][0-9]{0,8}", segment):
        return int(segment)
    return segment


def _exact(a, b):
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False)


def _error(path, parts, code, message, *, status=cli.INVALID):
    return cli.response(diagnostics=[problem(path, parts, code, message)], exit_code=status)


def _definition_address(recipe, edit):
    """Resolve a versioned named local part to an ordinary native recipe pointer."""
    from .assembly_extract import PART_FIELDS

    keys = {"assembly", "part", "field", "expect", "value"}
    if (not isinstance(edit, dict) or not keys <= edit.keys() or edit.keys() - keys - {"allow_shadowed"}
            or not all(isinstance(edit[key], str) and edit[key] for key in ("assembly", "part", "field"))
            or edit["field"] not in PART_FIELDS or type(edit.get("allow_shadowed", False)) is not bool):
        return None, "Use assembly, part, field, expect and value (optional allow_shadowed)."
    parts = recipe.get("assemblies", {}).get(edit["assembly"], [])
    for index, part in enumerate(parts if isinstance(parts, list) else ()):
        if isinstance(part, dict) and part.get("id") == edit["part"]:
            return ("assemblies", edit["assembly"], str(index), "fields", edit["field"]), None
    return None, "No part with that local ID in the inherited definition."


def _definition_impact(recipe, edit):
    """Find direct copies and explicit local overrides in their operation order."""
    from .repeat_layout import plan as repeat_plan
    from .scatter_layout import MAX_COPIES

    named = {}
    assembly, part = edit["assembly"], edit["part"]
    changed = edit["field"]
    fields = {changed} | ({"yaw_deg"} if changed == "rotation_xyzw" else set())
    for op in recipe["operations"]:
        kind, key = op.get("op"), op.get("id")
        if kind == "place_assembly" and op.get("assembly") == assembly:
            named[f"{key}/{part}"] = "target"
        elif kind == "repeat":
            variants = op.get("variants", [op.get("assembly")])
            if not isinstance(variants, list) or assembly not in variants:
                continue
            try:
                names = {name: {row["id"] for row in rows} for name, rows in recipe["assemblies"].items()}
                _, stations, _ = repeat_plan(op, names)
            except (ValueError, KeyError, TypeError, OverflowError):
                continue  # Invalid operations are diagnosed by the normal preflight.
            for slot, variant, *_ in stations:
                if variant == assembly:
                    named[f"{key}-{slot}/{part}"] = "target"
        elif kind == "scatter" and op.get("assembly") == assembly:
            count = op.get("count")
            if type(count) is int and 1 <= count <= MAX_COPIES:
                for slot in range(count):
                    named[f"{key}-{slot}/{part}"] = "target"
        elif kind == "delete" and key in named:
            named[key] = "excluded"
        elif (kind == "seat" and changed == "at_cm") or kind == "update" and op.get("fields", {}).keys() & fields:
            if named.get(key) == "target":
                named[key] = "shadowed"
        elif kind == "transform_set" and changed in {"at_cm", "rotation_xyzw"}:
            # A selector may match changed positions differently. Treat a non-exact
            # selection conservatively, rather than claiming a copy is unshadowed.
            selected = op.get("select", {}).get("ids")
            if not isinstance(selected, list) or not all(isinstance(key, str) for key in selected):
                selected = None
            for identity in named if selected is None else selected:
                if named.get(identity) == "target":
                    named[identity] = "shadowed"
    return {"assembly": edit["assembly"], "part": edit["part"], "field": changed,
            **{label: [key for key, status in named.items() if status == state]
               for label, state in (("targets", "target"), ("excluded", "excluded"), ("shadowed", "shadowed"))}}


def _merge_patch(parent, patch, path, *, impact=None):
    """Return (recipe, source addresses, only-ID set, error response)."""
    def bad(parts, text, code="invalid_patch", status=cli.INVALID):
        return None, None, None, _error(path, parts, code, text, status=status)

    if (not isinstance(patch, dict) or type(patch.get("schema")) is not int or patch["schema"] != 1
            or patch.keys() - {"schema", "append", "replace", "only", "repair_guard"} or not {"append", "replace"} & patch.keys()):
        return bad((), "Use schema 1 with append or replace, and optional only.")
    if any(not isinstance(patch.get(name, []), list) or len(patch.get(name, [])) > MAX_ROWS
           for name in ("append", "replace", "only")):
        return bad((), "Use arrays limited to 10000 entries for append, replace and only.")
    if not patch.get("append") and not patch.get("replace"):
        return bad((), "Supply at least one edit.")
    only = patch.get("only")
    if only is not None and (not all(isinstance(key, str) and key for key in only) or len(set(only)) != len(only)):
        return bad(("only",), "Choose distinct nonempty placement IDs.")
    recipe = deepcopy(parent)
    mapped = {}
    named_edits = []
    for index, edit in enumerate(patch.get("replace", [])):
        loc = ("replace", index)
        if isinstance(edit, dict) and "assembly" in edit:
            parts, error = _definition_address(recipe, edit)
            if error is not None:
                return bad((*loc, "part"), error, "definition_part_missing" if error.startswith("No part") else "invalid_patch")
            named_edits.append((loc, edit))
        else:
            if not isinstance(edit, dict) or edit.keys() != {"pointer", "expect", "value"}:
                return bad(loc, "Expected pointer, expect and value.")
            try:
                parts = _decode_pointer(edit["pointer"])
            except ValueError as exc:
                return bad((*loc, "pointer"), str(exc))
        if parts[0] not in {"operations", "assemblies"} or len(parts) < 2:
            return bad((*loc, "pointer"), "Replace an existing operation or part value; checks stay inherited.")
        if any(parts[:len(other)] == other or other[:len(parts)] == parts for other in mapped):
            return bad((*loc, "pointer"), "Replacement pointers cannot overlap or repeat.")
        container = recipe
        try:
            for segment in parts[:-1]:
                container = container[_key(container, segment)]
            slot = _key(container, parts[-1])
            old = container[slot]
        except (IndexError, KeyError, TypeError, ValueError):
            return bad((*loc, "pointer"), "No value at that pointer in the inherited recipe.",
                       "patch_conflict", cli.FAILED)
        try:
            matches = _exact(old, edit["expect"])
        except (ValueError, OverflowError):
            return bad((*loc, "expect"), "Expected a finite JSON value.")
        if not matches:
            return bad((*loc, "expect"), "The existing value differs from the patch precondition.",
                       "patch_conflict", cli.FAILED)
        if not isinstance(container, (dict, list)):
            return bad((*loc, "pointer"), "The pointer does not address a writable JSON value.")
        container[slot] = deepcopy(edit["value"])
        mapped[parts] = (*loc, "value")
    for index, op in enumerate(patch.get("append", [])):
        mapped[("operations", str(len(recipe["operations"])))] = ("append", index)
        recipe["operations"].append(op)
    for loc, edit in named_edits:
        if not all(isinstance(op, dict) and isinstance(op.get("op"), str)
                   and (isinstance(op.get("id"), str) or op["op"] == "transform_set")
                   and (op["op"] != "update" or isinstance(op.get("fields"), dict))
                   and (op["op"] != "transform_set" or isinstance(op.get("select", {}), dict))
                   for op in recipe["operations"]):
            break  # The normal structure diagnostics will address malformed operations.
        affected = _definition_impact(recipe, edit)
        if affected["shadowed"] and not edit.get("allow_shadowed", False):
            error = _error(path, (*loc, "part"), "definition_override_conflict",
                           "Existing local overrides intersect this shared definition field.", status=cli.FAILED)
            error["data"]["definition_impact"] = [{**affected, "shadowed": affected["shadowed"][:10]}]
            return None, None, None, error
        if impact is not None:
            impact.append(affected)
    return recipe, mapped, set(only) if only is not None else None, None


def _authored_diagnostics(recipe, parent, base, mapped, patch_path):
    def remap(row):
        original = row.get("pointer", "")
        if not original:
            return row
        parts = _decode_pointer(original)
        for prefix, loc in mapped.items():
            if parts[:len(prefix)] == prefix:
                return {**row, "recipe_pointer": original, "pointer": pointer((*loc, *parts[len(prefix):])),
                        "path": str(Path(patch_path).absolute()) if patch_path is not None else None}
        return row
    return [remap(row) for row in diagnose("compose", recipe, project=json.loads(base),
                                           request_path=parent.file("recipe.json"))]


def _placements(raw, receipt):
    return {metadata["id"]: (record, metadata)
            for record, metadata in zip(raw["objects"], receipt["instances"], strict=True)}


def _fields(before, after):
    return sorted(key for key in before.keys() | after.keys()
                  if key not in before or key not in after or not _exact(before[key], after[key]))


def _difference(old_raw, old_receipt, raw, receipt):
    old, new = _placements(old_raw, old_receipt), _placements(raw, receipt)
    changes = []
    for key in sorted(old.keys() | new.keys()):
        if key not in old or key not in new:
            changes.append({"id": key, "change": "add" if key in new else "delete"})
            continue
        old_record, old_metadata = old[key]
        record, metadata = new[key]
        game = _fields(old_record, record)
        info = _fields(old_metadata, metadata)
        if game or info:
            changes.append({"id": key, "change": "update", "game_fields": game, "metadata_fields": info})
    return changes


class _ScopeExceeded(ValueError):
    def __init__(self, response):
        self.response = response
        super().__init__("Revision changed a placement outside only.")


def _compare(parent, only, patch_path, protect=()):
    protect = set(protect).union((parent.context or {}).get("protect", ()))
    old_raw, old_receipt = raw_with_receipt(parent.file("map.pugc"))
    if old_receipt["pugc_sha256"] != parent.manifest["pugc_sha256"] or not _exact(
            old_receipt, json.loads(parent.read("map.pugc.json"))):
        raise cli.CliError(cli.FAILED, "candidate_changed", "Candidate pair changed while reading.",
                           "Use an intact candidate.", path=parent.directory)
    old_status = {row["id"]: row["status"] for row in parent.report["data"].get("checks", [])}

    def compare(raw, receipt, result):
        changes = _difference(old_raw, old_receipt, raw, receipt)
        changed_ids = {row["id"] for row in changes}
        if protected := sorted(changed_ids.intersection(protect)):
            error = _error(patch_path, ("protect",), "revision_protected_changed",
                           "The revision changes a placement protected by the candidate context.", status=cli.FAILED)
            error["data"]["unexpected_ids"] = protected
            raise _ScopeExceeded(error)
        extra = sorted(changed_ids - only) if only is not None else []
        if extra:
            error = _error(patch_path, ("only",), "revision_scope_exceeded",
                           "The compiled candidate also changes placements outside only.", status=cli.FAILED)
            error["data"]["unexpected_ids"] = extra
            raise _ScopeExceeded(error)
        new_status = {row["id"]: row["status"] for row in result["data"].get("checks", [])}
        return {"revision": {
            "placements": changes,
            "checks": [{"id": key, "before": old_status.get(key), "after": status}
                       for key, status in new_status.items() if old_status.get(key) != status],
            "fixed": sum(status == "pass" and old_status.get(key) not in {None, "pass"}
                         for key, status in new_status.items()),
            "new_problems": [key for key, status in new_status.items()
                             if status != "pass" and old_status.get(key) in {None, "pass"}],
            "remaining_problems": [key for key, status in new_status.items()
                                   if status != "pass" and old_status.get(key) not in {None, "pass"}],
        }}
    return compare


def _revise(args, *, context=None, parent=None, patch=None):
    parent = parent or load_candidate(args.candidate)
    if getattr(args, "suggest", None):
        from .bounded_repairs import suggest

        return suggest(args, parent)
    dest = args.save_candidate.resolve() if args.save_candidate is not None else None
    if dest is not None and (dest == parent.directory or dest.is_relative_to(parent.directory)):
        raise cli.CliError(cli.USAGE, "candidate_path_conflict", "A child cannot be written inside its parent.",
                           "Use a new sibling or another directory.", path=dest)
    if patch is None:
        patch, diagnostics = _read(args.patch)
        if diagnostics:
            return cli.response(diagnostics=diagnostics, exit_code=cli.INVALID)
    expected_hash = None
    if isinstance(patch, dict) and "repair_guard" in patch:
        from .bounded_repairs import validate_guard

        if error := validate_guard(parent, patch, args.patch):
            return error
        expected_hash = patch["repair_guard"]["pugc_sha256"]
    impact = []
    recipe, mapped, only, error = _merge_patch(parent.recipe, patch, args.patch, impact=impact)
    if error is not None:
        return error
    base = parent.read("base.json")
    diagnostics = _authored_diagnostics(recipe, parent, base, mapped, args.patch)
    if diagnostics:
        return cli.response(diagnostics=diagnostics, exit_code=cli.INVALID)
    resource_snapshot, resources = revision_resources(parent, recipe, meshes=args.meshes,
                                                     base_level=args.base_level, profile=args.profile)
    compiler = Namespace(project=parent.file("base.json"), recipe=args.patch, out=None,
                         expect_pugc_sha256=expected_hash, details=True, save_candidate=args.save_candidate, **resources)
    context = parent.context if context is None else context
    compare = _compare(parent, only, args.patch, (context or {}).get("protect", ()))

    def report_diff(raw, receipt, result):
        diff = compare(raw, receipt, result)
        if impact:
            diff["revision"]["definition_impact"] = impact
        return diff

    try:
        return compile_recipe(compiler, recipe, original=base, parent=parent, compare=report_diff, context=context,
                              resource_snapshot=resource_snapshot)
    except _ScopeExceeded as exc:
        return exc.response


def run(args):
    try:
        result = _resume(args) if args.command == "resume" else _revise(args)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.candidate, code="invalid_candidate_request")
    if args.json:
        return result
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]
