"""Shared native placement selection; geometric observations are not identities."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isclose
from pathlib import Path

from . import cli_protocol as cli
from .game_space import TRANSFORM
from .source_ref import SOURCE_INDEX, is_sha256, source_ref
from .ugc_validation import ZONES, finite

FILTERS = {"ids", "objectId", "assembly", "role", "zone", "bounds_cm", "by"}


def bad(field, message, *, path=None, code="invalid_selection", status=cli.INVALID, **details):
    return cli.CliError(status, code, message, "Inspect the current revision and choose an explicit selection.",
                        field=field, path=path, **details)


def normalize(query, field="select", path=None, *, allow_empty=False):
    if not isinstance(query, dict) or query.keys() - FILTERS or (not allow_empty and not query.keys() - {"by"}):
        raise bad(field, "Expected a nonempty placement filter.", path=path)
    if "ids" in query:
        ids = query["ids"]
        if not isinstance(ids, list) or not ids or not all(isinstance(key, str) and key for key in ids) or len(set(ids)) != len(ids):
            raise bad(f"{field}.ids", "Expected unique, existing, nonempty placement IDs.", path=path)
    if "objectId" in query and type(query["objectId"]) is not int:
        raise bad(f"{field}.objectId", "Expected an integer model ID.", path=path)
    for key in ("assembly", "role", "zone"):
        if key in query and (not isinstance(query[key], str) or not query[key] or (key == "zone" and query[key] not in ZONES)):
            raise bad(f"{field}.{key}", f"Invalid {key}.", path=path)
    if "bounds_cm" in query:
        bounds = query["bounds_cm"]
        if (not isinstance(bounds, (list, tuple)) or len(bounds) != 6 or not all(map(finite, bounds))
                or any(lo > hi for lo, hi in zip(bounds[:3], bounds[3:]))):
            raise bad(f"{field}.bounds_cm", "Expected finite, ordered XYZ bounds.", path=path)
    if query.get("by", "pivot") not in ("pivot", "mesh"):
        raise bad(f"{field}.by", "Expected pivot or mesh.", path=path)
    if query.get("by") == "mesh" and "bounds_cm" not in query:
        raise bad(f"{field}.by", "Mesh intersection requires bounds_cm.", path=path)
    return {**query, **({"ids": set(query["ids"])} if "ids" in query else {})}


def metadata_matches(entry, query):
    return (("ids" not in query or entry["id"] in query["ids"]) and all(
        entry.get(key) == query[key] for key in ("objectId", "assembly", "role", "zone") if key in query))


def intersects(bounds, low, high):
    return all(a <= q and p <= b for a, b, p, q in zip(bounds[:3], bounds[3:], low, high, strict=True))


def pivot(entry):
    return tuple(entry[TRANSFORM]["translation"][axis] for axis in "xyz")


def protection(entry, approved):
    raw = entry.get("game_original")
    if raw is not None and raw.get("deviceIndex") != -1:
        return "device" if type(raw.get("deviceIndex")) is int and raw["deviceIndex"] >= 0 else "unknown_device_status"
    if entry["id"] in approved:
        return "approved_road"
    return None


def matching(entries, query, *, geometry=None, path=None, field="select", require_ids=True):
    normalized = normalize(query, field, path, allow_empty=True)
    if require_ids and "ids" in normalized:
        missing = normalized["ids"] - entries.keys()
        if missing:
            raise bad(f"{field}.ids", f"Unknown placements: {sorted(missing)[:3]}.", path=path)
    bounds = normalized.get("bounds_cm")
    mesh = normalized.get("by") == "mesh"
    if mesh and geometry is None:
        raise bad(f"{field}.by", "Mesh intersection requires local geometry.",
                  path=path, status=cli.RESOURCE, code="selection_geometry_unavailable")
    result = []
    for entry in entries.values():
        if not metadata_matches(entry, normalized):
            continue
        if bounds is not None:
            if mesh:
                from .placement_geometry import world_vertices

                vertices = world_vertices(geometry.mesh(entry), entry[TRANSFORM])
                low, high = vertices.min(0).tolist(), vertices.max(0).tolist()
            else:
                low = high = pivot(entry)
            if not intersects(bounds, low, high):
                continue
        result.append(entry)
    return result


def fingerprint(entries):
    # Canonical poses, not row order, names of inferred groups, or raw file indexes.
    payload = [{"id": row["id"], "objectId": row["objectId"], TRANSFORM: row[TRANSFORM]}
               for row in sorted(entries, key=lambda item: item["id"])]
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode("utf-8")).hexdigest()


def bounds_of(rows):
    positions = [pivot(row) for row in rows]
    if not positions:
        return None
    values = list(zip(*positions, strict=True))
    return [*(min(axis) for axis in values), *(max(axis) for axis in values)]


def detect_lines(rows):
    """Report independent (constant XY cross axis and Z) equal-step runs."""
    bands = defaultdict(list)
    for row in rows:
        x, y, z = pivot(row)
        bands[("X", row["objectId"], y, z)].append((x, row))
        bands[("Y", row["objectId"], x, z)].append((y, row))
    lines = []
    for (axis, oid, cross, z), positions in bands.items():
        counts = Counter(pos for pos, _ in positions)
        positions.sort(key=lambda item: item[0])
        segment, step = [], None

        def emit():
            if len(segment) >= 3:
                items = [row for _, row in segment]
                lines.append(({"axis": axis, "objectId": oid, "cross_cm": cross, "z_cm": z,
                               "range_cm": [segment[0][0], segment[-1][0]], "step_cm": step,
                               "count": len(items), "examples": [items[0]["id"], items[-1]["id"]]},
                              items))

        for pos, row in positions:
            if counts[pos] != 1:
                emit()
                segment, step = [], None
                continue
            gap = pos - segment[-1][0] if segment else None
            if step is not None and not isclose(gap, step, abs_tol=.001, rel_tol=1e-10):
                emit()
                segment, step = [], None
            if segment and step is None:
                step = gap
            segment.append((pos, row))
        emit()
    lines.sort(key=lambda pair: (-pair[0]["count"], pair[0]["axis"], pair[0]["objectId"], pair[0]["cross_cm"],
                                  pair[0]["z_cm"], pair[0]["range_cm"]))
    return [(dict(item, row="row-" + fingerprint(rows)[:12]), rows) for item, rows in lines]


def saved(revision, query, rows, *, method, source_sha=None, source_indices=None):
    return {"schema": 1, "project_sha256": revision, "selection_sha256": fingerprint(rows), "query": query,
            "method": method, "count": len(rows), "ids": [row["id"] for row in rows],
            "state": [{**{key: row[key] for key in ("id", "objectId", TRANSFORM) if key in row},
                       **({"source_ref": source_ref(source_sha, row[SOURCE_INDEX])}
                          if is_sha256(source_sha) and source_indices is not None
                          and source_indices.get(row["id"]) == row.get(SOURCE_INDEX) and row["id"] in source_indices else {})} for row in rows]}


def read_saved(path):
    data = json.loads(Path(path).read_bytes())
    if not isinstance(data, dict) or data.get("schema") != 1 or not all(
            is_sha256(data.get(key)) for key in ("project_sha256", "selection_sha256")):
        raise bad("selection_file", "Expected a selection saved by pugc inspect.", path=path)
    ids, state, query = data.get("ids"), data.get("state"), data.get("query")
    normalize({"ids": ids}, "selection_file", path)
    normalize(query, "selection_file.query", path, allow_empty=True)
    if (not isinstance(state, list) or not all(isinstance(row, dict) and
            {"id", "objectId", TRANSFORM} <= row.keys() for row in state) or
            ids != [row["id"] for row in state] or data.get("count") != len(ids) or
            fingerprint(state) != data["selection_sha256"]):
        raise bad("selection_file", "Saved selection state and hash do not agree.", path=path)
    return data
