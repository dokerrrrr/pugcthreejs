"""Check a set of geometry requirements against one saved map."""
import json
from pathlib import Path

from . import cli_protocol as cli
from .game_space import HORIZONTAL_AXES
from .resources import MESHES
from .ugc_project import load_json, raw_with_receipt
from .ugc_validation import finite
from .validate_pugc import add_saved_map_options, saved_map_report

COMMON_FIELDS = {"id", "type", "expected_cm", "tolerance_cm"}
CHECK_FIELDS = {"gap": {"anchor", "other", "axis", "support"}, "bounds": {"ids"}}


def add_arguments(parser):
    parser.add_argument("pugc", type=Path)
    parser.add_argument("checks", type=Path, help="JSON geometry checks with expected values in game centimetres")
    parser.add_argument("--meshes", type=Path, default=MESHES)
    parser.add_argument("--base-level", type=Path, help="Local verified island GLB for terrain contact checks")
    add_saved_map_options(parser)


def _invalid(path, field, message):
    raise cli.CliError(cli.INVALID, "invalid_checks", message,
                       "Correct the verification request and run pugc verify again.", path=path, field=field)


def _ids(check):
    return [check.get("anchor"), check.get("other")] if check["type"] == "gap" else check.get("ids")


def _valid_bounds(value):
    return (isinstance(value, list) and len(value) == 2
            and all(isinstance(corner, list) and len(corner) == 3 and all(map(finite, corner)) for corner in value)
            and all(lo <= hi for lo, hi in zip(*value, strict=True)))


def _read_checks(path):
    try:
        request = load_json(path)
    except ValueError as exc:
        _invalid(path, "checks", str(exc))
    if (not isinstance(request, dict) or request.keys() != {"schema", "checks"}
            or type(request["schema"]) is not int or request["schema"] != 1):
        _invalid(path, "schema", "Expected a schema 1 object with checks.")
    checks = request["checks"]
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
            _invalid(path, f"{field}.type", "Expected gap or bounds.")
        if check.keys() - COMMON_FIELDS - CHECK_FIELDS[kind]:
            _invalid(path, field, "Unknown field for this check type.")
        ids = _ids(check)
        if (not isinstance(ids, list) or not ids or not all(isinstance(item, str) and item for item in ids)
                or len(set(ids)) != len(ids)):
            _invalid(path, field, "Expected distinct, nonempty placement IDs.")
        tolerance = check.get("tolerance_cm", 1)
        if not finite(tolerance) or tolerance < 0:
            _invalid(path, f"{field}.tolerance_cm", "Expected a finite, nonnegative tolerance.")
        expected = check.get("expected_cm")
        if kind == "bounds":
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


def _measure(check, items, geometry, tolerance):
    from .placement_geometry import assembly_bounds, measure_gap

    expected = check["expected_cm"]
    if check["type"] == "gap":
        anchor, other = items
        return measure_gap(anchor, other, check.get("axis", "+X"), geometry,
                           expected=expected, tolerance=tolerance, support=check.get("support"))
    bounds = assembly_bounds(items, geometry)
    fits = all(abs(value - target) <= tolerance
               for actual, corner in zip(bounds, expected, strict=True)
               for value, target in zip(actual, corner, strict=True))
    return {"bounds_cm": bounds, "fits": fits}


def _check(check, placements, geometry, path, index):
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
        result = _measure(check, [placements[item] for item in ids], geometry, tolerance)
        # Keep other checks reportable if a damaged mesh yields nonfinite measurements.
        json.dumps(result, allow_nan=False)
    except cli.INPUT_ERRORS as exc:
        error = cli.from_error(exc, path=geometry.meshes, code="measurement_unavailable")
        problem = {**error["diagnostics"][0], "field": field}
        return {**row, "status": "unavailable"}, problem
    if result["fits"]:
        return {**row, **result, "status": "pass"}, None
    problem = cli.diagnostic(f"{check['type']}_mismatch", "The measurement did not satisfy the requested check.",
                             "Review the measured geometry and its tolerance.", path=path, field=field)
    return {**row, **result, "status": "fail"}, problem


def _verify(args):
    checks = _read_checks(args.checks)
    try:
        profile = load_json(args.profile)
    except (OSError, ValueError) as exc:
        return cli.from_error(exc, path=args.profile, code="invalid_profile")
    raw, receipt = raw_with_receipt(args.pugc, args.receipt)
    report = saved_map_report(raw, receipt, profile, args.allowed_ids, strict_scale=args.strict_scale)
    data = {"pugc_sha256": receipt["pugc_sha256"], "valid": report["valid"], "checks": []}
    validation = cli.validation_response(report, args.pugc, "invalid_map", data=data)
    if not report["valid"]:
        return validation
    diagnostics = validation["diagnostics"]
    try:
        from .placement_geometry import PlacementGeometry, placements_by_id
    except ModuleNotFoundError as exc:
        if exc.name not in {"numpy", "PIL"}:
            raise
        data["coverage"] = "partial"
        data["checks"] = [{"id": check["id"], "type": check["type"], "status": "unavailable"} for check in checks]
        diagnostics.append(cli.diagnostic(
            "geometry_dependencies_missing", str(exc), "Install the toolkit with the [geometry] extra."))
        return cli.response(data, diagnostics=diagnostics, exit_code=cli.RESOURCE)
    placements = placements_by_id(raw, receipt)
    geometry = PlacementGeometry(args.meshes, args.base_level)
    for index, check in enumerate(checks):
        row, diagnostic = _check(check, placements, geometry, args.checks, index)
        data["checks"].append(row)
        if diagnostic is not None:
            diagnostics.append(diagnostic)
    statuses = {row["status"] for row in data["checks"]}
    partial = "unavailable" in statuses
    data["coverage"] = "partial" if partial else "complete"
    exit_code = cli.RESOURCE if partial else cli.FINDINGS if "fail" in statuses else 0
    return cli.response(data, diagnostics=diagnostics, exit_code=exit_code)


def run(args):
    try:
        result = _verify(args)
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.pugc, code="invalid_map")
    if args.json:
        return result
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result["exit_code"]
