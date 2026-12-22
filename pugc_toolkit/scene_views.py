"""Path-free session metadata and bounded, non-authoritative views of Scene IR."""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from . import cli_protocol as cli
from .game_space import SPACE
from .resources import PROFILE
from .scene_ir import PATCH, SCENE, _exact, _fail, _read, lower_patch, project_scene
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import finite

CAPSULE = "pugc-scene-session/1"
QUERY = "pugc-scene-view/1"
MAX_PAGE = 50
MAX_EDIT = 25
SAMPLE = 8
MAX_CELL = 2**53 - 1
FILTERS = ("key", "role", "objectId")
QUERIES = ("all", *FILTERS)
SQL_READS = {"all": "SELECT ordinal FROM placements ORDER BY placement_key",
             "key": "SELECT ordinal FROM placements WHERE placement_key = ? ORDER BY placement_key",
             "role": "SELECT ordinal FROM placements WHERE role = ? ORDER BY placement_key",
             "objectId": "SELECT ordinal FROM placements WHERE object_id = ? ORDER BY placement_key"}


def _scope_rows(scene, scope):
    return [row for row in scene["placements"] if all(row.get(k) == v for k, v in scope.items())]


def make_capsule(scene, variant, scope):
    if (not isinstance(variant, str) or not variant.strip() or len(variant) > 80
            or not isinstance(scope, dict) or set(scope) - {"assembly", "zone"}
            or any(not isinstance(v, str) or not v for v in scope.values())):
        _fail("invalid_session_scope", "Provide a named variant and optional exact assembly and zone.")
    rows = _scope_rows(scene, scope)
    if not rows:
        _fail("empty_session_scope", "No placements match the selected scope.")
    keys = sorted(r["key"] for r in rows)
    roles = sorted({r["role"] for r in rows if isinstance(r.get("role"), str) and r["role"]})
    capsule = {
        "schema": CAPSULE, "scene_schema": SCENE, "request_schema": QUERY,
        "variant": variant, "base_sha256": scene["project_sha256"], "profile": scene["profile"],
        "source_pugc_sha256": scene["source_pugc_sha256"], "scope": scope,
        "coordinate_space": SPACE, "units": {"position": "cm", "cell": "integer", "rotation": "xyzw quaternion",
                                             "scale": "unitless"}, "pivot": "native",
        "coverage": {"placements": len(rows), "scene_placements": len(scene["placements"]),
                     "keys_shown": min(SAMPLE, len(keys)), "roles_shown": min(SAMPLE, len(roles)),
                     "roles_total": len(roles)},
        "sample_keys": keys[:SAMPLE], "sample_roles": roles[:SAMPLE],
        "operations": {"view": ["grid", "sql"], "queries": list(QUERIES),
                       "plan": ["move_cells", "move_xy_cm"], "apply": "scene-ir lower",
                       "max_page": MAX_PAGE, "max_edit_targets": MAX_EDIT},
    }
    canonical = json.dumps(capsule, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    capsule["session_sha256"] = sha256(canonical.encode("utf-8")).hexdigest()
    return capsule


def _validate_session(scene, capsule):
    if not isinstance(capsule, dict) or capsule.get("schema") != CAPSULE:
        _fail("invalid_session", f"Expected a {CAPSULE} capsule.")
    if capsule.get("base_sha256") != scene["project_sha256"]:
        _fail("revision_conflict", "Capsule belongs to a different project revision.", status=cli.FAILED)
    current = make_capsule(scene, capsule.get("variant"), capsule.get("scope"))
    if not _exact(capsule, current):
        _fail("session_mismatch", "Capsule differs from the current scene, profile, units or contract.")
    return current


def _bounded_int(n):
    return type(n) is int and abs(n) <= MAX_CELL


def _exact_int(n):
    return finite(n) and abs(n) <= MAX_CELL and n == int(n)


def _grid_config(grid):
    if (not isinstance(grid, dict) or set(grid) != {"origin_xy_cm", "step_cm", "z_cm"}
            or not isinstance(grid["origin_xy_cm"], list) or len(grid["origin_xy_cm"]) != 2
            or not all(map(_bounded_int, grid["origin_xy_cm"])) or not _bounded_int(grid["step_cm"])
            or grid["step_cm"] <= 0 or not _bounded_int(grid["z_cm"])):
        _fail("invalid_grid", "Grid needs integer origin_xy_cm, positive step_cm and a single integer z_cm.")


def _cell(at, grid):
    if at[2] != grid["z_cm"] or not all(map(_exact_int, at[:2])):
        return None
    offset = [int(v) - o for v, o in zip(at[:2], grid["origin_xy_cm"], strict=True)]
    if any(v % grid["step_cm"] for v in offset):
        return None
    return tuple(v // grid["step_cm"] for v in offset)


def _grid_reasons(row, grid, cell, occupancy):
    reasons = []
    if row["readonly_reason"]:
        reasons.append(row["readonly_reason"])
    if row["source_ref"] is not None:
        reasons.append("imported_record_not_roundtripped_by_grid")
    if row["rotation_xyzw"] not in ([0, 0, 0, 1], [0, 0, 0, -1]):
        reasons.append("nonidentity_rotation")
    if row["scale"] != [1, 1, 1]:
        reasons.append("nonunit_scale")
    if row["at_cm"][2] != grid["z_cm"]:
        reasons.append("different_z_plane")
    elif cell is None:
        reasons.append("off_lattice")
    if cell is not None and occupancy[cell] != 1:
        reasons.append("shared_pivot_cell")
    return reasons


def _query_spec(request, capsule, plan):
    if not isinstance(request, dict) or request.get("schema") != QUERY:
        _fail("invalid_view_request", f"Expected {QUERY}.")
    if request.get("base_sha256") != capsule["base_sha256"] or request.get("variant") != capsule["variant"]:
        _fail("revision_conflict", "Request must name the selected variant and exact revision.", status=cli.FAILED)
    if request.get("session_sha256") != capsule["session_sha256"]:
        _fail("session_mismatch", "Request must refer to this exact session scope and contract.", status=cli.FAILED)
    kind = request.get("view")
    if kind not in ("grid", "sql"):
        _fail("invalid_view", "Use grid or sql.")
    common = {"schema", "variant", "base_sha256", "session_sha256", "view", "query", "params"}
    allowed = common | ({"grid"} if kind == "grid" else set())
    if set(request) - (allowed | ({"expect_keys", "move"} if plan else {"page"})) or not common <= set(request):
        _fail("invalid_view_request", "Unexpected or missing request fields.")
    query, params = request["query"], request["params"]
    if (not isinstance(query, str) or query not in QUERIES or not isinstance(params, list)
            or len(params) != (0 if query == "all" else 1)
            or (query in ("key", "role") and (not isinstance(params[0], str) or not params[0]))
            or (query == "objectId" and type(params[0]) is not int)):
        _fail("invalid_query", "Use query all with [] or key, role, objectId with one typed equality parameter.")
    grid = request.get("grid")
    if kind == "grid":
        _grid_config(grid)
    return kind, query, params, grid


def _matches(rows, kind, query, params):
    if kind == "sql":
        # Statements are fixed here; parameter values are never parsed as SQL.
        # ObjectID is encoded as canonical integer text to avoid SQLite's 64-bit integer limit.
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE placements (ordinal INTEGER, placement_key TEXT, role TEXT, object_id TEXT)")
            db.executemany("INSERT INTO placements VALUES (?, ?, ?, ?)",
                           ((i, r["key"], r["role"] if isinstance(r.get("role"), str) else None,
                             str(r["asset_ref"]["objectId"])) for i, r in enumerate(rows)))
            if query == "objectId":
                params = [str(params[0])]
            return [rows[i] for (i,) in db.execute(SQL_READS[query], params)]
    if query != "all":
        rows = [r for r in rows if (r["asset_ref"]["objectId"] if query == "objectId" else r.get(query)) == params[0]]
    return sorted(rows, key=lambda r: r["key"])


def prepare_view(scene, capsule, request, *, plan=False):
    """Evaluate a fixed relational query and optionally derive an exact native patch."""
    capsule = _validate_session(scene, capsule)
    kind, query, params, grid = _query_spec(request, capsule, plan)
    matches = _matches(_scope_rows(scene, capsule["scope"]), kind, query, params)
    # Grid pivot occupancy is scene-wide, even when the current capsule/page is filtered.
    occupancy = Counter()
    if grid:
        occupancy.update(cell for r in scene["placements"] if (cell := _cell(r["at_cm"], grid)) is not None)

    def reasons_for(row, cell):
        if grid:
            return _grid_reasons(row, grid, cell, occupancy)
        return [row["readonly_reason"]] if row["readonly_reason"] else []

    def describe(row):
        cell = _cell(row["at_cm"], grid) if grid else None
        reasons = reasons_for(row, cell)
        record = {f: value for f, value in row.items() if f != "role" or isinstance(value, str)}
        return {**record, **({"cell": list(cell) if cell is not None else None} if grid else {}),
                "coverage": "partial-readonly" if reasons else "lossless", "reasons": reasons}

    # 'lossless' concerns the supported move, not reconstruction of native payload from a page.
    summary = {"variant": capsule["variant"], "base_sha256": capsule["base_sha256"],
               "coordinate_space": SPACE, "session_sha256": capsule["session_sha256"],
               "scope": capsule["scope"], "view": kind,
               "order": "key ascending", "matches": len(matches)}
    if not plan:
        page = request.get("page", {})
        if not isinstance(page, dict) or page.keys() - {"offset", "limit"}:
            _fail("invalid_page", "Use page offset >= 0 and a limit from 1 to 50.")
        offset, limit = page.get("offset", 0), page.get("limit", 20)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_PAGE:
            _fail("invalid_page", "Use page offset >= 0 and a limit from 1 to 50.")
        count = sum(not reasons_for(r, _cell(r["at_cm"], grid) if grid else None) for r in matches)
        rows = [describe(row) for row in matches[offset:offset + limit]]
        return {**summary, "coverage": "lossless" if count == len(matches) else "partial-readonly",
                "grid": grid, "lossless": count, "partial_readonly": len(matches) - count, "rows": rows,
                "programmatic_path": "scene-ir read / lower (when allowed by Scene IR)",
                "page": {"offset": offset, "returned": len(rows),
                         "next_offset": offset + len(rows) if offset + len(rows) < len(matches) else None}}

    keys = request.get("expect_keys")
    if (not isinstance(keys, list) or not 1 <= len(keys) <= MAX_EDIT
            or not all(isinstance(k, str) and k for k in keys) or len(keys) != len(set(keys))):
        _fail("invalid_selection", f"Confirm 1 to {MAX_EDIT} unique exact keys; page position is not an identity.")
    actual = [r["key"] for r in matches]
    if sorted(keys) != actual:
        _fail("selection_conflict", f"Expected {len(keys)} exact keys; found {len(actual)}: {actual[:SAMPLE]!r}.",
              status=cli.FAILED, action="Read the selection again; confirm the full stable key set.")
    move = request.get("move")
    op = "move_cells" if grid else "move_xy_cm"
    if (not isinstance(move, dict) or set(move) != {"op", "delta"} or move["op"] != op
            or not isinstance(move["delta"], list) or len(move["delta"]) != 2
            or not all(map(_bounded_int if grid else finite, move["delta"])) or not any(move["delta"])):
        _fail("invalid_projection_move", f"Use {op} with two finite, nonzero in aggregate, {'integer cells' if grid else 'centimetres'}.")
    rows = [describe(row) for row in matches]
    for row in rows:
        if row["reasons"]:
            _fail("projection_readonly", f"{row['key']!r}: {', '.join(row['reasons'])}.",
                  action="Use a full scene-ir read/lower when supported; protected records cannot be edited.")
    delta = move["delta"]
    if grid:
        # Remove selected sources simultaneously (allow a whole row to shift together).
        for row in rows:
            occupancy[tuple(row["cell"])] -= 1
        for row in rows:
            target = tuple(a + b for a, b in zip(row["cell"], delta, strict=True))
            if occupancy[target]:
                _fail("occupied_grid_cell", f"Target pivot cell {target} for {row['key']!r} is occupied.")
            occupancy[target] += 1
        delta = [d * grid["step_cm"] for d in delta]
    preview, changes = [], []
    for row in rows:
        old = row["at_cm"]
        # Don't add zero to untouched components: preserve numeric representation as well as value.
        new = [a + d if d else a for a, d in zip(old[:2], delta, strict=True)] + [old[2]]
        if not all(map(finite, new)) or (grid and _cell(new, grid) != tuple(
                a + b for a, b in zip(row["cell"], move["delta"], strict=True))):
            _fail("invalid_projection_destination", f"{row['key']!r}: destination is not exactly representable.")
        if any(d and a == b for a, b, d in zip(old[:2], new[:2], delta, strict=True)):
            _fail("invalid_projection_destination", f"{row['key']!r}: a nonzero movement would disappear in rounding.")
        preview.append({"key": row["key"], "before_at_cm": old, "after_at_cm": new})
        changes.append({"key": row["key"], "source_ref": row["source_ref"], "set": {"at_cm": new}})
    patch = {"schema": PATCH, "base_sha256": capsule["base_sha256"], "coordinate_space": SPACE, "changes": changes}
    return {**summary, "coverage": "lossless", "preview": preview, "changed_keys": len(changes)}, patch


def add_arguments(sub):
    session = sub.add_parser("session", help="Write a portable capsule for an explicitly selected variant and revision")
    session.add_argument("project", type=Path)
    session.add_argument("--variant", required=True)
    session.add_argument("--expect-sha256", required=True)
    session.add_argument("--assembly")
    session.add_argument("--zone")
    session.add_argument("--out", type=Path, required=True)
    for name, helptext in (("view", "Read a bounded page from a session"),
                           ("plan", "Preview and generate a native patch for exactly confirmed keys")):
        command = sub.add_parser(name, help=helptext)
        command.add_argument("project", type=Path)
        command.add_argument("capsule", type=Path)
        command.add_argument("request", type=Path)
        if name == "plan":
            command.add_argument("--out", type=Path, required=True)


def run(args):
    from .ugc_project import check_project_output, _import_sources

    try:
        base, digest = _read(args.project)
        profile, profile_digest = _read(PROFILE)
        scene = project_scene(base, digest, profile, profile_digest)
        sources = (args.project, PROFILE, *_import_sources(base))
        artifact, output, diagnostics = None, None, []
        if args.ir_action == "session":
            if args.expect_sha256 != digest:
                _fail("revision_conflict", "Selected variant is not at the requested revision.", status=cli.FAILED)
            scope = {name: getattr(args, name) for name in ("assembly", "zone") if getattr(args, name) is not None}
            output = data = make_capsule(scene, args.variant, scope)
            artifact = "capsule"
        else:
            capsule, _ = _read(args.capsule)
            request, _ = _read(args.request)
            sources += (args.capsule, args.request)
            if args.ir_action == "view":
                data = prepare_view(scene, capsule, request)
            else:
                data, output = prepare_view(scene, capsule, request, plan=True)
                _, report = check_project_output(lower_patch(base, scene, output), profile)
                validation = cli.validation_response(report, args.project, "invalid_project")
                if not report["valid"]:
                    return _display(args, validation)
                diagnostics = validation["diagnostics"]
                artifact = "patch"
        paths = {}
        if artifact:
            dest, = output_paths([args.out], inputs=sources)
            if dest.suffix.lower() != ".json" or dest.name.lower().endswith(".pugc.json"):
                _fail("invalid_scene_output", "Choose a JSON output that is not a map or receipt.")
            payload = json_bytes(output)
            with lock_outputs((dest,)):
                output_paths([dest], inputs=sources)
                if dest.exists():
                    _fail("projection_output_exists", "Projection commands only write new files.",
                          status=cli.FAILED, action="Choose a new name for the capsule or previewed patch.")
                atomic_write(dest, payload)
            paths[artifact] = dest
            if artifact == "patch":
                data["patch_sha256"] = sha256(payload).hexdigest()
        result = cli.response(data, artifacts=paths, diagnostics=diagnostics)
    except (*cli.INPUT_ERRORS, sqlite3.Error) as exc:
        result = cli.from_error(exc, path=args.project, code="invalid_view_input")
    return _display(args, result)


def _display(args, result):
    if args.json:
        return result
    print(json.dumps(result["diagnostics"] if result["exit_code"] else result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
