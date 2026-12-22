"""Check a set of geometry requirements against one saved map."""
from functools import cache, lru_cache
import json
from pathlib import Path
from zlib import error as ZlibError

from . import cli_protocol as cli
from .game_space import HORIZONTAL_AXES, SPACE, TRANSFORM, placements_by_id
from .joint_refs import digest_valid, oriented, selector_error, vector
from .resources import MESHES, file_sha256, load_placement_geometry
from .source_ref import is_sha256, source_ref
from .ugc_project import load_json, read_saved_pair, xyz
from .ugc_validation import finite
from .validate_pugc import add_saved_map_options, saved_map_report

COMMON_FIELDS = {"id", "type", "tolerance_cm"}
CHECK_FIELDS = {
    "gap": {"anchor", "other", "axis", "support", "expected_cm"},
    "joint": {"a", "b", "expected_gap_cm", "offset_cm", "angle_tolerance_deg", "surface_check_cm", "mesh_sha256"},
    "bounds": {"ids", "expected_cm"},
    "position": {"instance", "expected_cm"},
    "clear_volume": {"min_cm", "max_cm", "exclude_ids", "mesh_sha256"},
    "walkable_route": {"points_cm", "width_cm", "height_cm", "max_step_cm", "step_cm", "support_band_cm",
                       "max_slope_deg", "terrain"},
    "footprint_support": {"instance", "samples"},
    "rests_on": {"instance", "on", "contact_points_cm", "contact_band_cm", "max_surface_delta_cm",
                 "surface_z_range_cm", "mesh_sha256", "details"},
    "overhead": {"ids", "points_cm", "width_cm", "step_cm", "height_range_cm", "min_fraction", "mesh_sha256", "details"},
}
VOLUME_ERRORS = (*cli.INPUT_ERRORS, EOFError, ZlibError)


def add_arguments(parser):
    parser.add_argument("pugc", type=Path)
    parser.add_argument("checks", type=cli.request_path, help="Checks in game centimetres, or '-' for standard input")
    parser.add_argument("--meshes", type=Path, default=MESHES)
    parser.add_argument("--base-level", type=Path, help="Local verified island GLB for terrain contact checks")
    add_saved_map_options(parser)


def _invalid(path, field, message):
    raise cli.CliError(cli.INVALID, "invalid_checks", message,
                       "Correct the checks and retry the command.", path=path, field=field)


def _ids(check):
    if check["type"] in {"position", "footprint_support"}:
        return [check.get("instance")]
    return [check.get("anchor"), check.get("other")] if check["type"] == "gap" else check.get("ids")


def _valid_point(value):
    return isinstance(value, list) and len(value) == 3 and all(map(finite, value))


def _valid_names(value):
    return (isinstance(value, list) and bool(value) and all(isinstance(key, str) and key for key in value)
            and len(set(value)) == len(value))


def _valid_range(value):
    return (isinstance(value, list) and len(value) == 2 and all(map(finite, value)) and value[0] <= value[1])


def _valid_bounds(value):
    return (isinstance(value, list) and len(value) == 2
            and all(map(_valid_point, value))
            and all(lo <= hi for lo, hi in zip(*value, strict=True)))


def _volume_bounds(check, tolerance):
    return ([float(value) + tolerance for value in check["min_cm"]],
            [float(value) - tolerance for value in check["max_cm"]])


def _read_checks(path):
    try:
        request = cli.read_request(path)
    except ValueError as exc:
        _invalid(path, "checks", str(exc))
    if (not isinstance(request, dict) or request.keys() != {"schema", "checks"}
            or type(request["schema"]) is not int or request["schema"] != 1):
        _invalid(path, "schema", "Expected a schema 1 object with checks.")
    return parse_checks(request["checks"], path)


def parse_checks(checks, path):
    if not isinstance(checks, list) or not checks:
        _invalid(path, "checks", "Expected a nonempty array of checks.")
    ids_seen = set()
    for index, check in enumerate(checks):
        field = f"checks[{index}]"
        if not isinstance(check, dict):
            _invalid(path, field, "Expected a check object.")
        name, kind = check.get("id"), check.get("type")
        if not isinstance(name, str) or not name or name in ids_seen:
            _invalid(path, f"{field}.id", "Expected a nonempty, unique check ID.")
        ids_seen.add(name)
        if not isinstance(kind, str) or kind not in CHECK_FIELDS:
            _invalid(path, f"{field}.type", "Expected one of " + ", ".join(CHECK_FIELDS) + ".")
        if check.keys() - COMMON_FIELDS - CHECK_FIELDS[kind]:
            _invalid(path, field, "Unknown field for this check type.")
        tolerance = check.get("tolerance_cm", 0 if kind == "clear_volume" else 1)
        if not finite(tolerance) or tolerance < 0:
            _invalid(path, f"{field}.tolerance_cm", "Expected a finite, nonnegative tolerance.")
        if (kind in {"clear_volume", "rests_on", "overhead"} and "mesh_sha256" in check
                and (not is_sha256(check["mesh_sha256"]) or check["mesh_sha256"].lower() != check["mesh_sha256"])):
            _invalid(path, f"{field}.mesh_sha256", "Expected a lowercase SHA-256.")
        if kind == "joint":
            for side in ("a", "b"):
                if error := selector_error(check.get(side), addressed=True):
                    _invalid(path, f"{field}.{side}", error)
            if check["a"]["id"] == check["b"]["id"]:
                _invalid(path, f"{field}.b.id", "Select a different placement.")
            gap, angle = check.get("expected_gap_cm", 0), check.get("angle_tolerance_deg", .5)
            if not finite(gap) or (gap != 0 and not oriented(check["a"])):
                _invalid(path, f"{field}.expected_gap_cm", "A nonzero finite gap requires a normal on a.")
            if not finite(angle) or not 0 <= angle <= 10:
                _invalid(path, f"{field}.angle_tolerance_deg", "Expected a tolerance from 0 to 10 degrees.")
            if "offset_cm" in check and not vector(check["offset_cm"]):
                _invalid(path, f"{field}.offset_cm", "Expected three finite local centimetres.")
            if "surface_check_cm" in check and (not finite(check["surface_check_cm"]) or check["surface_check_cm"] < 0):
                _invalid(path, f"{field}.surface_check_cm", "Expected a nonnegative finite mesh witness tolerance.")
            if "mesh_sha256" in check and not digest_valid(check["mesh_sha256"]):
                _invalid(path, f"{field}.mesh_sha256", "Expected a lowercase SHA-256.")
            continue
        if kind == "clear_volume":
            for corner in ("min_cm", "max_cm"):
                if not _valid_point(check.get(corner)):
                    _invalid(path, f"{field}.{corner}", "Expected three finite game XYZ coordinates.")
            lower, upper = _volume_bounds(check, tolerance)
            if not all(finite(lo) and finite(hi) and lo < hi for lo, hi in zip(lower, upper, strict=True)):
                _invalid(path, field, "The volume must have positive size on every axis after applying tolerance.")
            exclude = check.get("exclude_ids", [])
            if (not isinstance(exclude, list) or not all(isinstance(key, str) and key for key in exclude)
                    or len(set(exclude)) != len(exclude)):
                _invalid(path, f"{field}.exclude_ids", "Expected distinct placement IDs.")
            continue
        if kind in {"rests_on", "overhead"} and type(check.get("details", False)) is not bool:
            _invalid(path, f"{field}.details", "Expected a boolean.")
        if kind == "rests_on":
            target, ids = check.get("instance"), check.get("on")
            if not isinstance(target, str) or not target:
                _invalid(path, f"{field}.instance", "Expected a placement ID.")
            if not _valid_names(ids) or target in ids:
                _invalid(path, f"{field}.on", "Expected distinct placement IDs excluding the target.")
            point_set = check.get("contact_points_cm")
            if "contact_points_cm" in check and (
                    not isinstance(point_set, list) or not 1 <= len(point_set) <= 512
                    or not all(map(_valid_point, point_set)) or len({tuple(p) for p in point_set}) != len(point_set)):
                _invalid(path, f"{field}.contact_points_cm", "Expected 1–512 distinct local XYZ contacts in cm.")
            for key in ("contact_band_cm", "max_surface_delta_cm"):
                if key in check and (not finite(check[key]) or check[key] < 0):
                    _invalid(path, f"{field}.{key}", "Expected finite nonnegative centimetres.")
            if "surface_z_range_cm" in check and not _valid_range(check["surface_z_range_cm"]):
                _invalid(path, f"{field}.surface_z_range_cm", "Expected an ordered finite game Z band.")
            continue
        if kind in {"walkable_route", "overhead"}:
            points = check.get("points_cm")
            if (not isinstance(points, list) or not 2 <= len(points) <= 512 or not all(map(_valid_point, points))
                    or any(first[:2] == second[:2] for first, second in zip(points, points[1:]))):
                _invalid(path, f"{field}.points_cm", "Expected 2–512 XYZ points with distinct XY on each leg.")
            if kind == "overhead":
                if "tolerance_cm" in check:
                    _invalid(path, f"{field}.tolerance_cm", "Use height_range_cm and min_fraction for this check.")
                if not _valid_names(check.get("ids")):
                    _invalid(path, f"{field}.ids", "Expected distinct selected roof placements.")
                for key in ("width_cm", "step_cm"):
                    if key == "step_cm" and key not in check:
                        continue
                    if not finite(check.get(key)) or check[key] <= 0:
                        _invalid(path, f"{field}.{key}", "Expected a positive finite size.")
                band, fraction = check.get("height_range_cm"), check.get("min_fraction")
                if not _valid_range(band) or not 0 <= band[0] < band[1]:
                    _invalid(path, f"{field}.height_range_cm", "Expected increasing heights above the route.")
                if not finite(fraction) or not 0 < fraction <= 1:
                    _invalid(path, f"{field}.min_fraction", "Expected a fraction greater than zero and at most one.")
                continue
            for key in ("width_cm", "height_cm", "max_step_cm", "step_cm", "support_band_cm", "max_slope_deg"):
                if key not in check and key in {"step_cm", "support_band_cm", "max_slope_deg"}:
                    continue
                value = check.get(key)
                if not finite(value) or (value < 0 if key in {"max_step_cm", "max_slope_deg"} else value <= 0):
                    _invalid(path, f"{field}.{key}", "Expected a finite size in range.")
            if check.get("max_slope_deg", 45) >= 90 or check["max_step_cm"] + tolerance >= check["height_cm"]:
                _invalid(path, field, "The slope must be below 90° and step plus tolerance must be below height.")
            if type(check.get("terrain", False)) is not bool:
                _invalid(path, f"{field}.terrain", "Expected a boolean.")
            continue
        ids = _ids(check)
        if (not isinstance(ids, list) or not ids or not all(isinstance(item, str) and item for item in ids)
                or len(set(ids)) != len(ids)):
            _invalid(path, field, "Expected distinct, nonempty placement IDs.")
        expected = check.get("expected_cm")
        if kind == "footprint_support":
            samples = check.get("samples", 7)
            if type(samples) is not int or not 2 <= samples <= 32:
                _invalid(path, f"{field}.samples", "Expected 2–32 samples per axis.")
        elif kind == "position":
            if not _valid_point(expected):
                _invalid(path, f"{field}.expected_cm", "Expected three finite game XYZ coordinates.")
        elif kind == "bounds":
            if not _valid_bounds(expected):
                _invalid(path, f"{field}.expected_cm", "Expected lower and upper XYZ corners in game centimetres.")
        else:
            if not finite(expected) or expected < 0:
                _invalid(path, f"{field}.expected_cm", "Expected a finite, nonnegative gap.")
            if check.get("axis", "+X") not in HORIZONTAL_AXES:
                _invalid(path, f"{field}.axis", "Expected +X, -X, +Y or -Y.")
            if "support" in check and check["support"] not in ("terrain", "water"):
                _invalid(path, f"{field}.support", "Expected terrain or water.")
    return checks


def _measure(check, items, get_geometry, tolerance):
    expected = check["expected_cm"]
    if check["type"] == "position":
        actual = xyz(items[0][TRANSFORM]["translation"])
        return {"position_cm": actual,
                "fits": all(abs(a - b) <= tolerance for a, b in zip(actual, expected, strict=True))}
    geometry = get_geometry()
    from .placement_geometry import assembly_bounds, measure_gap

    if check["type"] == "gap":
        anchor, other = items
        return measure_gap(anchor, other, check.get("axis", "+X"), geometry,
                           expected=expected, tolerance=tolerance, support=check.get("support"))
    bounds = assembly_bounds(items, geometry)
    fits = all(abs(value - target) <= tolerance
               for actual, corner in zip(bounds, expected, strict=True)
               for value, target in zip(actual, corner, strict=True))
    return {"bounds_cm": bounds, "fits": fits}


def _check(check, placements, get_geometry, meshes, path, index):
    ids = _ids(check)
    tolerance = check.get("tolerance_cm", 1)
    row = {"id": check["id"], "type": check["type"], "ids": ids,
           "expected_cm": check["expected_cm"], "tolerance_cm": tolerance}
    field = f"checks[{index}]"
    missing = [item for item in ids if item not in placements]
    if missing:
        problem = cli.diagnostic("placement_missing", "The saved map lacks a requested instance.",
                                 "Compare the requested IDs with the map's companion JSON.",
                                 path=path, field=field, instance_id=missing[0])
        return {**row, "status": "fail", "missing_ids": missing}, problem
    try:
        result = _measure(check, [placements[item] for item in ids], get_geometry, tolerance)
        # Keep other checks reportable if a damaged mesh yields nonfinite measurements.
        json.dumps(result, allow_nan=False)
    except cli.INPUT_ERRORS as exc:
        error = cli.from_error(exc, path=meshes, code="measurement_unavailable")
        problem = {**error["diagnostics"][0], "field": field}
        return {**row, "status": "unavailable"}, problem
    if result["fits"]:
        return {**row, **result, "status": "pass"}, None
    problem = cli.diagnostic(f"{check['type']}_mismatch", "The measurement did not satisfy the requested check.",
                             "Review the measured geometry and its tolerance.", path=path, field=field)
    return {**row, **result, "status": "fail"}, problem


def _check_volume(check, placements, load_mesh, meshes, path, index, origins, *, all_obstacles=False):
    archive = meshes or MESHES
    pin = check.get("mesh_sha256")

    def check_pin():
        try:
            return file_sha256(archive) == pin
        except OSError:
            return False

    def changed():
        diagnostic = cli.diagnostic("mesh_snapshot_mismatch", "Native mesh archive does not match the requested revision.",
                                    "Use the pinned ZIP or refresh the corridor measurement.",
                                    path=archive, field=f"checks[{index}].mesh_sha256", check_id=check["id"])
        return {**check, "tolerance_cm": check.get("tolerance_cm", 0), "status": "unavailable",
                "coverage": "partial", "obstacle_count": 0,
                "obstacles": [], "missing_geometry": []}, [diagnostic]

    if pin is not None and not check_pin():
        return changed()
    tolerance = check.get("tolerance_cm", 0)
    lower, upper = _volume_bounds(check, tolerance)
    count, obstacles, missing = 0, [], []
    excluded = set(check.get("exclude_ids", []))
    for item in placements:
        key, oid = item["id"], item["objectId"]
        if key in excluded:
            continue
        identity = {"instance_id": key, "object_id": oid}
        mesh, error = load_mesh(oid)
        reason = None
        if error is None:
            try:
                reason = mesh.obstruction(item[TRANSFORM], lower, upper)
            except VOLUME_ERRORS as exc:
                error = cli.from_error(exc, path=meshes, code="measurement_unavailable")["diagnostics"][0]["code"]
        if error is not None:
            missing.append({**identity, "code": error})
        if reason is not None:
            count += 1
            if all_obstacles or len(obstacles) < 10:
                obstacle = {**identity, "reason": reason, "source_ref": item["source_ref"]}
                if key in origins:
                    obstacle["origin"] = origins[key]
                obstacles.append(obstacle)

    if pin is not None and not check_pin():
        return changed()
    row = {**check, "tolerance_cm": tolerance, "obstacle_count": count, "obstacles": obstacles,
           "missing_geometry": missing, "coverage": "partial" if missing else "complete",
           "status": "unavailable" if missing else "fail" if count else "pass"}
    diagnostics = []
    field = f"checks[{index}]"
    if obstacles:
        first = obstacles[0]
        diagnostics.append(cli.diagnostic(
            "clear_volume_blocked", "Static geometry occupies the requested volume.",
            "Resolve the obstacle with inspect --source-ref in the imported project or change the requested volume.",
            path=path, field=field, check_id=check["id"],
            instance_id=first["instance_id"], object_id=first["object_id"],
        ))
    if missing:
        first = missing[0]
        diagnostics.append(cli.diagnostic(
            "clear_volume_unavailable", "Some static placements could not be checked.",
            "Read missing_geometry and provide readable meshes with --meshes and the [geometry] extra.",
            path=meshes, field=field, check_id=check["id"],
            instance_id=first["instance_id"], object_id=first["object_id"],
        ))
    return row, diagnostics


def _check_support(check, placements, static, get_geometry, path, index):
    field = f"checks[{index}]"
    identity = {"id": check["id"], "type": check["type"]}
    try:
        geometry = get_geometry()
        from .route_measurement import footprint_support, walkable_route

        if check["type"] == "walkable_route":
            result = walkable_route(check, static, geometry)
        else:
            result = footprint_support(check, placements[check["instance"]], geometry)
        json.dumps(result, allow_nan=False)
    except (*VOLUME_ERRORS, RuntimeError) as exc:
        diag = cli.diagnostic("support_unavailable", str(exc),
                              "Check placement IDs, meshes and the terrain source.", path=path,
                              field=field, check_id=check["id"])
        return {**identity, "status": "unavailable", "coverage": "partial"}, diag
    diagnostic = None
    if result["status"] != "pass":
        issue = (result["issues"] or [{}])[0]
        obstacle = issue.get("obstacle", {})
        diagnostic = cli.diagnostic(
            f"{check['type']}_{result['status']}", "The sampled render geometry did not satisfy the check.",
            "Read the sampled positions and issues to locate the missing support or obstruction.",
            path=path, field=field, check_id=check["id"], instance_id=obstacle.get("instance_id", check.get("instance")),
            object_id=obstacle.get("object_id"))
    return {**identity, **result}, diagnostic


def _check_contact(check, static, get_geometry, path, index):
    field = f"checks[{index}]"
    kind = check["type"]
    identity = {"id": check["id"], "type": kind, "coordinate_space": "game-xyz-cm", "units": "cm"}
    ids = [check["instance"], *check["on"]] if kind == "rests_on" else check["ids"]
    missing = [key for key in ids if key not in static]
    if missing:
        diag = cli.diagnostic("placement_missing", "Requested static placement not found.",
                              "Check instance IDs and the saved map's receipt.", path=path, field=field,
                              check_id=check["id"], instance_id=missing[0])
        return {**identity, "coverage": "complete", "status": "fail", "missing_ids": missing}, diag
    try:
        geometry = get_geometry()
        from .contact_geometry import overhead, rests_on
        digest = file_sha256(geometry.meshes) if geometry.meshes.is_file() else None
        if check.get("mesh_sha256", digest) != digest:
            raise cli.CliError(cli.RESOURCE, "mesh_snapshot_mismatch", "Native mesh archive revision differs.",
                               "Use the ZIP named in the measurement or refresh the requirement.",
                               path=geometry.meshes)
        selected = [static[key] for key in ids]
        result = (rests_on(check, selected[0], selected[1:], geometry) if kind == "rests_on"
                  else overhead(check, selected, geometry))
        if file_sha256(geometry.meshes) != digest:
            raise cli.CliError(cli.RESOURCE, "mesh_snapshot_changed", "Mesh ZIP changed during measurement.",
                               "Retry with a stable local ZIP.", path=geometry.meshes)
        json.dumps(result, allow_nan=False)
    except (*VOLUME_ERRORS, RuntimeError) as exc:
        failure = cli.from_error(exc, path=path, code=f"{kind}_unavailable")["diagnostics"][0]
        return {**identity, "status": "unavailable", "coverage": "partial"}, {
            **failure, "field": field, "check_id": check["id"]}
    diagnostic = None if result["status"] == "pass" else cli.diagnostic(
        f"{kind}_mismatch", "Required mesh contact or sampled roof coverage was not met.",
        "Review the worst contact or first missed point.", path=path, field=field, check_id=check["id"],
        instance_id=check.get("instance"))
    return {**identity, "mesh_sha256": digest, **result}, diagnostic


def _check_joint(check, placements, get_geometry, path, index):
    field = f"checks[{index}]"
    a, b = check["a"]["id"], check["b"]["id"]
    identity = {"id": check["id"], "type": "joint", "a": a, "b": b,
                "client_collision": "unknown", "coordinate_space": SPACE}
    if missing := [key for key in (a, b) if key not in placements]:
        problem = cli.diagnostic("placement_missing", "Expected static joint instance not found.",
                                 "Compare the saved instance IDs with the request.",
                                 path=path, field=field, instance_id=missing[0], check_id=check["id"])
        return {**identity, "status": "fail", "coverage": "complete", "missing_ids": missing}, problem
    try:
        geometry = get_geometry()
        from .joint_geometry import measure

        result = measure(check, placements[a], placements[b], geometry)
        json.dumps(result, allow_nan=False)
    except (*VOLUME_ERRORS, RuntimeError) as exc:
        problem = cli.from_error(exc, path=path, code="joint_unavailable")["diagnostics"][0]
        return {**identity, "status": "unavailable", "coverage": "partial"}, {
            **problem, "field": field, "check_id": check["id"]}
    problem = None
    if result["status"] != "pass":
        problem = cli.diagnostic("joint_mismatch", f"Joint between {a} and {b} is out of tolerance.",
                                 "Review signed gap, in-plane error, normals and optional triangle witnesses.",
                                 path=path, field=field, instance_id=b, check_id=check["id"])
    return {**identity, **result}, problem


def verify_decoded(raw, receipt, checks, *, profile, allowed_ids, strict_scale=False, map_path,
                   checks_path, meshes, base_level, origins=None, all_obstacles=False):
    report = saved_map_report(raw, receipt, profile, allowed_ids, strict_scale=strict_scale)
    data = {"pugc_sha256": receipt["pugc_sha256"], "valid": report["valid"], "checks": []}
    validation = cli.validation_response(report, map_path, "invalid_map", data=data)
    if not report["valid"]:
        return validation
    diagnostics = validation["diagnostics"]

    @cache
    def get_geometry():
        return load_placement_geometry(meshes, base_level)

    placements = placements_by_id(raw, receipt)

    @cache
    def static_placements():
        return sorted(({**item, "source_ref": source_ref(data["pugc_sha256"], index)}
                       for index, (item, record) in enumerate(zip(placements.values(), raw["objects"], strict=True))
                       if record["deviceIndex"] == -1), key=lambda item: item["id"])

    @lru_cache(maxsize=64)
    def load_volume_mesh(oid):
        try:
            geometry = get_geometry()
            from .volume_geometry import VolumeMesh

            return VolumeMesh(geometry.mesh({"id": None, "objectId": oid})), None
        except (*VOLUME_ERRORS, RuntimeError) as exc:
            return None, cli.from_error(exc, path=meshes, code="measurement_unavailable")["diagnostics"][0]["code"]

    for index, check in enumerate(checks):
        if check["type"] == "clear_volume":
            if unknown := set(check.get("exclude_ids", [])) - placements.keys():
                _invalid(checks_path, f"checks[{index}].exclude_ids", f"Unknown placements: {sorted(unknown)}.")
            row, problems = _check_volume(check, static_placements(), load_volume_mesh, meshes,
                                          checks_path, index, origins or {}, all_obstacles=all_obstacles)
            data["checks"].append(row)
            diagnostics.extend(problems)
            continue
        if check["type"] == "joint":
            row, diagnostic = _check_joint(check, {item["id"]: item for item in static_placements()},
                                           get_geometry, checks_path, index)
        elif check["type"] in {"rests_on", "overhead"}:
            row, diagnostic = _check_contact(check, {item["id"]: item for item in static_placements()},
                                             get_geometry, checks_path, index)
        elif check["type"] in {"walkable_route", "footprint_support"}:
            row, diagnostic = _check_support(check, placements, static_placements(), get_geometry, checks_path, index)
        else:
            row, diagnostic = _check(check, placements, get_geometry, meshes, checks_path, index)
        data["checks"].append(row)
        if diagnostic is not None:
            diagnostics.append(diagnostic)
    statuses = {row["status"] for row in data["checks"]}
    partial = "unavailable" in statuses
    data["coverage"] = "partial" if partial else "complete"
    exit_code = cli.RESOURCE if partial else cli.FINDINGS if "fail" in statuses else 0
    return cli.response(data, diagnostics=diagnostics, exit_code=exit_code)


def _verify(args):
    checks = _read_checks(args.checks)
    try:
        profile = load_json(args.profile)
    except (OSError, ValueError) as exc:
        return cli.from_error(exc, path=args.profile, code="invalid_profile")
    raw, receipt, identity = read_saved_pair(args.pugc, args.receipt,
                                             expected_pair=args.expect_pair_sha256)
    result = verify_decoded(raw, receipt, checks, profile=profile, allowed_ids=args.allowed_ids,
                          strict_scale=args.strict_scale, map_path=args.pugc, checks_path=args.checks,
                          meshes=args.meshes, base_level=args.base_level,
                          all_obstacles=bool(getattr(args, "full_report", None)))
    result["data"].update(identity)
    return result


def run(args):
    try:
        result = _verify(args)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.pugc, code="invalid_map")
    if args.json:
        return result
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]
