"""Describe changes to two saved, paired maps or check an exact translation order.

The existing reader validates each receipt against its map. Only real receipts
supply placement identities. No project import, mesh, renderer or file writes.
"""
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
from math import isfinite
from pathlib import Path

from . import cli_protocol as cli

_AXES = ("x", "y", "z")


def add_arguments(parser):
    parser.add_argument("before", type=Path, help="Original paired map")
    parser.add_argument("after", type=Path, help="Edited paired map")
    parser.add_argument("--only-translate", nargs=4, action="append", default=[],
                        metavar=("ID", "DX", "DY", "DZ"),
                        help="Require exactly this nonzero displacement in game cm and nothing else; repeat per ID")
    parser.add_argument("--expect-before-pair-sha256", help="Require this exact original pair from release-status")
    parser.add_argument("--expect-after-pair-sha256", help="Require this exact revised pair from release-status")
    parser.add_argument("--offset", type=int, default=0, help="Skip this many change rows")
    parser.add_argument("--limit", type=int, default=12, help="Number of change rows to show (1 to 100)")


def _identity(value):
    # Deliberately distinguish bool/int/float, -0.0 and missing keys; dictionary
    # ordering and whitespace are not game-state changes. Cover unknown fields.
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _keys(first, second, *, omit=()):
    return sorted(k for k in first.keys() | second.keys() if k not in omit and
                  (k not in first or k not in second or _identity(first[k]) != _identity(second[k])))


def _fields(first, second):
    names = _keys(first, second)
    if ("spawnTransform" in names and isinstance(first.get("spawnTransform"), dict)
            and isinstance(second.get("spawnTransform"), dict)):
        names.remove("spawnTransform")
        names.extend("spawnTransform." + k for k in _keys(first["spawnTransform"], second["spawnTransform"]))
    return names


def _vector(record):
    tf = record.get("spawnTransform")
    v = tf.get("translation") if isinstance(tf, dict) else None
    if not isinstance(v, dict) or v.keys() != set(_AXES):
        return None
    values = [v[a] for a in _AXES]
    if not all(type(x) in (int, float) and isfinite(x) for x in values):
        return None
    return values


def _amount(word):
    # Restrict to finite practical CLI numbers before exact decimal comparison.
    if len(word) > 64:
        raise ValueError
    value = Decimal(word)
    if not value.is_finite() or not (-325 <= value.as_tuple().exponent <= 308) or not isfinite(float(value)):
        raise ValueError
    return Fraction(value)


def _orders(items):
    result = {}
    for key, *words in items:
        try:
            delta = [_amount(w) for w in words]
            if not key or not any(delta) or key in result:
                raise ValueError
        except (ValueError, OverflowError, InvalidOperation):
            raise cli.CliError(cli.USAGE, "invalid_translation_order",
                               "Each order needs a distinct ID and three finite cm values, not all zero.",
                               "Use --only-translate ID DX DY DZ once per changed placement.") from None
        result[key] = delta
    return result


def _pair(path, expected, option):
    from .ugc_project import read_saved_pair
    try:
        raw, meta, identity = read_saved_pair(path, expected_pair=expected)
    except cli.CliError as exc:
        if exc.diagnostic.get("field") == "--expect-pair-sha256":
            exc.diagnostic["field"] = option
        raise
    if "schema" not in meta:
        raise cli.CliError(cli.INVALID, "receipt_required", "A matching companion is required for placement IDs.",
                           "Put the original .pugc.json beside each map. Do not infer IDs by row.", path=path)
    return raw, meta, identity


def _side(pair):
    game, receipt, _ = pair
    return {r["id"]: (obj, r) for obj, r in zip(game["objects"], receipt["instances"], strict=True)}


def compare(before, after, orders, offset=0, limit=12):
    left, right = _side(before), _side(after)
    order_a = [k for k in left if k in right]
    order_b = [k for k in right if k in left]
    reordered = order_a != order_b
    game_fields = _keys(before[0], after[0], omit={"objects"})
    receipt_fields = _keys(before[1], after[1], omit={"instances", "pugc_sha256"})
    counts = dict(added=0, removed=0, changed=0, unchanged=0)
    rows, seen, changes = [], set(), 0
    matches = not (reordered or game_fields or receipt_fields)
    for key in (*left, *(i for i in right if i not in left)):
        if key not in left or key not in right:
            kind = "added" if key in right else "removed"
            row = {"id": key, "kind": kind}
            matches = False
        else:
            obj_a, meta_a = left[key]
            obj_b, meta_b = right[key]
            fields, metadata = _fields(obj_a, obj_b), _keys(meta_a, meta_b)
            if not fields and not metadata:
                counts["unchanged"] += 1
                continue
            row = {"id": key, "kind": "changed", "game_fields": fields, "receipt_fields": metadata}
            kind = "changed"
            pure_move = fields == ["spawnTransform.translation"] and not metadata
            pos_a, pos_b = _vector(obj_a), _vector(obj_b)
            if pos_a is not None and pos_b is not None and "spawnTransform.translation" in fields:
                row.update(from_cm=pos_a, to_cm=pos_b)
            if pure_move and pos_a is not None and pos_b is not None and key in orders:
                # Exact decimals denoted by the decoded JSON values. Do not use
                # a float tolerance which could hide a small collateral move.
                actual = [Fraction(str(b)) - Fraction(str(a)) for a, b in zip(pos_a, pos_b, strict=True)]
                if actual == orders[key]:
                    seen.add(key)
                else:
                    matches = False
            else:
                matches = False
        counts[kind] += 1
        if offset <= changes < offset + limit:
            rows.append(row)
        changes += 1
    data = {"before": before[2], "after": after[2], "placements": counts,
            "relative_order_changed": reordered, "game_fields": game_fields, "receipt_fields": receipt_fields,
            "changes": rows, "total_change_rows": changes, "offset": offset,
            "next_offset": offset + len(rows) if offset + len(rows) < changes else None,
            "same_decoded_state": not (changes or reordered or game_fields or receipt_fields)}
    if orders:
        data["order_passed"] = matches and seen == orders.keys()
    return data


def run(args):
    try:
        if args.offset < 0 or not 1 <= args.limit <= 100:
            raise cli.CliError(cli.USAGE, "invalid_paging", "Expected offset >= 0 and limit between 1 and 100.",
                               "Choose a valid --offset and --limit.")
        orders = _orders(args.only_translate)
        before = _pair(args.before, args.expect_before_pair_sha256, "--expect-before-pair-sha256")
        after = _pair(args.after, args.expect_after_pair_sha256, "--expect-after-pair-sha256")
        result = compare(before, after, orders, args.offset, args.limit)
        if result.get("order_passed") is False:
            diag = cli.diagnostic("edit_order_mismatch", "The complete saved change does not match the order.",
                                  "Review changed IDs, order, map fields and receipt fields; page more rows if needed.")
            return cli.response(result, diagnostics=[diag], exit_code=cli.FINDINGS)
        return cli.response(result)
    except cli.INPUT_ERRORS as exc:
        return cli.from_error(exc)
