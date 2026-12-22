"""Replay an explicitly addressed transform journal across two caller-selected variants."""
from copy import deepcopy
from hashlib import sha256
import json
from math import cos, radians, sin
from pathlib import Path

from . import cli_protocol as cli
from .game_space import SPACE, prepend_yaw
from .resources import PROFILE
from .scene_ir import PATCH, _exact, _fail, _read, lower_patch, project_scene
from .ugc_storage import atomic_write, json_bytes, lock_outputs, output_paths
from .ugc_validation import finite

JOURNAL = "pugc-overrides/1"
MAX_OPERATIONS = 10000
MAX_TARGETS = 50000


def build_patch(origin, target, journal, *, skip=()):
    """Return a patch for the fresh target, never for a previously shifted result."""
    if (not isinstance(journal, dict)
            or set(journal) != {"schema", "coordinate_space", "origin_sha256", "operations"}
            or journal["schema"] != JOURNAL or journal["coordinate_space"] != SPACE
            or not isinstance(journal["operations"], list)):
        _fail("invalid_journal", f"Expected {JOURNAL}, {SPACE}, origin_sha256 and operations.")
    if journal["origin_sha256"] != origin["project_sha256"]:
        _fail("origin_conflict", "The override journal belongs to another origin.", status=cli.FAILED)
    operations = journal["operations"]
    if len(operations) > MAX_OPERATIONS:
        _fail("override_limit", f"Maximum {MAX_OPERATIONS} operations.")
    before = {r["key"]: r for r in origin["placements"]}
    after = {r["key"]: r for r in target["placements"]}
    written, latest, known = {}, {}, set()
    touched = 0
    skipped = set(skip)
    for i, op in enumerate(operations):
        if (not isinstance(op, dict) or set(op) - {"id", "keys", "delta_cm", "yaw_delta_deg", "after"}
                or not isinstance(op.get("id"), str) or not op["id"]
                or not isinstance(op.get("keys"), list) or not op["keys"]
                or not all(isinstance(k, str) and k for k in op["keys"])
                or len(set(op["keys"])) != len(op["keys"])
                or len({"delta_cm", "yaw_delta_deg"}.intersection(op)) != 1):
            _fail("invalid_override", f"Invalid override at operations[{i}].")
        ident, keys = op["id"], op["keys"]
        deps = op.get("after", [])
        if (ident in known or not isinstance(deps, list) or not all(isinstance(d, str) for d in deps)
                or len(set(deps)) != len(deps) or not set(deps) <= known):
            _fail("override_order_conflict", f"Duplicate ID or invalid earlier dependency for {ident!r}.")
        known.add(ident)
        move = op.get("delta_cm") if "delta_cm" in op else None
        if "delta_cm" in op:
            if not isinstance(move, list) or len(move) != 3 or not all(map(finite, move)):
                _fail("invalid_override", f"{ident!r}: delta_cm must contain three finite centimetre values.")
            kind = "at_cm"
        else:
            if not finite(op["yaw_delta_deg"]):
                _fail("invalid_override", f"{ident!r}: yaw_delta_deg must be finite.")
            half = radians(op["yaw_delta_deg"] % 360) / 2
            kind = "rotation_xyzw"
        touched += len(keys)
        if touched > MAX_TARGETS:
            _fail("override_limit", f"Maximum {MAX_TARGETS} explicitly addressed target visits.")
        if ident in skipped:
            continue
        if set(deps) & skipped:
            _fail("override_order_conflict", f"Active override {ident!r} requires a disabled override.")
        for key in keys:
            old, new = before.get(key), after.get(key)
            if old is None or new is None:
                _fail("orphan_key", f"{ident!r}: missing key {key!r} in the origin or target.", status=cli.FAILED)
            for tag in ("asset_ref", "assembly", "zone", "role", "source_ref"):
                if not _exact(old.get(tag), new.get(tag)):
                    _fail("override_identity_conflict", f"{ident!r}: {key!r} changed {tag}.",
                          status=cli.FAILED)
            if new["readonly_reason"] or old["readonly_reason"]:
                _fail("protected_placement", f"{ident!r}: target {key!r} is read-only.")
            if old[kind] != new[kind]:
                _fail("override_field_conflict", f"{ident!r}: {key!r}.{kind} no longer matches the "
                      "uncorrected origin; inspect the target and re-author the journal.",
                      status=cli.FAILED)
            previous = latest.get((key, kind))
            if previous is not None and previous not in deps:
                _fail("overlapping_override", f"{ident!r} and {previous!r} both alter {key!r}.{kind}; "
                      "declare the intended order with after.", status=cli.FAILED)
            latest[(key, kind)] = ident
            entry = written.setdefault(key, {})
            current = entry.get(kind, new[kind])
            if move is not None:
                value = [v + d for v, d in zip(current, move, strict=True)]
                if not all(map(finite, value)):
                    _fail("invalid_override", f"{ident!r} produces a nonfinite coordinate.")
            else:
                q = prepend_yaw(dict(zip("xyzw", current, strict=True)), sin(half), cos(half))
                value = [q[k] for k in "xyzw"]
            entry[kind] = value
    if skipped - known:
        _fail("unknown_override", f"Cannot disable nonexistent operations: {sorted(skipped - known)}.")
    # Only actual transform changes enter the output. Ordering is first application order.
    changes = []
    for key, fields in written.items():
        values = {f: v for f, v in fields.items() if v != after[key][f]}
        if values:
            changes.append({"key": key, "source_ref": deepcopy(after[key]["source_ref"]), "set": values})
    return {"schema": PATCH, "coordinate_space": SPACE, "base_sha256": target["project_sha256"], "changes": changes}


def add_arguments(sub):
    cmd = sub.add_parser("replay", help="Rebase explicit local overrides on an independently generated variant")
    cmd.add_argument("origin", type=Path, help="Original generated Toolkit project, before any overrides")
    cmd.add_argument("project", type=Path, help="Fresh target Toolkit project, before any overrides")
    cmd.add_argument("journal", type=Path)
    cmd.add_argument("--expect-target-sha256", required=True, help="Exact revision of the intended new variant")
    cmd.add_argument("--skip", action="append", default=[], metavar="OVERRIDE_ID", help="Explicitly disable a journal entry")
    cmd.add_argument("--out", required=True, type=Path, help="New patch JSON; never a map or project")


def run(args):
    from .ugc_project import check_project_output, _import_sources
    try:
        old, old_sha = _read(args.origin)
        new, new_sha = _read(args.project)
        if args.expect_target_sha256 != new_sha:
            _fail("revision_conflict", "The requested target revision is not current.", status=cli.FAILED)
        journal, _ = _read(args.journal)
        profile, profile_sha = _read(PROFILE)
        a = project_scene(old, old_sha, profile, profile_sha)
        b = project_scene(new, new_sha, profile, profile_sha)
        patch = build_patch(a, b, journal, skip=args.skip)
        staged = lower_patch(new, b, patch)
        _, report = check_project_output(staged, profile)
        extra = cli.validation_response(report, args.project, "invalid_project")
        if not report["valid"]:
            result = extra
        else:
            path, = output_paths([args.out], inputs=(args.origin, args.project, args.journal, PROFILE,
                                                     *_import_sources(old), *_import_sources(new)))
            if path.suffix.lower() != ".json" or path.name.lower().endswith(".pugc.json"):
                _fail("invalid_scene_output", "Choose a JSON patch output, not a map or receipt.")
            encoded = json_bytes(patch)
            with lock_outputs((path,)):
                atomic_write(path, encoded)
            result = cli.response({"changed_keys": len(patch["changes"]),
                                   "shared_keys": len({r["key"] for r in a["placements"]}
                                                      & {r["key"] for r in b["placements"]}),
                                   "origin_sha256": old_sha, "target_sha256": new_sha,
                                   "patch_sha256": sha256(encoded).hexdigest(), "disabled": args.skip},
                                  artifacts={"patch": path}, diagnostics=extra["diagnostics"])
    except cli.INPUT_ERRORS as exc:
        result = cli.from_error(exc, path=args.journal, code="invalid_override")
    if args.json:
        return result
    print(json.dumps(result["diagnostics"] if result["exit_code"] else result["data"], ensure_ascii=False, indent=2))
    return result["exit_code"]
