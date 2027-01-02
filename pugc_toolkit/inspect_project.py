"""Inspect a project's revision, placement budget and selected instances."""
from hashlib import sha256
import json
from pathlib import Path

from . import cli_protocol as cli, inspect_query, selection
from .game_space import SPACE, TRANSFORM
from .resources import PROFILE, load_placement_geometry
from .source_ref import read_source_ref, resolve_source_ref
from .ugc_project import _game_records, load_json, xyz
from .ugc_validation import ZONES, budget_rows, finite, project_errors


def read_project(path):
    if Path(path).suffix.lower() == ".pugc":
        raise cli.CliError(cli.INVALID, "invalid_project", "Inspect expects a project JSON.",
                           "Run pugc import MAP.pugc PROJECT.json, then inspect PROJECT.json.",
                           path=path, field="project")
    data = Path(path).read_bytes()
    project = json.loads(data)
    errors = project_errors(project)
    if errors:
        raise cli.CliError(cli.INVALID, "invalid_project", errors[0], "Validate the project for details.", path=path)
    return project, sha256(data).hexdigest()


def project_budget(project, profile, *, records=None):
    entries = project["instances"]
    if records is None:
        records = _game_records(project)["objects"]
    return [{key: row[key] for key in ("key", "label", "count", "limit", "remaining", "complete") if key in row}
            for row in budget_rows(records, load_json(profile), [entry["zone"] for entry in entries])]


def inspect(path, *, instance_id=None, assembly=None, zone=None, bounds=None, list_all=False,
            limit=20, offset=0, profile=PROFILE, geometry=None, terrain=False, source_ref_path=None):
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Expected a limit from 1 to 100 and a nonnegative offset")
    if bounds is not None and (len(bounds) != 6 or not all(finite(v) for v in bounds)
                               or any(lo > hi for lo, hi in zip(bounds[:3], bounds[3:]))):
        raise ValueError("Expected finite bounds ordered as xmin ymin zmin xmax ymax zmax")
    project, revision = read_project(path)
    ref = None
    if source_ref_path is not None:
        if list_all or offset or any(value is not None for value in (instance_id, assembly, zone, bounds)):
            raise cli.CliError(cli.USAGE, "invalid_arguments", "--source-ref selects one imported record.",
                               "Pass --source-ref without another placement selector or offset.")
        ref = read_source_ref(source_ref_path)
        instance_id = resolve_source_ref(project, ref, path)
    entries = project["instances"]
    game = _game_records(project)
    placements, omissions = [], []
    matches = 0
    selected = list_all or any(value is not None for value in (instance_id, assembly, zone, bounds))
    query = {key: value for key, value in (("ids", {instance_id} if instance_id is not None else None),
                                            ("assembly", assembly), ("zone", zone)) if value is not None}
    for entry, record in zip(entries, game["objects"], strict=True) if selected else ():
        if not selection.metadata_matches(entry, query):
            continue
        transform = record[TRANSFORM]
        position = xyz(transform["translation"])
        row = {**{k: entry[k] for k in ("id", "objectId", "assembly", "zone", "role", "source") if k in entry},
               TRANSFORM: transform}
        if ref is not None:
            row["source_ref"] = ref
        on_page = offset <= matches < offset + limit
        if geometry and (bounds is not None or on_page):
            from .placement_geometry import world_vertices

            try:
                vertices = world_vertices(geometry.mesh(row), transform)
                low, high = vertices.min(0).tolist(), vertices.max(0).tolist()
                row["bounds_cm"] = [low, high]
            except cli.CliError as exc:
                if exc.exit_code != cli.RESOURCE:
                    raise
                row["geometry_unavailable"] = exc.diagnostic["code"]
                low = high = position
        else:
            low = high = position
        if bounds and not selection.intersects(bounds, low, high):
            if bounds and row.get("geometry_unavailable"):
                omissions.append({"id": row["id"], "objectId": row["objectId"], "reason": row["geometry_unavailable"]})
            continue
        if on_page:
            placements.append(row)
        matches += 1
    if terrain:
        ground = []
        for row in placements:
            x, y, _ = xyz(row[TRANSFORM]["translation"])
            try:
                ground.append({"id": row["id"], "terrain_z_cm": geometry.height("terrain", x, y)})
            except cli.CliError as exc:
                if exc.exit_code != cli.RESOURCE:
                    raise
                ground.append({"id": row["id"], "geometry_unavailable": exc.diagnostic["code"]})
        for row, details in zip(placements, ground, strict=True):
            row["ground"] = details
    for row in placements:
        if reason := row.get("geometry_unavailable") or row.get("ground", {}).get("geometry_unavailable"):
            omissions.append({"id": row["id"], "objectId": row["objectId"], "reason": reason})
    return {"name": project["game"].get("name"), "project_sha256": revision,
            **({"ground_mode": project["ground_mode"]} if "ground_mode" in project else {}),
            "coordinate_space": SPACE, "project_schema": project["schema"],
            "instances": len(entries), "assemblies": len({entry["assembly"] for entry in entries}),
            "budget": project_budget(project, profile, records=game["objects"]), "matches": matches, "water_z_cm": 0,
            "next_offset": offset + limit if offset + limit < matches else None,
            "bounds_method": "mesh_aabb" if geometry else "pivots",
            "placements": placements, "coverage": "partial" if omissions else "complete",
            **({"missing_geometry": omissions[:limit], "missing_geometry_count": len(omissions)} if omissions else {})}


def add_arguments(parser):
    parser.add_argument("project", type=Path)
    parser.add_argument("--list", action="store_true", help="List placements in saved order using --offset and --limit")
    parser.add_argument("--id")
    parser.add_argument("--source-ref", type=Path, help="Resolve a saved-map pick response or a source_ref JSON object")
    parser.add_argument("--assembly")
    parser.add_argument("--zone", choices=ZONES)
    parser.add_argument("--bounds", type=float, nargs=6, metavar=("XMIN", "YMIN", "ZMIN", "XMAX", "YMAX", "ZMAX"))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--meshes", type=Path, help="Include native mesh bounds and use them for area selection")
    parser.add_argument("--terrain", action="store_true", help="Sample terrain at returned placement pivots")
    parser.add_argument("--base-level", type=Path)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--profile", type=Path, default=PROFILE)
    parser.add_argument("--summary", action="store_true", help="Summarize all matches, including geometric rows")
    parser.add_argument("--object-id", type=int)
    parser.add_argument("--ids", nargs="+")
    parser.add_argument("--role")
    parser.add_argument("--by", choices=("pivot", "mesh"), help="Select bounds by pivot or mesh AABB intersection")
    parser.add_argument("--group-by", choices=("objectId",), help="Show group counts across the whole selection")
    parser.add_argument("--row", help="Choose a geometric row ID from the overview")
    parser.add_argument("--expect-project-sha256", help="Use only the exact revision shown in inspect")
    parser.add_argument("--save-selection", type=Path, help="Save the exact membership and pose fingerprints")
    parser.add_argument("--near", help="Show placements nearest this existing ID")
    parser.add_argument("--radius-cm", type=float, help="Limit --near results by a radius in game cm")
    parser.add_argument("--save-assembly", type=Path, help="Export the full static selection as a new assembly template")
    parser.add_argument("--name", help="Local name for the reusable assembly")
    parser.add_argument("--origin-cm", type=float, nargs=3, metavar=("X", "Y", "Z"))
    parser.add_argument("--yaw-deg", type=float, help="World yaw of the assembly frame's local +X")
    parser.add_argument("--selection-file", type=Path, help="Use an exact verified inspect selection snapshot")


def run(args):
    if any(getattr(args, key, None) is not None for key in
           ("save_assembly", "name", "origin_cm", "yaw_deg", "selection_file")):
        from .assembly_extract import export

        try:
            if args.save_assembly is None:
                raise cli.CliError(cli.USAGE, "invalid_assembly_arguments", "Assembly options require --save-assembly.",
                                   "Choose a new output filename.")
            result = export(args)
        except cli.INPUT_ERRORS as exc:
            result = cli.from_error(exc, path=args.project, code="invalid_assembly")
        if args.json:
            return result
        print(json.dumps(result["data"] if result["exit_code"] == 0 else result["diagnostics"],
                         ensure_ascii=False, indent=2))
        return result["exit_code"]
    if inspect_query.requested(args):
        try:
            result = inspect_query.run(args)
        except cli.INPUT_ERRORS as exc:
            result = cli.from_error(exc, path=args.project, code="invalid_project")
        if args.json:
            return result
        print(json.dumps(result["data"] if result["exit_code"] == 0 else result["diagnostics"], ensure_ascii=False, indent=2))
        return result["exit_code"]
    try:
        geometry = None
        if args.meshes or args.terrain:
            geometry = load_placement_geometry(args.meshes, args.base_level)
        data = inspect(args.project, instance_id=args.id, assembly=args.assembly, zone=args.zone,
                       bounds=args.bounds, limit=args.limit if args.limit is not None else 20, offset=args.offset, profile=args.profile,
                       geometry=geometry, terrain=args.terrain, list_all=args.list, source_ref_path=args.source_ref)
        diagnostics = [cli.diagnostic(row["reason"], "Geometry coverage is incomplete.",
                                      "Supply the mesh or terrain resource.", instance_id=row["id"],
                                      object_id=row["objectId"]) for row in data.get("missing_geometry", ())]
        result = cli.response(data, diagnostics=diagnostics, exit_code=cli.RESOURCE if diagnostics else 0)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.project, code="invalid_project")
    if args.json:
        return result
    print(json.dumps(result["data"] if result["exit_code"] == 0 else result["diagnostics"],
                     ensure_ascii=False, indent=2))
    return result["exit_code"]
