"""Compile a revision-bound layout and verify the candidate before publication."""
from collections import Counter
from contextlib import nullcontext
import json
from pathlib import Path
import re

from . import cli_protocol as cli
from .batch_edit import parse_assemblies, parse_request, prepare_edit, read_revision
from .resources import MESHES, PROFILE
from .ugc_project import BuildValidationError, _import_sources, _map_outputs, _write_build, load_json
from .ugc_storage import lock_outputs, require_no_transaction
from .verify_map import parse_checks, verify_decoded


def add_arguments(parser):
    parser.add_argument("project", type=Path, help="Base project from init or import")
    parser.add_argument("recipe", type=cli.request_path, help="JSON layout request, or '-' for standard input")
    parser.add_argument("--out", type=Path, help="Publish the verified map and receipt (default: preview in memory)")
    parser.add_argument("--expect-pugc-sha256", metavar="HASH", help="Publish only the binary from this preview")
    parser.add_argument("--details", action="store_true", help="Show which recipe operation generated each obstacle")
    parser.add_argument("--meshes", type=Path, default=MESHES)
    parser.add_argument("--base-level", type=Path)
    parser.add_argument("--profile", type=Path, default=PROFILE)
    parser.add_argument("--palette", type=Path, help="Read the explicitly pinned palette for fit_ref choices")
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
    try:
        request = cli.read_request(args.recipe)
    except ValueError as exc:
        return cli.from_error(exc, path=args.recipe, code="invalid_recipe")
    from .palette_refs import resolve

    palette_path = getattr(args, "palette", None)
    palette_lock = resolve(request, palette_path, args.meshes, args.profile,
                           request.get("base_sha256") if isinstance(request, dict) else None)
    checks = []
    assemblies = {}
    if isinstance(request, dict):
        if "checks" in request:
            checks = parse_checks(request.pop("checks"), args.recipe)
        if "assemblies" in request:
            assemblies = parse_assemblies(request.pop("assemblies"), args.recipe)
    revision, operations = parse_request(request, args.recipe)
    original = read_revision(args.project, revision)
    try:
        profile = load_json(args.profile)
    except (OSError, ValueError) as exc:
        return cli.from_error(exc, path=args.profile, code="invalid_profile")
    origins = {} if args.details else None
    try:
        plan = prepare_edit(original, operations, request_path=args.recipe, profile=profile,
                            allowed_ids=args.allowed_ids, meshes=args.meshes, base_level=args.base_level,
                            origins=origins, assemblies=assemblies)
    except BuildValidationError as exc:
        return cli.validation_response(exc.report, args.project, "invalid_project")

    paths = None
    if args.out is not None:
        paths = _map_outputs(args.out, inputs=(args.project, args.recipe, args.meshes, args.base_level,
                                               args.profile, palette_path, *_import_sources(plan.project)))
    counts = Counter(change["change"] for change in plan.changes)
    summary = {"base_sha256": revision, "instances": len(plan.project["instances"]),
               "changes": {kind: counts[kind] for kind in ("add", "update", "delete")}}
    if palette_lock is not None:
        summary["palette"] = palette_lock.report()
    result = None

    def check(raw, receipt):
        nonlocal result
        result = verify_decoded(raw, receipt, checks, profile=profile, allowed_ids=args.allowed_ids,
                                map_path=args.out, checks_path=args.recipe, meshes=args.meshes,
                                base_level=args.base_level, origins=origins)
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
        if result["exit_code"]:
            raise _ChecksFailed(result)

    try:
        with lock_outputs(paths) if paths else nullcontext():
            if paths:
                require_no_transaction(paths[0])
            _write_build(plan.project, plan.payload, paths, check=check)
    except _ChecksFailed as exc:
        exc.result["data"].update(summary, publication="rejected")
        return exc.result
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
