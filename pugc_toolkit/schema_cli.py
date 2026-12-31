"""Return a standalone JSON Schema for one agent operation."""
import json

from . import cli_protocol as cli
from .resources import ROOT

TOPICS = {"compose": "compose", "edit": "edit", "verify": "verification", "palette": "paletteBrief",
          "explore": "explore", "scene-ir": "sceneIR", "scene-ir-patch": "sceneIRPatch",
          "project": "project", "receipt": "receipt", "response": "response", "source-ref": "sourceRef", "gap-qa": "gapQA"}


def _references(node):
    if isinstance(node, dict):
        if "$ref" in node:
            yield node["$ref"].removeprefix("#/$defs/")
        for child in node.values():
            yield from _references(child)
    elif isinstance(node, list):
        for child in node:
            yield from _references(child)


def contract(topic):
    directory = ROOT / "schemas" if (ROOT / "schemas").is_dir() else ROOT / "docs" / "schemas"
    source = json.loads((directory / "game-space-v2.schema.json").read_bytes())
    root = source["$defs"][TOPICS[topic]]
    definitions = {}
    pending = list(_references(root))
    while pending:
        name = pending.pop()
        if name not in definitions:
            definitions[name] = source["$defs"][name]
            pending.extend(_references(definitions[name]))
    return {"$schema": source["$schema"], **root, "$defs": definitions}


def run(args):
    if getattr(args, 'agent', False):
        return focused(args.topic, args.op, args.check)
    schema = contract(args.topic)
    if args.json:
        return cli.response(schema)
    print(json.dumps(schema, ensure_ascii=False, indent=2))
    return 0


def _branches(node, definitions, discriminator):
    if "$ref" in node:
        yield from _branches(definitions[node["$ref"].split("/")[-1]], definitions, discriminator)
    elif "const" in node.get("properties", {}).get(discriminator, {}):
        yield node["properties"][discriminator]["const"], node
    else:
        for branch in node.get("oneOf", ()):
            yield from _branches(branch, definitions, discriminator)


def _resolved(node, definitions):
    if "$ref" in node:
        return {**_resolved(definitions[node["$ref"].split("/")[-1]], definitions),
                **{key: value for key, value in node.items() if key != "$ref"}}
    if "allOf" in node:
        merged = {}
        for part in node["allOf"]:
            child = _resolved(part, definitions)
            constraints = [*merged.get("_not_together", []), *child.get("_not_together", [])]
            for branch in (merged, child):
                negation = branch.get("not", {})
                denied = [negation.get("required")]
                denied.extend(option.get("required") for option in negation.get("anyOf", ())
                              if option.keys() == {"required"})
                for required in denied:
                    if required and required not in constraints:
                        constraints.append(required)
            merged = {**merged, **child, **({"required": [*merged.get("required", []), *child.get("required", [])]}
                                           if "required" in merged or "required" in child else {}),
                      "_not_together": constraints}
        return {**merged, **{key: value for key, value in node.items() if key != "allOf"}}
    return node


def _type(node, definitions):
    if node.get("$ref") in {"#/$defs/triple", "#/$defs/quad"}:
        return "XYZ" if node["$ref"].endswith("triple") else "quaternion XYZW"
    node = _resolved(node, definitions)
    if "const" in node:
        return node["const"]
    if "enum" in node:
        return node["enum"]
    kind = node.get("type", "value")
    if kind == "object":
        return _fields(node, definitions)
    if kind == "array":
        limits = [node.get("minItems"), node.get("maxItems")]
        item = _type(node["items"], definitions)
        return {"items": item, **({"count": limits} if any(v is not None for v in limits) else {})}
    limits = {key: node[key] for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "pattern")
              if key in node}
    if kind == "string" and node.get("minLength") == 1:
        kind = "nonempty string"
    return {"type": kind, **limits} if limits else kind


def _fields(node, definitions, *, discriminator=None):
    fields = {"required": {}, "optional": {}}
    excludes = node.get("_not_together", []) or [node.get("not", {}).get("required", [])]
    forbidden = [keys[0] for keys in excludes if len(keys) == 1]
    for name, spec in node.get("properties", {}).items():
        if name != discriminator and name not in forbidden:
            section = "required" if name in node.get("required", ()) else "optional"
            fields[section][name] = _type(spec, definitions)
    result = {key: val for key, val in fields.items() if val}
    if together := [keys for keys in excludes if len(keys) > 1]:
        result["not_together"] = together[0] if len(together) == 1 else together
    if forbidden:
        result["forbidden"] = forbidden
    if defaults := {name: spec["default"] for name, spec in node.get("properties", {}).items() if "default" in spec}:
        result["defaults"] = defaults
    return result


def _example(name, discriminator):
    fields = {"objectId": 12005, "assembly": "rail", "at_cm": [50000, 51000, 1064]}
    if discriminator == "op":
        operations = {
            "add": {"fields": fields},
            "array": {"fields": fields, "axes": [{"count": 2, "step_cm": [200, 0, 0]}]},
            "update": {"fields": {"yaw_deg": 90}},
            "delete": {},
            "seat": {"support": "terrain"},
            "place_relative": {"anchor_id": "anchor", "objectId": 12005, "assembly": "rail", "axis": "+X", "gap_cm": 0},
            "place_assembly": {"assembly": "rail", "at_cm": fields["at_cm"]},
            "attach": {"fields": {"objectId": 12005, "assembly": "rail"},
                       "to": {"id": "anchor", "face": "+Z"}, "from": {"face": "-Z"}},
            "span": {"fields": {"objectId": 12005, "assembly": "rail"},
                     "to": [{"id": "left", "face": "+X"}, {"id": "right", "face": "-X"}],
                     "from": [{"face": "-X"}, {"face": "+X"}], "stretch": {"axis": "X", "range": [.1, 8]}},
            "transform_set": {"select": {"assembly": "rail"}, "expect_count": 1, "translate_cm": [0, 100, 0]},
            "repeat": {"assembly": "rail", "ring": {"center_cm": fields["at_cm"], "radius_cm": 400, "count": 8}},
            "scatter": {"assembly": "rail", "polygon_cm": [[50000, 51000], [52000, 51000],
                                                            [52000, 52500], [50000, 52500]],
                        "count": 12, "seed": 37, "min_distance_cm": 250, "support": "terrain",
                        "exclude": [{"bounds_cm": [50850, 51000, 51150, 52500]}]},
        }
        if name not in operations:
            return None
        operation = {"op": name, **operations[name]}
        if name != "transform_set":
            operation["id"] = "post"
        result = {"schema": 1, "base_sha256": "0" * 64, "operations": [operation]}
        if name in {"place_assembly", "repeat", "scatter"}:
            result["assemblies"] = {"rail": [{"id": "foot", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}}]}
        return result
    checks = {
        "position": {"instance": "post", "expected_cm": fields["at_cm"]},
        "bounds": {"ids": ["post"], "expected_cm": [fields["at_cm"], [50200, 51200, 1264]]},
        "gap": {"anchor": "post", "other": "anchor", "expected_cm": 0},
        "clear_volume": {"min_cm": fields["at_cm"], "max_cm": [50200, 51200, 1264]},
        "walkable_route": {"points_cm": [fields["at_cm"], [50200, 51000, 1064]], "width_cm": 90,
                           "height_cm": 180, "max_step_cm": 20},
        "footprint_support": {"instance": "post"},
        "rests_on": {"instance": "post", "on": ["deck"], "tolerance_cm": 1},
        "overhead": {"ids": ["roof"], "points_cm": [[50000, 51000, 1000], [50100, 51000, 1000]],
                     "width_cm": 100, "height_range_cm": [180, 500], "min_fraction": .95},
        "joint": {"a": {"id": "post", "face": "+Z"}, "b": {"id": "roof", "face": "-Z"}},
    }
    if name not in checks:
        return None
    return {"schema": 1, "checks": [{"id": "check", "type": name, **checks[name]}]}


def focused(topic, op=None, check=None):
    if (op is not None and topic not in {"compose", "edit"}) or (check is not None and topic != "verify"):
        raise cli.CliError(cli.USAGE, "invalid_arguments", "Use --op with compose/edit or --check with verify.",
                           "Run pugc --agent schema TOPIC for the available choices.")
    schema = contract(topic)
    definitions = schema["$defs"]
    if topic in {"compose", "edit"}:
        discriminator, flag, selected = "op", "--op", op
        node = schema["properties"]["operations"]["items"]
    elif topic == "verify":
        discriminator, flag, selected = "type", "--check", check
        node = definitions["checks"]["items"]
    else:
        return cli.response({"topic": topic, "required": schema.get("required", []),
                             "full": f"pugc --json schema {topic}"})
    branches = dict(_branches(node, definitions, discriminator))
    if selected is None:
        return cli.response({"topic": topic, "choices": list(branches), "example": f"pugc --agent schema {topic} {flag} {next(iter(branches))}",
                             "full": f"pugc --json schema {topic}"})
    if selected not in branches:
        raise cli.CliError(cli.USAGE, "invalid_arguments", f"Unknown {flag} {selected!r}.",
                           "Choose one of: " + ", ".join(branches) + ".", field=flag)
    branch = branches[selected]
    result = {"topic": topic, discriminator: selected, **_fields(branch, definitions, discriminator=discriminator)}
    example = _example(selected, discriminator)
    if example is not None:
        result["example"] = example
    else:
        result["example_status"] = "no_curated_example"
    if discriminator == "op":
        if selected in {"add", "array", "attach"}:
            fields = result["required"]["fields"]
            if topic == "edit":
                fields.get("optional", {}).pop("fit_ref", None)
                fields.setdefault("forbidden", []).append("fit_ref")
                fields["required"]["objectId"] = fields["optional"].pop("objectId")
            else:
                fields["exactly_one"] = ["objectId", "fit_ref"]
                fields["fit_ref_requires"] = "Use compose --palette and a pinned palette_sha256. Omit native scale and rotation."
        result["run"] = "Replace base_sha256 with inspect.project_sha256; use real placement IDs."
        defaults = {"zone": "near", "rotation_xyzw": [0, 0, 0, 1], "scale": [1, 1, 1]}
        if selected in {"add", "array", "place_relative", "place_assembly"}:
            result["placement_defaults"] = defaults
        if selected == "array":
            result["limit"] = "10000 generated placements per request; IDs append indices, last axis varies fastest."
        if selected == "transform_set":
            result["exactly_one"] = ["select", "selection_file"]
            result["requires"] = "translate_cm and/or yaw_deg with center_cm; filters combine with AND."
            result["units"] = "XYZ cm; yaw degrees about +Z"
        if selected == "repeat":
            result["exactly_one"] = ["ring", "path"]
            result["limit"] = "Stable slot/part IDs; 10000 expanded parts shared across operations."
            result["units"] = "XYZ cm, XY stations; yaw degrees about +Z"
        if selected == "scatter":
            result["limit"] = "128 copies, 4096 trials per scatter, 8192 per recipe; full mesh footprints and rigid support."
            result["seed"] = "Only this operation's pose stream changes; stable SLOT/PART IDs."
            result["units"] = "XY cm; yaw degrees about +Z"
        if selected == "span":
            result["yaw_rule"] = "Z requires fixed yaw_deg; X/Y derive yaw and reject an explicit one."
        if selected == "place_assembly":
            result["part"] = _fields(definitions["assemblyPart"], definitions)
            result["part"]["requires"] = "Use fields.at_cm or attach to a previous local part, not both."
            result["part"]["required"]["fields"]["exactly_one"] = ["objectId", "fit_ref"]
            result["limit"] = "10000 generated placements shared with arrays; IDs use copy-id/part-id; local at_cm."
        if any(k in result.get("optional", {}) or k in result.get("required", {}) for k in ("at_cm", "axes", "fields", "gap_cm")):
            result["units"] = "XYZ cm; yaw degrees about +Z"
    else:
        result["units"] = "XYZ cm; slopes in degrees"
        defaults = result.setdefault("defaults", {})
        if selected in {"clear_volume", "gap", "bounds", "position", "footprint_support", "joint"}:
            defaults["tolerance_cm"] = 0 if selected == "clear_volume" else 1
        if selected == "walkable_route":
            defaults.update(step_cm="min(50,width_cm/2)", support_band_cm="max(50,2*max_step_cm)", max_slope_deg=45)
            result["limits"] = ["4096 total support samples", "distinct XY on each leg", "max_step_cm+tolerance_cm<height_cm"]
        if selected == "footprint_support":
            defaults["samples"] = 7
        if selected == "gap":
            defaults["axis"] = "+X"
    if selected in {"place_relative", "gap", "attach", "joint"}:
        result["embedding"] = (
            "Signed gap in cm. Use -20 to inset by 20 cm, 0 for flush, positive for space. "
            "Check player views and required clear_volume or walkable_route separately."
        )
    result["full"] = f"pugc --json schema {topic}"
    return cli.response(result)
