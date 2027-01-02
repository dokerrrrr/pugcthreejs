"""Persist one CLI call and page its recorded details without repeating it."""
import json
from pathlib import Path

from . import cli_protocol as cli
from .agent_view import compact_json
from .ugc_storage import PublicationError, atomic_write, lock_outputs, output_paths

REPORT_SCHEMA = 1
# These commands have explicit, locally knowable inputs and outputs. Blender's
# forwarded arguments and the generated work trees of compare/fetch-pack do not.
SUPPORTED = {
    "capabilities", "schema", "inspect", "search", "asset", "atlas", "ground-mode", "init", "import", "build",
    "game-json", "migrate", "place", "group", "rotate", "approve-road", "edit", "compose",
    "validate", "verify", "preview", "pick", "area", "terrain", "terrain-area", "measure-gap", "scan-gaps",
    "resume", "revise", "fit", "site-frame", "palette", "repeat-route", "map-diff", "reference", "appearance",
}
PATH_ARGS = {
    "image", "project", "pugc", "template", "version_from", "receipt", "raw_json", "output", "request",
    "recipe", "checks", "out", "profile", "meshes", "textures", "bindings", "obj", "thumbnail",
    "base_level", "map", "source_ref", "reference", "camera_file", "render_profile", "pick_index",
    "report", "contact_sheet", "chromium", "frame", "index", "save_selection",
    "candidate", "patch", "save_candidate", "suggest", "source_ref_out", "annotated", "zoom_out",
    "mask_out", "mask_frame", "mask_index", "save_assembly", "selection_file", "point_file", "point_map",
    "before", "after", "palette", "brief", "sheet", "sites", "sites_report", "play_area", "design_reference", "checks", "approved_baseline", "baseline_receipt",
}


def _error(message, *, path=None, code="report_failed", status=cli.FAILED):
    return cli.CliError(status, code, message, "Choose a separate writable report path.",
                        path=path, field="--full-report")


def protected_paths(args):
    from .base_level import ISLAND_NAME, LEGACY_ISLAND_CACHE_NAME
    from .resources import ASSET_DIR, CATALOG, MESHES, PROFILE, TEMPLATE, TEXTURES, user_cache_dir
    from .ugc_project import _import_sources

    paths = {Path(value) for key in PATH_ARGS
             if isinstance(value := getattr(args, key, None), (Path, str)) and value != "-"}
    paths.update(getattr(args, "include_assembly", ()) or ())
    if args.command == "scan-gaps" and args.pugc is not None:
        profile = getattr(args, "play_area", None) or Path(args.pugc).with_suffix(".play.json")
        paths.add(Path(profile))
        paths.add(Path(args.pugc).with_suffix(".checks.json"))
        if getattr(args,"approved_baseline",None):paths.add(Path(args.approved_baseline).with_suffix(".pugc.json"))
        if Path(profile).is_file() and Path(profile).stat().st_size <= 8*1024*1024:
            try:
                reg = json.loads(Path(profile).read_bytes()).get("intent", {}).get("reference", {})
                name = reg.get("file", "")
                if isinstance(name, str) and name and Path(name).name == name:
                    paths.add(Path(profile).parent / name)
            except (ValueError, OSError, AttributeError):
                pass  # The command validates the complete profile before scanning.
    if args.command in {"atlas", "scan-gaps"}:
        from .prop_atlas import ATLAS, LABELS
        paths.update([LABELS, CATALOG / "pack_contents.json", *ATLAS.glob("*")])
    paths.update((ASSET_DIR / ISLAND_NAME, user_cache_dir() / ISLAND_NAME,
                  user_cache_dir() / LEGACY_ISLAND_CACHE_NAME, MESHES, TEXTURES, PROFILE, TEMPLATE, CATALOG / "texture_id_index.json",
                  CATALOG / "texture_material_candidates.json"))
    if args.command in {"resume", "revise"}:
        from .candidate import CANDIDATE_REQUIRED_FILES, CHECKS_FILE, CONTEXT_FILE, MANIFEST

        paths.update(args.candidate / name for name in (*CANDIDATE_REQUIRED_FILES, CHECKS_FILE, CONTEXT_FILE, MANIFEST))
    if args.command == "appearance":
        paths.update(v for v in (getattr(args, "cameras", None), getattr(args, "source", None), getattr(args, "mtl", None)) if v is not None)
        paths.update(Path(value) for _, value in getattr(args, "texture_file", ()))
    if args.command == "reference" and getattr(args, "source", None):
        paths.add(args.source)
        if getattr(args, "mtl", None):
            paths.add(args.mtl)
    if args.command == "map-diff":
        paths.update(p.with_suffix(p.suffix + ".json") for p in (args.before, args.after))
    for path in tuple(paths):
        if path.suffix.lower() == ".pugc":
            paths.add(path.with_suffix(path.suffix + ".json"))
    if args.command == "preview":
        if args.contact_sheet:
            from .frame_annotation import contact_paths

            paths.update(contact_paths(args.contact_sheet).values())
        if args.mask_out:
            paths.add(args.mask_out.with_suffix(".pick"))
    binary = args.out if args.command == "compose" else getattr(args, "pugc", None)
    if binary is not None:
        binary = Path(binary)
        paths.add(binary.with_suffix(binary.suffix + ".json"))
    if args.command in {"build", "compose", "migrate", "game-json"}:
        try:
            project = json.loads(Path(args.project).read_bytes())
            if isinstance(project, dict):
                paths.update(Path(value) for value in _import_sources(project))
        except (OSError, ValueError, TypeError):
            pass  # The actual command reports invalid/missing inputs.
    return paths


def _candidate_dirs(args):
    return [Path(value).resolve() for key in ("candidate", "save_candidate", "suggest")
            if (value := getattr(args, key, None)) is not None]


def target(args):
    if args.command not in SUPPORTED:
        raise _error("--full-report is unavailable for this command.", code="invalid_arguments", status=cli.USAGE)
    protected = protected_paths(args)
    path = Path(args.full_report)
    try:
        resolved, = output_paths((path,), inputs=protected)
        if any(resolved.is_relative_to(directory) for directory in _candidate_dirs(args)):
            raise PublicationError("Save the agent report outside the immutable candidate directory.")
        if resolved.exists():
            try:
                _load(resolved)
            except (OSError, ValueError) as exc:
                raise PublicationError(f"Refusing to replace a file that is not an agent report: {resolved}") from exc
    except (PublicationError, OSError) as exc:
        raise _error(str(exc), path=path, code="report_path_conflict") from exc
    return resolved, protected


def save(path, args, result, protected):
    artifacts = [item for value in result["artifacts"].values()
                 for item in (value if isinstance(value, list) else [value])]
    output_paths((path,), inputs=(*protected, *artifacts))
    full = {"report_schema": REPORT_SCHEMA, "command": args.command, "response": result,
            "protected_paths": sorted(str(item.absolute()) for item in protected)}
    if directories := _candidate_dirs(args):
        full["protected_directories"] = [str(directory) for directory in directories]
    atomic_write(path, (compact_json(full) + "\n").encode("utf-8"))


def add_arguments(parser):
    parser.add_argument("file", type=Path, help="A report saved by --agent --full-report")
    parser.add_argument("--check", help="Select a recorded verification check ID")
    parser.add_argument("--field", help="Slash-separated JSON path relative to the check or response")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--source-ref-out", type=Path, help="Save the exact source_ref of a selected row; use --limit 1")


def _load(path):
    full = json.loads(path.read_bytes())
    if (not isinstance(full, dict) or full.get("report_schema") != REPORT_SCHEMA
            or not isinstance(full.get("response"), dict)):
        raise ValueError("Expected a report saved by pugc --agent --full-report.")
    return full


def _field(section, parts):
    for part in parts:
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(section, dict) and key in section:
            section = section[key]
        elif isinstance(section, list) and key.isdecimal() and int(key) < len(section):
            section = section[int(key)]
        else:
            raise ValueError(f"Section not recorded: {part!r}.")
    return section


def _source_ref(row):
    if isinstance(row, dict):
        if "pugc_sha256" in row and "record_index" in row:
            return row
        if "source_ref" in row:
            return row["source_ref"]
        for key in ("obstacle", "support"):
            if ref := _source_ref(row.get(key)):
                return ref
    return None


def run(args):
    if not 1 <= args.limit <= 100 or args.offset < 0:
        raise cli.CliError(cli.USAGE, "invalid_arguments", "Expected limit from 1 to 100 and nonnegative offset.",
                           "Use pugc --agent report FILE --help.")
    try:
        full = _load(args.file)
        result = full["response"]
        section = result
        check = None
        if args.check is not None:
            checks = result.get("data", {}).get("checks", [])
            check = next((row for row in checks if isinstance(row, dict) and row.get("id") == args.check), None)
            if check is None:
                raise ValueError(f"Check not recorded: {args.check!r}.")
            section = check
        field = args.field
        if not field:
            if check is None:
                field = "data/checks" if "checks" in result.get("data", {}) else "diagnostics"
                if not _field(section, field.split("/")):
                    field = "data"
            else:
                field = next((key for key in ("issues", "obstacles", "missing_geometry", "samples") if check.get(key)), "")
        selected = _field(section, field.removeprefix("/").split("/") if field else [])
        records = selected if isinstance(selected, list) else (
            [{"key": key, "value": value} for key, value in selected.items()] if isinstance(selected, dict) else [selected])
        rows = records[args.offset:args.offset + args.limit]
        known = len(records)
        if check is not None and field == "obstacles":
            known = check.get("obstacle_count", known)
        artifacts = {}
        if args.source_ref_out:
            report_path = args.file.resolve()
            destination = args.source_ref_out.resolve()
            candidate_dirs = [Path(directory).resolve() for directory in full.get("protected_directories", ())]
            if report_path.name == "report.json" and (report_path.parent / "candidate.json").is_file():
                candidate_dirs.append(report_path.parent)
            if any(destination.is_relative_to(directory) for directory in candidate_dirs):
                raise PublicationError("Save source references outside the immutable candidate directory.")
            ref = (_source_ref(rows[0]) or _source_ref(rows[0].get("value") if isinstance(rows[0], dict) else None)
                   if args.limit == 1 and len(rows) == 1 else None)
            if ref is None:
                raise ValueError("Use --limit 1 to select a row with a source_ref.")
            protected = [args.file, *full.get("protected_paths", ())]
            for value in result["artifacts"].values():
                protected.extend(value if isinstance(value, list) else [value])
            path, = output_paths((args.source_ref_out,), inputs=protected)
            with lock_outputs((path,)):
                if path.exists():
                    raise PublicationError(f"Refusing to overwrite an existing source-ref destination: {path}")
                atomic_write(path, (compact_json(ref) + "\n").encode("utf-8"))
            artifacts["source_ref"] = path
        return cli.response({"command": full["command"], "original_exit_code": result["exit_code"],
                             "check": args.check, "field": field, "offset": args.offset,
                             "returned": len(rows), "recorded": len(records), "total": known, "rows": rows,
                             "next_offset": args.offset + args.limit if args.offset + args.limit < len(records) else None},
                            artifacts=artifacts)
    except cli.INPUT_ERRORS as exc:
        return cli.from_error(exc, path=args.file, code="invalid_report")
