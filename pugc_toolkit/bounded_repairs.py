"""Search an explicit one-object translation grid using the native scene checks."""
from argparse import Namespace
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from . import cli_protocol as cli
from .candidate import candidate_resources
from .compose import compile_recipe
from .game_space import HORIZONTAL_AXES, TRANSFORM
from .recipe_diagnostics import MAX_ROWS, _read, problem
from .resources import load_placement_geometry
from .source_ref import is_sha256
from .ugc_project import load_json, xyz
from .ugc_storage import _sync_directory, _write_bytes, json_bytes, lock_outputs, output_paths
from .verify_map import VOLUME_ERRORS, _volume_bounds

MAX_GRID_TRIALS = 600
MAX_FULL_TRIALS = 64
MAX_DISTANCE_CM = 10_000
AXIS_DIM = {"+X": (0, 1), "-X": (0, -1), "+Y": (1, 1), "-Y": (1, -1)}
PATCH_NAMES = {"+X": "plus-x.json", "-X": "minus-x.json", "+Y": "plus-y.json", "-Y": "minus-y.json"}


def _error(path, field, code, message, *, status=cli.INVALID):
    return cli.response(diagnostics=[problem(path, (field,) if field else (), code, message)], exit_code=status)


def _parse_request(request, path):
    keys = {"schema", "check", "move", "axes", "max_cm", "step_cm", "limit"}
    if not isinstance(request, dict) or request.keys() != keys or type(request["schema"]) is not int or request["schema"] != 1:
        return _error(path, None, "invalid_repair_request", "Use schema 1, check, move, axes, max_cm, step_cm and limit.")
    if (not isinstance(request["check"], str) or not request["check"]):
        return _error(path, "check", "invalid_repair_request", "Choose one named clear_volume check.")
    move = request["move"]
    if not isinstance(move, list) or len(move) != 1 or not isinstance(move[0], str) or not move[0]:
        return _error(path, "move", "invalid_repair_request", "Select exactly one blocker ID.")
    axes = request["axes"]
    if (not isinstance(axes, list) or not 1 <= len(axes) <= len(HORIZONTAL_AXES)
            or any(axis not in HORIZONTAL_AXES for axis in axes) or len(set(axes)) != len(axes)):
        return _error(path, "axes", "invalid_repair_request", "Choose distinct axes among +X, -X, +Y, -Y.")
    for key, maximum in (("max_cm", MAX_DISTANCE_CM), ("step_cm", MAX_DISTANCE_CM), ("limit", 4)):
        if type(request[key]) is not int or not 1 <= request[key] <= maximum:
            return _error(path, key, "invalid_repair_request", f"Choose an integer from 1 to {maximum}.")
    planned = len(axes) * (request["max_cm"] // request["step_cm"])
    if not 1 <= planned <= MAX_GRID_TRIALS:
        return _error(path, "step_cm", "repair_grid_limit",
                      f"Grid has {planned} positions; choose a range/step with 1–{MAX_GRID_TRIALS} positions.")
    return None


def _vector(axis, distance):
    dimension, sign = AXIS_DIM[axis]
    out = [0, 0, 0]
    out[dimension] = sign * distance
    return out


def _new_position(pose, delta):
    return [a + b if b else a for a, b in zip(pose, delta, strict=True)]


def _operation(key, position):
    return {"op": "update", "id": key, "fields": {"at_cm": position}}


def _project_item(project, key):
    return next((row for row in project["instances"] if row["id"] == key), None)


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def validate_guard(parent, patch, path):
    """A selected suggestion may only apply to its verified parent and exact edit."""
    guard = patch.get("repair_guard")
    keys = {"candidate_sha256", "checks_sha256", "id", "at_cm", "axis", "distance_cm",
            "max_cm", "step_cm", "pugc_sha256"}
    if (not isinstance(guard, dict) or guard.keys() != keys or not is_sha256(guard["pugc_sha256"])
            or not isinstance(guard["id"], str) or not isinstance(guard["at_cm"], list)
            or guard["axis"] not in HORIZONTAL_AXES):
        return _error(path, "repair_guard", "invalid_repair_guard", "Use the exact generated repair guard.")
    for field in ("distance_cm", "max_cm", "step_cm"):
        if type(guard[field]) is not int or not 1 <= guard[field] <= MAX_DISTANCE_CM:
            return _error(path, "repair_guard", "invalid_repair_guard", "Repair distances must be bounded integral cm.")
    if not 0 < guard["distance_cm"] <= guard["max_cm"] or guard["distance_cm"] % guard["step_cm"]:
        return _error(path, "repair_guard", "invalid_repair_guard", "Selected distance is outside the offered grid.")
    manifest = parent.manifest
    if (guard["candidate_sha256"] != manifest["candidate_sha256"]
            or guard["checks_sha256"] != manifest["checks_sha256"]):
        return _error(path, "repair_guard", "repair_parent_conflict",
                      "This proposal refers to a different parent or check set.", status=cli.FAILED)
    item = _project_item(json.loads(parent.read("project.json")), guard["id"])
    if (item is None or TRANSFORM not in item
            or _canonical(xyz(item[TRANSFORM]["translation"])) != _canonical(guard["at_cm"])):
        return _error(path, "repair_guard", "repair_pose_conflict",
                      "The blocker no longer has the offered source pose.", status=cli.FAILED)
    expected = _operation(guard["id"], _new_position(guard["at_cm"], _vector(guard["axis"], guard["distance_cm"])))
    if (patch.keys() != {"schema", "append", "only", "repair_guard"} or patch["only"] != [guard["id"]]
            or _canonical(patch["append"]) != _canonical([expected])):
        return _error(path, "repair_guard", "repair_choice_changed",
                      "The patch no longer matches the offered single translation.", status=cli.FAILED)
    return None


def _save_choices(destination, parent, patches, report, inputs):
    requested = Path(destination)
    if requested.exists() or requested.is_symlink():
        raise cli.CliError(cli.FAILED, "repair_output_exists", "Refusing to replace a saved choice directory.",
                           "Choose a new directory.", path=requested)
    destination, = output_paths((requested,), inputs=(*inputs, parent.directory))
    if destination.is_relative_to(parent.directory):
        raise cli.CliError(cli.USAGE, "repair_path_conflict", "A choice directory cannot be inside the parent.",
                           "Choose a separate directory.", path=destination)
    with lock_outputs((destination,)):
        if destination.exists() or destination.is_symlink():
            raise cli.CliError(cli.FAILED, "repair_output_exists", "Refusing to replace a saved choice directory.",
                               "Choose a new directory.", path=destination)
        with TemporaryDirectory(dir=destination.parent, prefix=".pugc-repair-") as local:
            staged = Path(local) / "choices"
            staged.mkdir()
            for name, patch in patches.items():
                _write_bytes(staged / name, json_bytes(patch))
            _write_bytes(staged / "report.json", json_bytes(report))
            _sync_directory(staged)
            if destination.exists() or destination.is_symlink():
                raise cli.CliError(cli.FAILED, "repair_output_exists", "The choice directory already exists.",
                                   "Choose a new directory.", path=destination)
            os.rename(staged, destination)
            _sync_directory(destination.parent)
    return destination


def suggest(args, parent):
    from .candidate_revision import _ScopeExceeded, _compare

    start = perf_counter()
    path = args.patch
    request, problems = _read(path)
    if problems:
        return cli.response(diagnostics=problems, exit_code=cli.INVALID)
    if error := _parse_request(request, path):
        return error
    destination = Path(args.suggest)
    if destination.resolve().is_relative_to(parent.directory):
        return _error(path, None, "repair_path_conflict", "Save choices outside the immutable parent.", status=cli.USAGE)
    if destination.exists() or destination.is_symlink():
        return _error(path, None, "repair_output_exists", "Choose a new output directory.", status=cli.FAILED)
    recipe = parent.recipe
    if len(recipe["operations"]) >= MAX_ROWS:
        return _error(path, "move", "repair_recipe_limit", "The candidate cannot accept another operation.")
    checks = {check["id"]: check for check in recipe.get("checks", [])}
    saved = {row["id"]: row for row in parent.report["data"].get("checks", [])}
    check = checks.get(request["check"])
    if check is None or check["type"] != "clear_volume":
        return _error(path, "check", "repair_check_unknown", "Choose an inherited clear_volume check.")
    if any(row["status"] == "unavailable" for row in saved.values()):
        return cli.response(diagnostics=[cli.diagnostic(
            "repair_coverage_unavailable", "A parent check lacks geometry coverage.",
            "Supply a complete mesh archive or other required resource and compose a new parent.",
            path=parent.directory)], exit_code=cli.RESOURCE)
    key = request["move"][0]
    blocker_ids = {obstacle["instance_id"] for obstacle in saved[check["id"]]["obstacles"]}
    if key not in blocker_ids:
        return _error(path, "move", "repair_not_blocker", "The chosen ID is not a blocker for that check.")
    resources = candidate_resources(parent, meshes=args.meshes, base_level=args.base_level, profile=args.profile)
    project = json.loads(parent.read("project.json"))
    item = _project_item(project, key)
    profile = load_json(resources["profile"])
    if (item is None or TRANSFORM not in item or key in project.get("approved_road", {})
            or key in project.get("opaque_instances", ()) or item.get("game_original", {}).get("deviceIndex", -1) != -1
            or profile["objects"].get(str(item["objectId"]), {}).get("type") != "Prop"):
        return _error(path, "move", "repair_protected_placement", "A protected or nonstatic placement cannot be moved.")
    try:
        geometry = load_placement_geometry(resources["meshes"], resources["base_level"])
        from .volume_geometry import VolumeMesh

        mesh = VolumeMesh(geometry.mesh(item))
        lower, upper = _volume_bounds(check, check.get("tolerance_cm", 0))
    except (*VOLUME_ERRORS, RuntimeError) as exc:
        return cli.response(diagnostics=[cli.diagnostic(
            "repair_geometry_unavailable", str(exc), "Supply the exact mesh archive with --meshes.",
            path=resources["meshes"], instance_id=key)], exit_code=cli.RESOURCE)

    original = parent.read("base.json")
    compare = _compare(parent, {key}, path)
    compiler = Namespace(project=parent.file("base.json"), recipe=parent.file("recipe.json"), out=None,
                         expect_pugc_sha256=None, details=True, save_candidate=None, **resources)
    pose = xyz(item[TRANSFORM]["translation"])
    trials, choices = [], []
    compiled = 0
    complete = True
    unavailable = None
    if len(blocker_ids) == 1:
        for order, axis in enumerate(request["axes"]):
            for distance in range(request["step_cm"], request["max_cm"] + 1, request["step_cm"]):
                delta = _vector(axis, distance)
                position = _new_position(pose, delta)
                transform = {**item[TRANSFORM], "translation": dict(zip("xyz", position, strict=True))}
                trial = {"axis": axis, "delta_cm": delta}
                trials.append(trial)
                try:
                    obstruction = mesh.obstruction(transform, lower, upper)
                except (*VOLUME_ERRORS, RuntimeError) as exc:
                    unavailable = str(exc)
                    break
                if obstruction is not None:
                    trial["status"] = "blocked"
                    continue
                if compiled >= MAX_FULL_TRIALS:
                    trial["status"] = "compile_limit"
                    complete = False
                    break
                compiled += 1
                op = _operation(key, position)
                try:
                    result = compile_recipe(compiler, {**recipe, "operations": [*recipe["operations"], op]},
                                            original=original, parent=parent, compare=compare)
                except _ScopeExceeded as exc:
                    result = exc.response
                trial["status"] = "passed" if result["exit_code"] == 0 else "rejected"
                trial["verification"] = result
                if result["exit_code"] == cli.RESOURCE:
                    unavailable = "A full candidate check became unavailable."
                    break
                if result["exit_code"] == 0:
                    patch = {"schema": 1, "append": [op], "only": [key], "repair_guard": {
                        "candidate_sha256": parent.manifest["candidate_sha256"],
                        "checks_sha256": parent.manifest["checks_sha256"], "id": key, "at_cm": pose,
                        "axis": axis, "distance_cm": distance, "max_cm": request["max_cm"],
                        "step_cm": request["step_cm"], "pugc_sha256": result["data"]["pugc_sha256"],
                    }}
                    warnings = [row["code"] for row in result["diagnostics"] if row["severity"] == "warning"]
                    row = {"axis": axis, "delta_cm": delta, "changed_ids": [key], "warnings": len(warnings),
                           "patch": PATCH_NAMES[axis]}
                    if warnings:
                        row["warning_codes"] = list(dict.fromkeys(warnings))[:3]
                    choices.append((distance, order, row, patch))
                    break
            if unavailable or not complete:
                break
    if unavailable:
        return cli.response({"trials": len(trials), "full_checks": compiled, "complete": False},
                            diagnostics=[cli.diagnostic(
            "repair_geometry_unavailable", unavailable, "Resolve missing local geometry or coverage before trying again.",
            path=resources["meshes"], instance_id=key)], exit_code=cli.RESOURCE)
    # Paths/resources may have moved between probes; never offer a patch under changed bytes.
    candidate_resources(parent, meshes=args.meshes, base_level=args.base_level, profile=args.profile)
    choices.sort(key=lambda row: (row[0], row[1]))
    visible = choices[:request["limit"]]
    status = 0 if visible else cli.FINDINGS
    data = {"choices": [row[2] for row in visible], "trials": len(trials), "full_checks": compiled,
            "grid_size": len(request["axes"]) * (request["max_cm"] // request["step_cm"]),
            "complete": complete, "elapsed_s": round(perf_counter() - start, 3)}
    if not visible:
        data["max_cm"] = request["max_cm"]
        data["step_cm"] = request["step_cm"]
        if len(blocker_ids) > 1:
            data["reason"] = "unselected_blockers"
            data["remaining_blockers"] = sorted(blocker_ids - {key})[:3]
        elif not complete:
            data["reason"] = "verification_budget_reached"
        elif compiled == 0:
            data["reason"] = "blocker_stays_in_volume_at_all_allowed_points"
            data["blocking_checks"] = [check["id"]]
        else:
            data["reason"] = "all_locally_clear_moves_fail_inherited_requirements"
            failed = {row["id"] for trial in trials for row in
                      trial.get("verification", {}).get("data", {}).get("checks", []) if row["status"] != "pass"}
            if failed:
                data["blocking_checks"] = sorted(failed)[:3]
    if not complete:
        data["full_check_limit"] = MAX_FULL_TRIALS
    full = {"report_schema": 1, "command": "repair_suggestions", "response": cli.response({
        **data, "rules": request, "trials_detail": trials, "baseline_blockers": sorted(blocker_ids),
        "parent_sha256": parent.manifest["candidate_sha256"],
    }, exit_code=status), "protected_paths": [str(parent.directory)]}
    out = _save_choices(destination, parent, {row[2]["patch"]: row[3] for row in visible}, full,
                        inputs=(path, resources["profile"], resources["meshes"], resources["base_level"]))
    return cli.response(data, artifacts={"choices": out}, exit_code=status)
