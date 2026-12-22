"""Resume an explicit candidate and derive a guarded child through compose."""
from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
import re

from . import cli_protocol as cli
from .candidate import candidate_resources, load_candidate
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
    revise.add_argument("--save-candidate", type=Path, required=True)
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


def _merge_patch(parent, patch, path):
    """Return (recipe, source addresses, only-ID set, error response)."""
    def bad(parts, text, code="invalid_patch", status=cli.INVALID):
        return None, None, None, _error(path, parts, code, text, status=status)

    if (not isinstance(patch, dict) or type(patch.get("schema")) is not int or patch["schema"] != 1
            or patch.keys() - {"schema", "append", "replace", "only"} or not {"append", "replace"} & patch.keys()):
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
    for index, edit in enumerate(patch.get("replace", [])):
        loc = ("replace", index)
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
    dest = args.save_candidate.resolve()
    if dest == parent.directory or dest.is_relative_to(parent.directory):
        raise cli.CliError(cli.USAGE, "candidate_path_conflict", "A child cannot be written inside its parent.",
                           "Use a new sibling or another directory.", path=dest)
    if patch is None:
        patch, diagnostics = _read(args.patch)
        if diagnostics:
            return cli.response(diagnostics=diagnostics, exit_code=cli.INVALID)
    recipe, mapped, only, error = _merge_patch(parent.recipe, patch, args.patch)
    if error is not None:
        return error
    base = parent.read("base.json")
    diagnostics = _authored_diagnostics(recipe, parent, base, mapped, args.patch)
    if diagnostics:
        return cli.response(diagnostics=diagnostics, exit_code=cli.INVALID)
    resources = candidate_resources(parent, meshes=args.meshes, base_level=args.base_level, profile=args.profile,
                                    require=False)
    compiler = Namespace(project=parent.file("base.json"), recipe=args.patch, out=None,
                         expect_pugc_sha256=None, details=True, save_candidate=args.save_candidate, **resources)
    context = parent.context if context is None else context
    guard = (context or {}).get("protect", [])
    try:
        return compile_recipe(compiler, recipe, original=base, parent=parent,
                              compare=_compare(parent, only, args.patch, guard), context=context)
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
