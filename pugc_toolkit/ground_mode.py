"""Design intent in author metadata only. Never change a level, geometry or game payload."""
from pathlib import Path

KEY = "ground_mode"
MODES = ("undecided", "native-island", "independent-ground", "above-island")
SURFACES = {"native-island": "terrain", "independent-ground": "placements",
            "above-island": "placements"}
HINTS = {
    "undecided": "Compare a native-site option with a self-supported one before choosing. No island site has been selected.",
    "native-island": "Use island terrain where it supports the player. Select placement IDs/bands for structures and bridges.",
    "independent-ground": "Design local floors/terrain first. Measure authored placements; later check the actual island for interference, not as support.",
    "above-island": "Measure the authored decks; survey the native island separately for overlap, elevation and any explicitly intended transitions.",
}

def get(record):
    if KEY not in record:
        return None
    mode = record[KEY]
    if not isinstance(mode, str) or mode not in MODES or record.get("schema") != 2:
        raise ValueError("ground_mode: expected a supported author mode on a schema-2 project or receipt")
    return mode

def copy_mode(source, destination):
    mode = get(source)
    if mode is not None:
        destination[KEY] = mode

def describe(mode):
    label = mode or "unmarked"
    return {"ground_mode": label,
            "support_surface": SURFACES.get(mode), "choices": list(MODES[1:]),
            "guidance": HINTS.get(mode, "Historical/unmarked: no ground intent can be inferred from game objects. Existing measurement defaults are retained.")}

def area_surface(mode, explicit, no_island, ids):
    if explicit:
        return explicit
    if no_island or (ids and mode is not None):
        return "placements"
    if mode == "undecided":
        from . import cli_protocol as cli
        raise cli.CliError(cli.INVALID, "ground_mode_undecided",
            "This new map has no selected ground. Island terrain is not presumed to be its floor.",
            "Set ground-mode on the project or pass --surface terrain|placements|top for an explicit measurement.", field="--surface")
    return SURFACES.get(mode, "top")

def run(args):
    import json
    from . import cli_protocol as cli
    from .inspect_project import read_project
    from .ugc_project import save_json
    from .ugc_storage import lock_outputs, output_paths
    p = Path(args.project)
    try:
        if args.set is None:
            if args.expect_project_sha256 is not None:
                raise ValueError("--expect-project-sha256 is only used with --set")
            project, digest = read_project(p)
        else:
            if not args.expect_project_sha256:
                raise ValueError("Changing ground intent requires --expect-project-sha256 from the current ground-mode/inspect response")
            (p,) = output_paths((p,))
            with lock_outputs((p,)):
                project, digest = read_project(p)
                if digest != args.expect_project_sha256:
                    raise cli.CliError(cli.INVALID, "revision_conflict", "The editable project changed.",
                                       "Inspect the current project before changing intent.", path=p)
                if project.get("schema") != 2:
                    raise ValueError("Ground author metadata requires a schema-2 editable project")
                if project.get(KEY) != args.set:
                    project[KEY] = args.set
                    digest = save_json(p, project)
        result = cli.response({"project_sha256": digest, **describe(get(project))})
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=p)
    if args.json:
        return result
    print(json.dumps(result["data"] or result["diagnostics"], ensure_ascii=False, indent=2))
    return result["exit_code"]
