"""Revision-bound placement summaries, exact pages and selection snapshots."""
from collections import Counter
from pathlib import Path

from . import cli_protocol as cli, selection
from .game_space import SPACE, TRANSFORM
from .resources import load_placement_geometry
from .source_ref import SOURCE_INDEX, read_source_ref, resolve_source_ref
from .ugc_project import _game_records, _import_sources, load_json
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import budget_rows


def requested(args):
    return any(getattr(args, key, None) is not None for key in
               ("row", "group_by", "object_id", "role", "ids", "by", "save_selection",
                "expect_project_sha256", "near", "radius_cm")) or getattr(args, "summary", False)


def _arguments(args):
    query = {key: value for key, value in (("assembly", args.assembly), ("zone", args.zone), ("role", args.role),
             ("objectId", args.object_id), ("bounds_cm", args.bounds)) if value is not None}
    if args.id and args.ids:
        raise selection.bad("--ids", "Use --id or --ids, not both.", status=cli.USAGE)
    if ids := args.ids or ([args.id] if args.id else None):
        query["ids"] = ids
    if args.by is not None or args.bounds:
        query["by"] = args.by or ("mesh" if args.meshes else "pivot")
    return query


def _line_filter(query, row, members):
    box = selection.bounds_of(members)
    if "bounds_cm" in query:
        existing = query["bounds_cm"]
        box = [*(max(a, b) for a, b in zip(box[:3], existing[:3], strict=True)),
               *(min(a, b) for a, b in zip(box[3:], existing[3:], strict=True))]
    return {**query, "objectId": row["objectId"], "bounds_cm": box, "by": "pivot"}


def _near(args, entries, rows, query):
    if args.near not in entries:
        raise selection.bad("--near", "Center placement does not exist.", path=args.project, instance_id=args.near)
    if args.radius_cm is not None and (not selection.finite(args.radius_cm) or args.radius_cm <= 0):
        raise selection.bad("--radius-cm", "Radius must be positive.", path=args.project)
    center = selection.pivot(entries[args.near])
    distances = {row["id"]: sum((point - origin) ** 2 for point, origin in zip(selection.pivot(row), center, strict=True))
                 for row in rows}
    rows = sorted((row for row in rows if args.radius_cm is None or distances[row["id"]] <= args.radius_cm ** 2),
                  key=lambda row: (distances[row["id"]], row["id"]))
    # A near-query snapshot locks its exact membership and poses, not names
    # derived from a distance ordering on future revisions.
    if rows:
        query = {"ids": [row["id"] for row in rows]}
    return rows, query


def run(args):
    from .inspect_project import read_project

    if args.limit is None:
        args.limit = 3 if args.summary and not args.list else 20
    if not 1 <= args.limit <= 100 or args.offset < 0:
        raise selection.bad("--limit", "Expected a limit from 1 to 100 and nonnegative offset.", status=cli.USAGE)
    project, revision = read_project(args.project)
    if args.expect_project_sha256 is not None and args.expect_project_sha256.lower() != revision:
        raise selection.bad("project_sha256", "The project changed since inspection.",
                            path=args.project, code="revision_conflict", status=cli.FAILED,
                            expected_sha256=args.expect_project_sha256, current_sha256=revision)
    query = _arguments(args)
    if args.source_ref:
        if query or args.row or args.near or args.offset or args.list:
            raise selection.bad("--source-ref", "Resolve one source_ref without another selection.",
                                status=cli.USAGE)
        ref = read_source_ref(args.source_ref)
        query = {"ids": [resolve_source_ref(project, ref, args.project)]}
    else:
        ref = None
    if args.terrain:
        raise selection.bad("--terrain", "Use the placement list outside summary/selection mode for terrain samples.",
                            status=cli.USAGE)
    if args.radius_cm is not None and not args.near:
        raise selection.bad("--radius-cm", "Supply --near with a known placement ID.", status=cli.USAGE)
    if args.row and query.get("by") == "mesh":
        raise selection.bad("--row", "Row locking is based on pivot locations; use --by pivot.", status=cli.USAGE)
    if args.row and args.near:
        raise selection.bad("--row", "Choose a row or inspect neighbors, not both.", status=cli.USAGE)
    if args.save_selection and args.row and not args.expect_project_sha256:
        raise selection.bad("--expect-project-sha256", "Pin the revision shown when these row labels were proposed.",
                            status=cli.USAGE)
    records = _game_records(project)["objects"]
    entries = {row["id"]: {**row, TRANSFORM: raw[TRANSFORM], "game_original": raw}
               for row, raw in zip(project["instances"], records, strict=True)}
    if args.save_selection and project["schema"] != 2:
        raise selection.bad("--save-selection", "Migrate to native game space before saving an editable selection.",
                            path=args.project)
    geometry = load_placement_geometry(args.meshes, args.base_level) if query.get("by") == "mesh" else None
    if query:
        selection.normalize(query, path=args.project)
    rows = [] if args.id == "" else selection.matching(entries, query, geometry=geometry, path=args.project, require_ids=False)
    if args.near:
        rows, query = _near(args, entries, rows, query)
    approved = project.get("approved_road", {})
    groups = selection.detect_lines(rows)
    explained = {row["id"] for _, group in groups for row in group}
    if args.row:
        picked = next((pair for pair in groups if pair[0]["row"] == args.row), None)
        if picked is None:
            raise selection.bad("--row", f"No geometric row {args.row!r} in the current overview.", path=args.project)
        descriptor, rows = picked
        query = _line_filter(query, descriptor, rows)
        if {row["id"] for row in selection.matching(entries, query)} != {row["id"] for row in rows}:
            raise selection.bad("--row", "A row's bounds also match other records; select exact IDs instead.",
                                path=args.project)
    else:
        descriptor = None
    models = Counter(row["objectId"] for row in rows)
    ordered = sorted(models.items(), key=lambda item: (-item[1], item[0]))
    budget = budget_rows([row["game_original"] for row in rows], load_json(args.profile), [row["zone"] for row in rows])
    protected = Counter(reason for row in rows if (reason := selection.protection(row, approved)) is not None)
    data = {"project_sha256": revision, "coordinate_space": SPACE, "matches": len(rows),
            "method": "row_pivots" if descriptor else query.get("by", "pivot"),
            "bounds_cm": selection.bounds_of(rows), "coverage": "complete",
            "budget": {row["key"]: row["weight"] for row in budget if row["weight"] or row["key"] == "main"},
            "budget_complete": all(row["complete"] for row in budget),
            "protected_count": sum(protected.values()), "examples": [row["id"] for row in rows[:3]],
            "models": ordered[:5], "models_count": len(ordered)}
    if protected:
        data["protected"] = dict(protected)
    if descriptor:
        data["row"] = descriptor
    elif args.summary:
        data.update(rows_count=len(groups), rows=[item for item, _ in groups[args.offset:args.offset + args.limit]],
                    unexplained=len(rows) - len(explained))
        if groups:
            data["direction_note"] = "Near/far needs a viewpoint; rows have no assigned role."
    if args.group_by:
        data["group_by"] = args.group_by
        data["groups"] = ordered[args.offset:args.offset + args.limit]
    page = rows[args.offset:args.offset + args.limit]
    total = len(rows) if args.list or not (args.summary or args.group_by) else (
        len(ordered) if args.group_by else len(groups))
    data["next_offset"] = args.offset + args.limit if args.offset + args.limit < total else None
    if args.list or not (args.summary or args.group_by or args.save_selection):
        data["placements"] = [{**{key: row[key] for key in ("id", "objectId", "assembly", "zone", "role", "source",
                                                            TRANSFORM) if key in row},
                               **({"source_ref": ref} if ref else {})} for row in page]
    elif args.summary:
        data["exact_page"] = "Use --list with the same filters; add --row ROW to narrow."
    artifacts = {}
    if args.save_selection:
        if not rows or not query.keys() - {"by"}:
            raise selection.bad("--save-selection", "Select a nonempty row or explicit filter before saving.", path=args.project)
        if len(rows) != len({row["id"] for row in rows}):
            raise selection.bad("--save-selection", "Selection IDs are not unique.", path=args.project)
        destination, = output_paths((args.save_selection,), inputs=(args.project, args.profile, args.meshes,
                                                                     args.base_level, args.source_ref,
                                                                     *_import_sources(project)))
        indices = {row["id"]: row[SOURCE_INDEX] for row in project["instances"] if "game_original" in row
                   and type(row.get(SOURCE_INDEX)) is int and row[SOURCE_INDEX] >= 0}
        counts = Counter(indices.values())
        snapshot = selection.saved(revision, query, rows, method=data["method"],
                                   source_sha=(project.get("import_source") or {}).get("pugc_sha256"),
                                   source_indices={key: value for key, value in indices.items() if counts[value] == 1})
        with lock_outputs((destination,)):
            if destination.exists():
                selection.read_saved(destination)  # Never overwrite an unrelated file.
            atomic_write(destination, json_bytes(snapshot))
        data["selection_sha256"] = snapshot["selection_sha256"]
        artifacts["selection"] = destination
    diagnostics = [] if rows else [cli.diagnostic("selection_empty", "No placements matched.",
                                                "Use --summary without the filter or check the exact ID.",
                                                path=args.project, severity="warning")]
    return cli.response(data, artifacts=artifacts, diagnostics=diagnostics)
