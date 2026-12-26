"""Compile a revision-bound layout and verify the candidate before publication."""
from collections import Counter
from contextlib import nullcontext
import json
from pathlib import Path
import re

from . import cli_protocol as cli, transform_set
from .batch_edit import parse_assemblies, parse_request, prepare_edit, read_revision
from .resources import MESHES, PROFILE
from .scatter_layout import ScatterExhausted
from .ugc_project import BuildValidationError, _import_sources, _map_outputs, _write_build, load_json
from .ugc_storage import lock_outputs, require_no_transaction
from .verify_map import parse_checks, verify_decoded


def add_arguments(parser):
    parser.add_argument("project", type=Path, help="Base project from init or import")
    parser.add_argument("recipe", type=cli.request_path, help="JSON layout request, or '-' for standard input")
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--out", type=Path, help="Publish the verified map and receipt (default: preview in memory)")
    destination.add_argument("--save-candidate", type=Path, help="Save an immutable candidate directory without publishing")
    parser.add_argument("--expect-pugc-sha256", metavar="HASH", help="Publish only the binary from this preview")
    parser.add_argument("--details", action="store_true", help="Show which recipe operation generated each obstacle")
    parser.add_argument("--meshes", type=Path, default=MESHES)
    parser.add_argument("--base-level", type=Path)
    parser.add_argument("--profile", type=Path, default=PROFILE)
    parser.add_argument("--palette", type=Path, help="Read the explicitly pinned palette for fit_ref choices")
    parser.add_argument("--include-assembly", type=Path, action="append", default=[],
                        help="Include a portable template exported by inspect (repeatable)")
    parser.add_argument("--allowed-ids", nargs="*", type=int)


class _ChecksFailed(Exception):
    """Abort staged publication with the full verification response."""

    def __init__(self, result):
        self.result = result


def compose(args):
    expected = args.expect_pugc_sha256
    if expected is not None and (args.out is None or not re.fullmatch(r"[0-9a-fA-F]{64}", expected)):
        raise cli.CliError(cli.USAGE, "invalid_arguments",
                           "Use --expect-pugc-sha256 with a 64-digit hash and --out.",
                           "Pass the pugc_sha256 from a successful preview.", field="--expect-pugc-sha256")
    original = None
    includes = getattr(args, "include_assembly", ())
    history = {}
    palette_path = getattr(args, "palette", None)

    def resolve_includes(request):
        from .assembly_extract import include

        request, sources = include(request, includes)
        history.update(sources)
        return request

    if getattr(args, "agent", False) or getattr(args, "save_candidate", None) or includes or palette_path is not None:
        from .recipe_diagnostics import read_authoring_request

        request, original, error = read_authoring_request("compose", args.project, args.recipe,
                                                          preprocess=resolve_includes if includes else None)
        if error is not None:
            return _palette_diagnostics(request, error) if palette_path is not None else error
    else:
        try:
            request = cli.read_request(args.recipe)
        except ValueError as exc:
            return cli.from_error(exc, path=args.recipe, code="invalid_recipe")
    # Structural preflight needs only the raw slot reference; open geometry only
    # after the single pinned request/project pair passed that check.
    from .palette_refs import resolve as resolve_palette

    if palette_path is not None and original is not None:
        from .manual_reference import check_operations
        check_operations(json.loads(original),[],palette=palette_path)
    palette_lock = resolve_palette(request, palette_path, args.meshes, args.profile,
                                   request.get("base_sha256") if isinstance(request, dict) else None)
    return compile_recipe(args, request, original=original, assembly_provenance=history, palette_lock=palette_lock)


def _palette_diagnostics(request, error):
    """Preserve the public palette diagnostics when the cheap schema check can prove them."""
    from .palette_refs import NATIVE_FIELDS
    from .recipe_diagnostics import pointer

    if not isinstance(request, dict):
        return error
    ops, assemblies = request.get("operations"), request.get("assemblies")
    authored = []
    if isinstance(ops, list):
        authored.extend((("operations", i), op) for i, op in enumerate(ops))
    if isinstance(assemblies, dict):
        authored.extend((("assemblies", name, i), part) for name, parts in assemblies.items()
                        if isinstance(parts, list) for i, part in enumerate(parts))
    refs = {pointer((*loc, "fields")): NATIVE_FIELDS & fields.keys() for loc, row in authored
            if isinstance(row, dict) and isinstance(fields := row.get("fields"), dict) and "fit_ref" in fields}
    for item in error["diagnostics"]:
        address = item.get("pointer", "")
        if item["code"] == "invalid_value" and address in refs and refs[address]:
            fields = ", ".join(sorted(refs[address]))
            item.update(code="palette_conflict", message=f"fit_ref conflicts with explicit {fields}.")
        elif item.get("expected") == "palette slot like rail/0" and address.removesuffix("/fit_ref") in refs:
            item.update(code="palette_slot_missing", message="Unknown palette slot.")
    return error

def compile_recipe(args, request, *, original=None, parent=None, compare=None, assembly_provenance=None,
                   context=None, palette_lock=None, resource_snapshot=None):
    """Internal shared compiler; the request is parsed, but has not been applied."""
    expected = args.expect_pugc_sha256
    saved = getattr(args, "save_candidate", None)
    recipe = request.copy() if isinstance(request, dict) else request
    history = assembly_provenance or (parent.manifest.get("assembly_provenance") if parent else None)
    includes = getattr(args, "include_assembly", ())
    checks = []
    assemblies = {}
    if isinstance(request, dict):
        if "checks" in request:
            checks = parse_checks(request.pop("checks"), args.recipe)
        if "assemblies" in request:
            assemblies = parse_assemblies(request.pop("assemblies"), args.recipe)
    revision, operations = parse_request(request, args.recipe)
    if original is None:
        original = read_revision(args.project, revision)
    from .manual_reference import check_operations
    if assemblies or includes or history or palette_lock or getattr(args,"palette",None):
        check_operations(json.loads(original),operations,assemblies=assemblies or includes or history,
                         palette=palette_lock or getattr(args,"palette",None))
    meshes, base_level = args.meshes, args.base_level
    resources = None
    if saved or resource_snapshot is not None:
        from .candidate import _resource_paths, resource_manifest

        resources = resource_snapshot if resource_snapshot is not None else resource_manifest(
            recipe, profile=args.profile, meshes=meshes, base_level=base_level)
        frozen = _resource_paths(resources, {}, require=False)
        meshes, base_level = frozen["meshes"], frozen["base_level"]
    try:
        profile = load_json(args.profile)
    except (OSError, ValueError) as exc:
        return cli.from_error(exc, path=args.profile, code="invalid_profile")
    if history:
        from .assembly_extract import validate_included

        validate_included(recipe.get("assemblies", {}), history, profile, args.allowed_ids, args.recipe)
    has_scatter = any(isinstance(op, dict) and op.get("op") == "scatter" for op in operations)
    origins = {} if args.details or saved or has_scatter else None
    try:
        plan = prepare_edit(original, operations, request_path=args.recipe, profile=profile,
                            allowed_ids=args.allowed_ids, meshes=meshes, base_level=base_level,
                            origins=origins, assemblies=assemblies)
    except BuildValidationError as exc:
        return cli.validation_response(exc.report, args.project, "invalid_project")
    except ScatterExhausted as exc:
        return cli.response({"scatter": exc.summary}, diagnostics=[exc.diagnostic], exit_code=exc.exit_code)
    inputs = (args.project, args.recipe, args.profile, args.meshes, args.base_level, meshes, base_level,
              palette_lock.path if palette_lock else None, *includes, *_import_sources(plan.project),
              *transform_set.inputs(operations))
    paths = _map_outputs(args.out, inputs=inputs) if args.out is not None else None
    counts = Counter(change["change"] for change in plan.changes)
    summary = {"base_sha256": revision, "instances": len(plan.project["instances"]),
               "changes": {kind: counts[kind] for kind in ("add", "update", "delete")}}
    if history:
        summary.update(included_assemblies=list(history)[:3], included_assemblies_count=len(history))
    if plan.selections:
        summary["selections"] = plan.selections
    if plan.support_observations:
        summary["support_observations"] = {
            "scope": "operation-time lowest-vertex samples; not a final map check",
            "rows": plan.support_observations,
        }
    if palette_lock is not None:
        summary["palette"] = palette_lock.report()
    if origins:
        scattered = {}
        for key, row in origins.items():
            if "scatter_seed" in row:
                group = scattered.setdefault(row["operation"], {"algorithm": row["algorithm"], "seed": row["scatter_seed"],
                                                                 "slots": set(), "examples": []})
                group["slots"].add(row["slot"])
                if len(group["examples"]) < 3:
                    group["examples"].append(key)
        if scattered:
            summary["scatter"] = [{"operation": op, "algorithm": group["algorithm"], "seed": group["seed"],
                                   "copies": len(group["slots"]), "examples": group["examples"]}
                                  for op, group in list(scattered.items())[:3]]
            summary["scatter_groups"] = len(scattered)
    result = None
    built = None

    def capture(binary, receipt):
        nonlocal built
        built = binary, receipt

    def check(raw, receipt):
        nonlocal result
        result = verify_decoded(raw, receipt, checks, profile=profile, allowed_ids=args.allowed_ids,
                                map_path=args.out, checks_path=parent.file("recipe.json") if parent else args.recipe,
                                meshes=meshes,
                                base_level=base_level, origins=origins,
                                all_obstacles=bool(saved or getattr(args, "full_report", None)))
        if resource_snapshot is not None:
            _resource_paths(resource_snapshot, {}, require=False)
        if palette_lock is not None:
            palette_lock.confirm(args.meshes, args.profile)
        actual = receipt["pugc_sha256"]
        if expected is not None and expected.lower() != actual:
            problem = cli.diagnostic("candidate_changed", "The staged PUGC differs from the expected preview.",
                                     "Preview the current recipe and retry with its pugc_sha256.",
                                     path=args.out, field="--expect-pugc-sha256",
                                     expected_sha256=expected.lower(), current_sha256=actual)
            result = cli.response(result["data"], diagnostics=[problem, *result["diagnostics"]],
                                  exit_code=cli.FAILED)
        if compare is not None and result["exit_code"] in (0, cli.FINDINGS, cli.RESOURCE):
            result["data"].update(compare(raw, receipt, result))
        if result["exit_code"] and (not saved or result["exit_code"] not in (cli.FINDINGS, cli.RESOURCE)):
            raise _ChecksFailed(result)

    try:
        with lock_outputs(paths) if paths else nullcontext():
            if paths:
                require_no_transaction(paths[0])
            _write_build(plan.project, plan.payload, paths, check=check, capture=capture if saved else None)
    except _ChecksFailed as exc:
        exc.result["data"].update(summary, publication="rejected")
        return exc.result
    if saved:
        from .candidate import _resource_paths, save_candidate

        _resource_paths(resources, {}, require=False)
        result["data"].update(summary, publication="rejected" if result["exit_code"] else "accepted")
        binary, receipt = built
        candidate = save_candidate(
            saved, original=original, recipe=recipe, project=plan.project, binary=binary, receipt=receipt,
            result=result, source_project=parent.manifest["source_project"] if parent else args.project,
            resources=resources, allowed_ids=args.allowed_ids, origins=origins,
            parent_sha256=parent.manifest["candidate_sha256"] if parent else None,
            assembly_provenance=history, context=context,
            inputs=(*inputs, *((parent.directory,) if parent else ())),
        )
        result["data"].update(candidate_sha256=candidate.manifest["candidate_sha256"],
                              parent_sha256=candidate.manifest["parent_sha256"])
        result["artifacts"] = {"candidate": str(candidate.directory)}
        return result
    result["data"].update(summary, publication="published" if paths else "preview")
    if paths:
        result["artifacts"] = {"pugc": str(paths[0]), "receipt": str(paths[1])}
    return result


def run(args):
    try:
        result = compose(args)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.project, code="invalid_recipe")
    if args.json:
        return result
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]
