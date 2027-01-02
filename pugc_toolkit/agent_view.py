"""Compact, versioned projections of the CLI's machine responses."""
import json

from . import cli_protocol as cli

VIEW = "agent/1"
PAGE = 3
SEARCH_FIELDS = (
    "objectId", "name", "identity", "forms", "weight", "category", "placement_status", "prefer_native_scale",
    "building_access", "mesh_available", "dimensions_cm", "approx_cm", "dimensions_source",
    "underside", "fit", "recommended_scale", "bounds_cm", "bounds_space",
)


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def table(items, fields=()):
    """Keep shared values once; distinguish a missing key from a present null."""
    if not items:
        return {"columns": [], "rows": [], "shared": {}}
    keys = list(dict.fromkeys([*fields, *(key for item in items for key in item)]))
    keys = [key for key in keys if any(key in item for item in items)]
    # Encoded values distinguish equal Python values with different JSON types.
    shared = {key: items[0][key] for key in keys if key not in {"id", "objectId", "name"}
              and key in items[0] and all(key in item and compact_json(item[key]) == compact_json(items[0][key])
                                         for item in items[1:])}
    columns = [key for key in keys if key not in shared]
    missing = [[ri, ci] for ri, item in enumerate(items) for ci, key in enumerate(columns) if key not in item]
    return {"columns": columns, "rows": [[item.get(key) for key in columns] for item in items], "shared": shared,
            **({"missing": missing} if missing else {})}


def _select(data, fields):
    return {key: data[key] for key in fields if key in data}


def _candidate(item):
    row = _select(item, (*SEARCH_FIELDS, "profile_id", "profile_revision", "match_type", "geometry_indexed",
                         "fitted_dimensions_cm", "local_scale", "pivot_cm", "rotation_xyzw"))
    row.setdefault("name", item.get("first_mesh_name"))
    if item.get("dimensions_m") is not None:
        if item.get("dimensions_source") == "catalog_sample":
            row["approx_cm"] = [round(value * 100) for value in item["dimensions_m"]]
        elif item.get("bounds_cm") is None:
            row["dimensions_m"] = item["dimensions_m"]
    return row


def _placement(row):
    place = dict(row)
    if "spawnTransform" in place:
        transform = place.pop("spawnTransform")
        place["at_cm"] = [transform["translation"][axis] for axis in "xyz"]
        place["rotation_xyzw"] = [transform["rotation"][axis] for axis in "xyzw"]
        place["scale"] = [transform["scale3D"][axis] for axis in "xyz"]
    return place


def _search(data):
    return {**_select(data, ("query_status", "unsupported_terms", "total", "next_offset")),
            **table([_candidate(row) for row in data["results"]], SEARCH_FIELDS)}


def _inspect(data):
    summary = {key: value for key, value in data.items() if key not in {"placements", "budget", "missing_geometry"}}
    if isinstance(data["budget"], list):
        summary["budget"] = {row["key"]: row.get("remaining") for row in data["budget"]}
    return {**summary, **table([_placement(row) for row in data["placements"]],
                              ("id", "objectId", "at_cm", "rotation_xyzw", "scale"))}


def capabilities(data):
    from .resources import MESHES, TEXTURES

    available = data["available"]

    def archive(path):
        try:
            with path.open("rb") as stream:
                return "found" if stream.read(4).startswith(b"PK") else "not_zip"
        except OSError:
            return "not_found"

    return {
        "version": data["version"], "project_schema": data["project_schema"], "response_schema": data["response_schema"],
        "units": {"game": "XYZ cm, Z up", "yaw": "degrees about +Z", "search_size": "metres"},
        "start": {"create": "pugc --agent init map.json --name Demo",
                  "ground": "pugc --agent ground-mode map.json",
                  "continue": "pugc --agent inspect map.json --list",
                  "fix": "pugc --agent edit map.json edits.json --dry-run",
                  "check": "pugc --agent verify map.pugc checks.json",
                  "optional_gap_qa": "pugc --agent schema gap-qa"},
        "next": ["pugc --agent atlas find beam --size-cm 300 56 56",
                 "pugc --agent atlas show 16087 --side +x --expose-cm 6 --backroom-cm 25",
                 "pugc --agent search wall --limit 8", "pugc --agent schema compose --op array",
                 "pugc --agent schema verify --check walkable_route"],
        "installed": {key: available[key] for key in ("openssl", "numpy", "trimesh", "playwright", "blender", "ffmpeg")},
        "found": {"meshes": archive(MESHES), "textures": archive(TEXTURES), "web_bundle": available["web_bundle"],
                  "chromium_on_path": available["chromium_on_path"]},
        "unverified": {"webgl2": "pugc --agent doctor --render --offline"},
        "full": "pugc --json capabilities",
    }


def _diagnostics(rows):
    if len(rows) <= PAGE and all(len(compact_json(row)) <= 500 for row in rows):
        if not any("pointer" in row for row in rows):
            return rows
    grouped = {}
    for row in rows:
        key = row.get("code"), row.get("severity"), row.get("check_id")
        if "pointer" in row:
            key += (row["pointer"],)
        if key in grouped:
            grouped[key]["count"] = grouped[key].get("count", 1) + 1
        else:
            grouped[key] = _select(row, ("code", "severity", "pointer", "suggest", "unit", "field",
                                         "instance_id", "object_id", "check_id", "action", "expected_sha256",
                                         "current_sha256", "line", "column", "depends_on", "expected_count", "actual_count", "examples", "reason"))
            grouped[key] = {k: v for k, v in grouped[key].items() if v is not None}
            if "pointer" in row:
                grouped[key].pop("field", None)
                grouped[key].pop("action", None)
                if "suggest" not in row:
                    grouped[key].update(_select(row, ("expected", "message")))
            elif "message" in row:
                grouped[key]["message"] = row["message"][:240]
            if len(str(grouped[key].get("action", ""))) > 180:
                grouped[key]["action"] = grouped[key]["action"][:177] + "..."
    result = list(grouped.values())
    # Keep warnings visible even when errors fill the first page.
    if len(result) > PAGE and not any(row.get("severity") == "warning" for row in result[:PAGE]):
        warning = next((row for row in result[PAGE:] if row.get("severity") == "warning"), None)
        if warning:
            return [*result[:PAGE - 1], warning]
    return result[:PAGE]


def _short_data(data):
    # Leave small responses untouched. Large responses keep scalars and bounded
    # section counts, rather than silently passing the legacy payload through.
    if len(compact_json(data)) <= 1150:
        return data, False
    return {
        **{key: value for key, value in data.items() if isinstance(value, (str, int, float, bool, type(None)))
           and len(str(value)) <= 180},
        "sections": {key: len(value) for key, value in data.items() if isinstance(value, (list, dict))},
    }, True


def project(result, command, *, full_report=None):
    data = result["data"]
    truncated = False
    if command == "atlas":
        from .atlas_cli import agent_data
        summary, truncated = agent_data(data), bool(data.keys() & {"results", "faces", "roles"})
    elif command == "scan-gaps" and "findings" in data:
        summary = _select(data, ("props", "local_mesh_instances", "panels", "count", "locations", "priority_locations", "pugc_sha256", "intent_mode", "client_collision", "verdict", "complete_map_verdict"))
        summary["playable"] = _select(data.get("coverage", {}), ("mode", "routes", "route_samples", "excluded_remote_instances", "without_walk_view", "scope_kind", "unconfirmed_sections"))
        if "review_only" in data:
            summary["review_locations"] = data["review_locations"]
            summary["review_sections"] = len(data["review_only"])
            summary["review_is_not_a_defect_list"] = True
        rows = {}
        for row in data["findings"]:
            if row["location"] not in rows:
                record = _select(row, ("location", "indices", "ids", "gap_cm", "span_cm", "point_cm"))
                record["proof"] = _select(row.get("intent_evidence", {}), ("basis", "verified_sections", "tested_sections"))
                rows[row["location"]] = record
            if len(rows) == PAGE:
                break
        summary["first_locations"] = list(rows.values())
        truncated = bool(data["findings"] or data.get("review_only"))
    elif command == "asset" and data.get("atlas"):
        summary = {**_candidate(data), **data["atlas"], "details": "pugc --json atlas show ID"}
        truncated = True
    elif command == "appearance":
        from .appearance_cli import agent_data
        summary, truncated = agent_data(data), bool(data)
    elif command == "reference":
        from .reference_cli import agent_data
        summary = agent_data(data)
        truncated = "candidates" in data or "total_matching" in data or "witnesses" in data
    elif command == "search" and "results" in data:
        summary = _search(data)
        truncated = bool(data["results"])
    elif command == "inspect" and "placements" in data:
        summary = _inspect(data)
        truncated = True
    elif command == "inspect" and "method" in data:
        summary = data
        truncated = False
    elif command == "capabilities" and "available" in data:
        summary = capabilities(data)
    elif command in {"verify", "compose"} and "checks" in data:
        summary, truncated = _checks(data)
    elif command == "revise" and "revision" in data:
        summary = _select(data, ("candidate_sha256", "parent_sha256", "pugc_sha256", "publication"))
        summary["revision"], truncated = _compact_revision(data["revision"])
    elif command == "resume" and "name" in data:
        summary = dict(data)
        if "placements" in summary.get("changes", {}):
            summary["changes"], truncated = _compact_revision(summary["changes"])
    elif command == "edit" and "changes" in data:
        summary, truncated = _edit(data)
    elif command == "preview" and "pugc_sha256" in data:
        summary, truncated = _preview(data), True
    elif command == "pick" and "rows" in data:
        # The row's original map hash is shared at data.pugc_sha256.
        summary = {**data, "rows": [{**{key: value for key, value in row.items() if key != "source_ref"},
                                    **({"record_index": row["source_ref"]["record_index"]}
                                       if "source_ref" in row else {})} for row in data["rows"]]}
    elif (command in {"schema", "report", "explore", "fit", "site-frame", "map-diff"} or "help" in data
          or command in {"area", "terrain-area"} and "report_sha256" in data):
        summary = data
    elif command == "palette" and {"columns", "roles"} <= data.keys():
        # Palette already projects its results to bounded role/slot rows.
        summary = data
    else:
        summary, truncated = _short_data(data)
    if "support_observations" in data:
        summary["support_observations"] = _support_observations(data["support_observations"])
        truncated = True
    diagnostics = _diagnostics(result["diagnostics"])
    if command in {"verify", "compose"} and "checks" in data:
        diagnostics = [{k: v for k, v in row.items() if v is not None and k not in {"path", "message"}
                        } if row.get("check_id") is not None else row for row in diagnostics]
    diagnostics_shortened = diagnostics != result["diagnostics"]
    if truncated or diagnostics_shortened:
        summary = {**summary, "truncated": True}
        if diagnostics_shortened:
            summary["diagnostics_count"] = len(result["diagnostics"])
        if not full_report:
            if command == "atlas":
                summary.setdefault("details", "Use --json atlas for complete measurements.")
            elif command == "asset" and data.get("atlas"):
                summary["details"] = "pugc --json atlas show ID"
            elif command == "search":
                summary["details"] = "pugc --json asset ID"
            elif command == "inspect":
                summary["details"] = "pugc --json inspect PROJECT --id ID"
            elif command in {"verify", "validate", "asset", "area", "terrain", "terrain-area", "measure-gap", "scan-gaps",
                             "pick", "capabilities", "schema", "doctor"}:
                summary["details"] = "Use --json or --full-report PATH on a read-only invocation."
            else:
                summary["details"] = "For future invocations use --full-report PATH; inspect saved artifacts now."
    return {**result, "data": {"view": VIEW, **summary}, "diagnostics": diagnostics}


def route_ranges(samples, issues):
    """Join only consecutive stations with the same leg, reason and blocker."""
    def station(row):
        return (row["leg"], row["distance_cm"], tuple(row["at_cm"]))

    failures = {}
    for issue in issues:
        failures.setdefault(station(issue), []).append(issue)
    active, ranges = {}, []
    for sample in samples:
        current = {}
        point = station(sample)
        for issue in failures.get(point, ()):
            blocker = issue.get("obstacle")
            identity = sample["leg"], issue["reason"], compact_json(blocker)
            span = active.get(identity)
            if span is None:
                span = {"leg": sample["leg"], "reason": issue["reason"],
                        "distance_cm": [sample["distance_cm"], sample["distance_cm"]], "count": 0,
                        "first_at_cm": sample["at_cm"]}
                if blocker is not None:
                    span["obstacle"] = blocker
                ranges.append(span)
            span["distance_cm"][1] = sample["distance_cm"]
            span["count"] += 1
            current[identity] = span
        active = current
    return ranges


def _counts(values, key):
    counts = {}
    for row in values:
        value = row.get(key, "unknown")
        counts[value] = counts.get(value, 0) + 1
    return counts


def _check(row):
    summary = _select(row, ("id", "type", "status", "coverage", "client_collision", "geometry_source", "fits"))
    if "samples" in row:
        summary.update(samples_count=len(row["samples"]), issues_count=len(row.get("issues", ())))
        if row["type"] == "walkable_route":
            ranges = route_ranges(row["samples"], row["issues"])
            if ranges:
                summary.update(ranges=ranges[:PAGE], ranges_count=len(ranges))
        elif row.get("issues"):
            summary["first_issue"] = row["issues"][0]
    else:
        summary.update(_select(row, ("ids", "expected_cm", "tolerance_cm", "position_cm", "bounds_cm", "gap_cm")))
    if "obstacle_count" in row:
        summary["obstacles_count"] = row["obstacle_count"]
        if row["obstacles"]:
            summary["first_obstacle"] = row["obstacles"][0]
    for key in ("missing_geometry", "uncovered_xy_cm"):
        if row.get(key):
            summary[f"{key}_count"] = len(row[key])
            summary[f"first_{key}"] = row[key][0]
    return summary


def _support_observations(observations):
    rows = observations["rows"]
    # Rank the current placements first; historical samples must not conceal
    # a large relief beneath a currently seated object.
    current = [row for row in rows if row["final_state"] == "same_geometry"]
    worst = sorted(current, key=lambda row: -row["sampled_relief_cm"])[:PAGE]
    historical = next((row for row in rows if row["final_state"] != "same_geometry"), None)
    fields = ("id", "operation", "sampled_relief_cm", "samples", "surface", "final_state")
    summary = {"scope": observations["scope"], "steps_count": len(rows),
               "single_sample_count": sum(row["samples"] == 1 for row in rows),
               "final_state_counts": _counts(rows, "final_state"),
               "worst_current_samples": [_select(row, fields) for row in worst]}
    if historical is not None:
        summary["first_historical_sample"] = _select(historical, fields)
    return summary


def _checks(data):
    summary = _select(data, ("base_sha256", "pugc_sha256", "receipt_sha256", "pair_sha256", "valid", "coverage", "instances", "changes", "publication",
                             "candidate_sha256", "parent_sha256", "included_assemblies", "included_assemblies_count",
                             "scatter", "scatter_groups"))
    truncated = (len(data.get("selections", ())) > PAGE
                 or data.get("included_assemblies_count", 0) > len(data.get("included_assemblies", ()))
                 or data.get("scatter_groups", 0) > len(data.get("scatter", ())))
    if "palette" in data:
        palette = data["palette"]
        choices = palette.get("choices", {})
        summary["palette"] = {**palette, "choices": dict(list(choices.items())[:PAGE])}
        if len(choices) > PAGE:
            summary["palette"]["choices_count"] = len(choices)
            truncated = True
    if "selections" in data:
        summary["selections"] = data["selections"][:PAGE]
        summary["selections_count"] = len(data["selections"])
    checks = data["checks"]
    if not checks:
        return {**summary, "checks": []}, truncated
    summary["checks_count"] = len(checks)
    summary["check_status"] = _counts(checks, "status")
    # A late failure stays visible, even when hundreds of prior checks passed.
    problems = [check for check in checks if check["status"] != "pass"]
    candidates = problems or checks
    first_by_status = {status: next(row for row in candidates if row["status"] == status)
                       for status in dict.fromkeys(row["status"] for row in candidates)}
    page = [*first_by_status.values(), *(row for row in candidates if row is not first_by_status[row["status"]])]
    summary["checks"] = [_check(row) for row in page[:PAGE]]
    return summary, True


def _compact_revision(revision):
    result = {"fixed": revision["fixed"]}
    truncated = False
    for key in ("placements", "checks", "new_problems", "remaining_problems"):
        items = revision[key]
        if items:
            result[key] = items[:PAGE]
            if len(items) > PAGE:
                result[f"{key}_count"] = len(items)
                truncated = True
    if impact := revision.get("definition_impact"):
        if len(impact) > PAGE:
            result["definition_impact_count"] = len(impact)
            truncated = True
        keys = ("targets", "excluded", "shadowed")
        truncated |= any(len(row[key]) > PAGE for row in impact[:PAGE] for key in keys)
        result["definition_impact"] = [
            {**_select(row, ("assembly", "part", "field")),
             **{key: row[key][:PAGE] for key in keys},
             **{f"{key}_count": len(row[key]) for key in keys if len(row[key]) > PAGE}}
            for row in impact[:PAGE]
        ]
    return result, truncated


def _edit(data):
    changes = data["changes"]
    summary = _select(data, ("edit_status", "base_sha256", "result_sha256", "coverage"))
    summary.update(changes_count=len(changes), change_types=_counts(changes, "change"),
                   changes=changes[:PAGE])
    if "measurements" in data:
        summary["measurements_count"] = len(data["measurements"])
        summary["measurements"] = data["measurements"][:1]
    if "selections" in data:
        summary["selections"] = data["selections"][:PAGE]
        summary["selections_count"] = len(data["selections"])
    return summary, len(changes) > PAGE or len(data.get("measurements", ())) > 1 or len(data.get("selections", ())) > PAGE


def _preview(data):
    fields = ("pugc_sha256", "project_sha256", "mesh_sha256", "material_sha256", "island_sha256",
              "renderer_sha256", "render_profile_sha256", "render_fingerprint", "camera", "resolution",
              "frame_sha256", "index_sha256", "camera_sha256", "geometry_coverage", "material_coverage",
              "alpha_cutouts", "depth_recorded", "coverage", "coverage_complete", "published", "status")
    summary = _select(data, fields)
    for key, value in data.items():
        if key.startswith(("missing", "unavailable", "unresolved", "material_")) and isinstance(value, (list, dict)):
            summary[f"{key}_count"] = len(value)
    return summary
