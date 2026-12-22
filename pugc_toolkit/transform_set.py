"""Apply one confirmed relative transform to a frozen set of static placements."""
from math import cos, radians, sin
from pathlib import Path

from . import cli_protocol as cli, selection
from .game_space import TRANSFORM, prepend_yaw
from .resources import load_placement_geometry
from .source_ref import is_sha256
from .ugc_validation import finite

FIELDS = {"op", "select", "selection_file", "expect_count", "expect_selection_sha256",
          "translate_cm", "yaw_deg", "center_cm"}


def inputs(operations):
    return [Path(path) for op in operations if isinstance(op, dict) and op.get("op") == "transform_set"
            and isinstance(path := op.get("selection_file"), str) and path]


def apply(op, entries, *, path, label, revision, approved, meshes=None, base_level=None, geometry=None):
    def invalid(field, message, **kwargs):
        return selection.bad(f"{label}.{field}", message, path=path, **kwargs)

    count = op.get("expect_count")
    if op.keys() - FIELDS or type(count) is not int or count < 1 or (("select" in op) == ("selection_file" in op)):
        raise invalid("select", "Expected exactly one filter or selection_file and a positive expect_count.")
    wanted = op.get("expect_selection_sha256")
    if "expect_selection_sha256" in op and not is_sha256(wanted):
        raise invalid("expect_selection_sha256", "Expected a 64-digit SHA-256.")
    delta = op.get("translate_cm", [0, 0, 0])
    center = op.get("center_cm")
    turn = "yaw_deg" in op
    if ("translate_cm" not in op and not turn) or (("center_cm" in op) != turn):
        raise invalid("center_cm", "Use translate_cm or yaw_deg with an explicit center_cm.")
    vectors = [("translate_cm", delta)] + ([("center_cm", center)] if turn else [])
    for key, value in vectors:
        if not isinstance(value, list) or len(value) != 3 or not all(map(finite, value)):
            raise invalid(key, "Expected finite game XYZ centimetres.")
    if turn and not finite(op["yaw_deg"]):
        raise invalid("yaw_deg", "Expected a finite yaw in degrees.")

    snapshot = None
    if "selection_file" in op:
        filename = op["selection_file"]
        if not isinstance(filename, str) or not filename:
            raise invalid("selection_file", "Expected a saved selection filename.")
        snapshot = selection.read_saved(filename)
        if snapshot["project_sha256"] != revision:
            raise invalid("selection_file", "Saved selection is for another revision.", code="revision_conflict",
                          status=cli.FAILED, expected_sha256=snapshot["project_sha256"], current_sha256=revision)
        query = snapshot["query"]
        if not query.keys() - {"by"}:
            raise invalid("selection_file", "Saved selection lacks an explicit filter.")
    else:
        query = op["select"]
    selection.normalize(query, f"{label}.select", path)
    if query.get("by") == "mesh" and geometry is None:
        geometry = load_placement_geometry(meshes, base_level)
    matches = selection.matching(entries, query, geometry=geometry, path=path, field=f"{label}.select")
    examples = [row["id"] for row in matches[:3]]
    if len(matches) != count:
        exc = invalid("expect_count", f"Expected {count} placements; found {len(matches)}. Examples: {examples}.",
                      code="selection_count_mismatch")
        exc.diagnostic.update(expected_count=count, actual_count=len(matches), examples=examples)
        raise exc
    digest = selection.fingerprint(matches)
    if snapshot and set(snapshot["ids"]) != {row["id"] for row in matches}:
        raise invalid("selection_file", "Saved membership changed.", code="selection_changed", status=cli.FAILED,
                      expected_sha256=snapshot["selection_sha256"], current_sha256=digest)
    for expected in (wanted, snapshot["selection_sha256"] if snapshot else None):
        if expected and expected.lower() != digest:
            raise invalid("expect_selection_sha256", "Selection poses or membership changed.", code="selection_changed",
                          status=cli.FAILED, expected_sha256=expected.lower(), current_sha256=digest)
    for row in matches:
        if reason := selection.protection(row, approved):
            exc = invalid("select", f"The whole operation was rejected: {reason}.", code="selection_protected",
                          instance_id=row["id"], object_id=row["objectId"])
            exc.diagnostic["reason"] = reason
            raise exc

    if turn:
        angle = radians(op["yaw_deg"])
        sine, cosine = sin(angle), cos(angle)
        half_sine, half_cosine = sin(angle / 2), cos(angle / 2)
    staged = {}
    for row in matches:
        transform = row[TRANSFORM]
        position = selection.pivot(row)
        updated = dict(transform)
        if turn and op["yaw_deg"]:
            dx, dy = position[0] - center[0], position[1] - center[1]
            position = (center[0] + dx * cosine - dy * sine, center[1] + dx * sine + dy * cosine, position[2])
            updated["rotation"] = {**transform["rotation"],
                                   **prepend_yaw(transform["rotation"], half_sine, half_cosine)}
        position = tuple(value + shift if shift else value for value, shift in zip(position, delta, strict=True))
        if not all(map(finite, position)):
            raise invalid("translate_cm", "The resulting coordinates must be finite.", instance_id=row["id"])
        updated["translation"] = {**transform["translation"], **dict(zip("xyz", position, strict=True))}
        staged[row["id"]] = {**row, TRANSFORM: updated}
    entries.update(staged)
    return list(staged), {"operation": label, "matched": len(matches), "selection_sha256": digest,
                          "examples": examples, "source": "saved" if snapshot else "filter"}, geometry
