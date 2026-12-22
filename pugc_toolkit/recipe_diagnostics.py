"""Preflight authored JSON without opening geometry or producing a map candidate."""
from difflib import SequenceMatcher
from functools import cache
from itertools import product
import json
from math import prod
from pathlib import Path
import re
import sys

from . import cli_protocol as cli, schema_cli
from .batch_edit import MAX_GENERATED_PLACEMENTS, _updated, read_revision
from .game_space import TRANSFORM, transform_key
from .ugc_validation import finite
from .verify_map import parse_checks

MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 64
MAX_ROWS = 10_000
MISSING = object()
SINGLE_PLACEMENTS = frozenset({"add", "place_relative", "attach", "span"})
EXISTING_PLACEMENTS = frozenset({"update", "delete", "seat"})
EXPANDING_PLACEMENTS = frozenset({"array", "place_assembly", "repeat", "scatter"})
IDENTITY_PRESERVING = frozenset({"transform_set"})


def pointer(parts):
    """RFC 6901 pointer to the source value (the empty string names the root)."""
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def problem(path, parts, code, message, *, instance_id=None, check_id=None, expected=None, **details):
    result = cli.diagnostic(code, message, "Correct the flagged input and retry.", path=path,
                            instance_id=instance_id, check_id=check_id)
    return {**result, "pointer": pointer(parts), **({"expected": expected} if expected else {}), **details}


class _ObjectPairs(list):
    """Distinguishes JSON objects from arrays before repeated keys are checked."""


def _restore(value, path, parts, diagnostics):
    if len(parts) > MAX_DEPTH:
        diagnostics.append(problem(path, parts, "request_limit", f"Use at most {MAX_DEPTH} levels."))
        return None
    if isinstance(value, _ObjectPairs):
        result = {}
        for key, child in value:
            if key in result:
                diagnostics.append(problem(path, (*parts, key), "duplicate_key", "Use each object key once."))
                continue
            result[key] = _restore(child, path, (*parts, key), diagnostics)
        return result
    if isinstance(value, list):
        return [_restore(item, path, (*parts, index), diagnostics) for index, item in enumerate(value)]
    return value


class _InvalidConstant(ValueError):
    pass


def _invalid_constant(value):
    raise _InvalidConstant(f"{value} is not a JSON number.")


# Match complete quoted strings first so words in IDs do not count as numbers.
_JSON_STRINGS_OR_CONSTANTS = re.compile(r'"(?:[^"\\]|\\.)*"|(?P<constant>-?Infinity|NaN)', re.DOTALL)


def _position(source, at):
    return {"line": source.count("\n", 0, at) + 1, "column": at - source.rfind("\n", 0, at)}


def _read(path):
    if path is None:
        stream = getattr(sys.stdin, "buffer", sys.stdin)
        raw = stream.read(MAX_REQUEST_BYTES + 1)
    else:
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_REQUEST_BYTES + 1)
    size = len(raw.encode("utf-8") if isinstance(raw, str) else raw)
    if size > MAX_REQUEST_BYTES:
        return None, [problem(path, (), "request_limit", f"Send at most {MAX_REQUEST_BYTES} UTF-8 bytes.")]
    try:
        source = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        parsed = json.loads(source, object_pairs_hook=_ObjectPairs, parse_constant=_invalid_constant)
    except json.JSONDecodeError as exc:
        return None, [problem(path, (), "json_syntax", exc.msg, line=exc.lineno, column=exc.colno)]
    except _InvalidConstant as exc:
        match = next(match for match in _JSON_STRINGS_OR_CONSTANTS.finditer(source) if match["constant"])
        return None, [problem(path, (), "json_syntax", str(exc), **_position(source, match.start()))]
    except UnicodeDecodeError as exc:
        prefix = exc.object[:exc.start].decode("utf-8")
        return None, [problem(path, (), "json_syntax", "Expected UTF-8 JSON.", **_position(prefix, len(prefix)))]
    except RecursionError:
        return None, [problem(path, (), "request_limit", f"Use at most {MAX_DEPTH} levels.")]
    except ValueError:
        # CPython raises ValueError for integers exceeding its configured digit limit.
        return None, [problem(path, (), "request_limit", "Numeric literal exceeds parser limits.")]
    diagnostics = []
    return _restore(parsed, path, (), diagnostics), diagnostics


@cache
def _contract(mode):
    return schema_cli.contract(mode)


def _resolve(rule, definitions):
    while "$ref" in rule:
        rule = definitions[rule["$ref"].removeprefix("#/$defs/")]
    return rule


def _variants(rule, definitions, discriminator):
    rule = _resolve(rule, definitions)
    choice = rule.get("properties", {}).get(discriminator, {})
    if "const" in choice:
        yield choice["const"], rule
    else:
        for subrule in rule.get("oneOf", ()):
            yield from _variants(subrule, definitions, discriminator)


def _placement_targets(op, loc):
    """Addresses known to be ID references, not any field resembling an ID."""
    kind = op["op"]
    if kind == "place_relative":
        yield op["anchor_id"], (*loc, "anchor_id")
    elif kind == "attach":
        yield op["to"]["id"], (*loc, "to", "id")
    elif kind == "span":
        for slot, target in enumerate(op["to"]):
            yield target["id"], (*loc, "to", slot, "id")


def _presence(value, rule):
    """Evaluate cheap presence and constant predicates; defer unknown predicates."""
    if not isinstance(rule, dict) or rule.keys() - {"required", "not", "allOf", "anyOf", "oneOf",
                                                   "properties", "const", "type"}:
        return None
    results = []
    if "const" in rule:
        results.append(value == rule["const"])
    if "type" in rule:
        results.append(_type(value, rule["type"]))
    if isinstance(value, dict):
        results.append(all(key in value for key in rule.get("required", ())))
        results.extend(_presence(value[key], child) for key, child in rule.get("properties", {}).items()
                       if key in value)
    if "not" in rule:
        match = _presence(value, rule["not"])
        results.append(None if match is None else not match)
    for key, combine in (("allOf", all), ("anyOf", any), ("oneOf", lambda matches: sum(matches) == 1)):
        if key in rule:
            matches = [_presence(value, part) for part in rule[key]]
            results.append(None if None in matches else combine(matches))
    return False if False in results else None if None in results else True


def _type(value, expected):
    return {
        "object": isinstance(value, dict), "array": isinstance(value, list),
        "string": isinstance(value, str), "integer": type(value) is int,
        "number": finite(value), "boolean": type(value) is bool, "null": value is None,
    }[expected]


def _unit(field):
    return next((unit for unit in ("cm", "m", "deg") if field.endswith("_" + unit)), None)


class _Preflight:
    def __init__(self, mode, request_path, transform=TRANSFORM):
        self.mode = mode
        self.path = request_path
        self.contract = _contract(mode)
        self.definitions = self.contract["$defs"]
        if transform != TRANSFORM:
            # The published modern schema uses game XYZ. The execution parser also accepts
            # metre-based edits against a legacy project; use its unit convention without
            # broadening the published game-space schema.
            self.definitions = {**self.definitions}
            fields = self.definitions["fields"]
            props = {k: v for k, v in fields["properties"].items() if k not in {"at_cm", "yaw_deg"}}
            self.definitions["legacyFields"] = {**fields, "properties": {**props, "at_m": {"$ref": "#/$defs/triple"}}}
        self.transform = transform
        self.diagnostics = []
        self.row = {}
        self.kind = None

    def add(self, parts, code, message, **details):
        self.diagnostics.append(problem(self.path, parts, code, message, **self.row, **details))

    def unknown(self, parts, props):
        field = parts[-1]
        suggestions = sorted(((SequenceMatcher(a=field, b=name, autojunk=False).ratio(), name)
                              for name in props if name not in {"id", "op", "type"}), reverse=True)
        suggest = len(field) <= 64 and suggestions and suggestions[0][0] >= .76 and (
            len(suggestions) == 1 or suggestions[0][0] - suggestions[1][0] >= .12
        )
        if suggest:
            name = suggestions[0][1]
            unit = _unit(name)
            self.add(parts, "unknown_field", "Unsupported field.", suggest=name, **({"unit": unit} if unit else {}))
        else:
            expected = f"pugc schema {self.mode} ({self.kind})" if self.kind else f"pugc schema {self.mode}"
            self.add(parts, "unknown_field", "Unsupported field.", expected=expected)

    def shape(self, value, rule, parts, *, shallow=False):
        rule = _resolve(rule, self.definitions)
        kinds = rule.get("type")
        if kinds and not any(_type(value, kind) for kind in ([kinds] if isinstance(kinds, str) else kinds)):
            expected = " or ".join(kinds) if isinstance(kinds, list) else "finite " + kinds if kinds == "number" else kinds
            self.add(parts, "invalid_value", "Wrong value type.", expected=expected)
            return
        if "const" in rule:
            constant = rule["const"]
            if type(value) is not type(constant) or value != constant:
                self.add(parts, "invalid_value", "Wrong literal value.", expected=str(constant))
                return
        if "enum" in rule and value not in rule["enum"]:
            self.add(parts, "invalid_value", "Unsupported value.", expected=" | ".join(rule["enum"]))
            return
        for subrule in rule.get("allOf", ()):
            self.shape(value, subrule, parts, shallow=shallow)
        if isinstance(value, dict):
            self.object_constraints(value, rule, parts)
            forbidden = rule.get("not", {}).get("required", ())
            if forbidden and all(key in value for key in forbidden):
                message = "Do not combine these fields." if len(forbidden) > 1 else "Not allowed here."
                expected = " or ".join(forbidden) if len(forbidden) > 1 else None
                self.add((*parts, forbidden[0]), "conflicting_fields", message, expected=expected)
            elif not forbidden and "not" in rule and _presence(value, rule["not"]) is True:
                self.add(parts, "conflicting_fields", "These fields are not allowed together.")
            for choice in ("oneOf", "anyOf"):
                options = rule.get(choice, ())
                if (options and not all(branch.keys() == {"required"} for branch in options)
                        and _presence(value, {choice: options}) is False):
                    self.add(parts, "invalid_value", "Choose a supported combination of fields.")
            if "if" in rule:
                match = _presence(value, rule["if"])
                if match is not None:
                    branch = rule.get("then" if match else "else")
                    if branch is not None:
                        self.shape(value, branch, parts, shallow=shallow)
            for key in rule.get("required", ()):
                if key not in value:
                    # A position specified in the other coordinate system is flagged at that
                    # original field, not again at the absent counterpart.
                    if (key == "at_cm" and "at_m" in value) or (key == "at_m" and "at_cm" in value):
                        continue
                    self.add((*parts, key), "missing_field", "Required field.", expected=key)
            props = rule.get("properties", {})
            additional = rule.get("additionalProperties")
            for key, item in value.items():
                if key in props:
                    if not shallow:
                        self.shape(item, props[key], (*parts, key))
                elif additional is False:
                    if key in ("at_m", "at_cm") and ({"at_cm", "at_m"} & props.keys()):
                        other = "at_cm" if key == "at_m" else "at_m"
                        self.add((*parts, key), "wrong_unit", "Wrong coordinate system.", expected=other,
                                 unit=_unit(other))
                    else:
                        self.unknown((*parts, key), props)
                elif isinstance(additional, dict):
                    self.shape(item, additional, (*parts, key))
        if isinstance(value, list):
            lo, hi = rule.get("minItems", 0), rule.get("maxItems", MAX_ROWS)
            if not lo <= len(value) <= hi:
                self.add(parts, "request_limit" if len(value) > MAX_ROWS else "invalid_value",
                         "Wrong array length.", expected=str(lo) if lo == hi else f"{lo}–{hi} items")
                return
            if "items" in rule and not shallow:
                for index, item in enumerate(value):
                    self.shape(item, rule["items"], (*parts, index))
            if rule.get("uniqueItems") and all(isinstance(item, str) for item in value):
                seen = set()
                for index, item in enumerate(value):
                    if item in seen:
                        self.add((*parts, index), "duplicate_id", "Use distinct placement IDs.")
                    seen.add(item)
        if isinstance(value, str):
            if len(value) < rule.get("minLength", 0):
                self.add(parts, "invalid_value", "Empty string.", expected="nonempty string")
            if "pattern" in rule and not re.fullmatch(rule["pattern"], value):
                expected = ("64 hex digits" if parts[-1].endswith("_sha256") else
                            "palette slot like rail/0" if parts[-1] == "fit_ref" else
                            "local ID without '/'" if rule["pattern"] == "^[^/]+$" else rule["pattern"])
                self.add(parts, "invalid_value", "Wrong string format.", expected=expected)
        if finite(value):
            for bound, compare, symbol in (
                ("minimum", lambda left, right: left >= right, "≥"),
                ("maximum", lambda left, right: left <= right, "≤"),
                ("exclusiveMinimum", lambda left, right: left > right, ">"),
                ("exclusiveMaximum", lambda left, right: left < right, "<"),
            ):
                if bound in rule and not compare(value, rule[bound]):
                    self.add(parts, "invalid_value", "Value outside range.", expected=f"{symbol}{rule[bound]}")
                    break

    def object_constraints(self, value, rule, parts):
        # Choice clauses of the form {required: [...]} describe one-of fields, not
        # an operation discriminator. Emit one diagnostic instead of all branches.
        for kind in ("oneOf", "anyOf"):
            options = rule.get(kind, ())
            if options and all(branch.keys() == {"required"} for branch in options):
                matches = sum(all(field in value for field in branch["required"]) for branch in options)
                if not matches or (kind == "oneOf" and matches != 1):
                    expected = " or ".join("+".join(branch["required"]) for branch in options)
                    self.add(parts, "invalid_choice", "Choose one field group." if kind == "oneOf"
                             else "At least one field group is required.", expected=expected)
        for field, required in rule.get("dependentRequired", {}).items():
            if field in value:
                for key in required:
                    if key not in value:
                        self.add((*parts, key), "missing_field", f"Required with {field}.", expected=key)

    def field_parser(self, fields, parts, transform):
        """Run the same field conversion and finite checks as execution."""
        if isinstance(fields, dict):
            def fail(field, message):
                self.add((*parts, field), "invalid_value", message)
            # Published palettes lower fit_ref to native fields later. The preflight
            # validates its schema but must not open archives or invent its resolution.
            _updated({transform: {}}, {name: value for name, value in fields.items() if name != "fit_ref"},
                     fail, transform)

    def assemblies(self, request):
        result = {}
        invalid = set()
        to_check = request.get("assemblies", {})
        if not isinstance(to_check, dict):
            self.add(("assemblies",), "invalid_value", "Wrong value type.", expected="object")
            return result, invalid
        n_parts = 0
        for name, items in to_check.items():
            parts = ("assemblies", name)
            if not name or not isinstance(items, list) or not items:
                self.add(parts, "invalid_value", "Assembly needs a name and at least one part.",
                         expected="nonempty array of parts")
                invalid.add(name)
                continue
            n_parts += len(items)
            if n_parts > MAX_ROWS:
                self.add(parts, "request_limit", f"Define at most {MAX_ROWS} assembly parts.")
                invalid.update(to_check)
                return result, invalid
            ids = set()
            for index, item in enumerate(items):
                before = len(self.diagnostics)
                key = item.get("id") if isinstance(item, dict) else None
                self.row = {"instance_id": key} if isinstance(key, str) and key else {}
                loc = (*parts, index)
                self.shape(item, self.definitions["assemblyPart"], loc)
                if len(self.diagnostics) == before and "attach" in item:
                    target = item["attach"]["to"]["id"]
                    if target not in ids:
                        self.add((*loc, "attach", "to", "id"), "missing_id",
                                 "Reference a previous part of this assembly.")
                if isinstance(key, str) and key:
                    if key in ids:
                        self.add((*loc, "id"), "duplicate_id", "Use a unique local part ID.")
                    ids.add(key)
                if len(self.diagnostics) == before:
                    self.field_parser(item["fields"], (*loc, "fields"), TRANSFORM)
                if len(self.diagnostics) > before:
                    invalid.add(name)
            result[name] = items
        self.row = {}
        return result, invalid

    def operation_rules(self):
        return dict(_variants(self.contract["properties"]["operations"]["items"], self.definitions, "op"))

    def operation(self, op, loc, rules):
        if not isinstance(op, dict):
            self.add(loc, "invalid_value", "Wrong value type.", expected="operation object")
            return
        kind = op.get("op")
        if not isinstance(kind, str) or kind not in rules:
            self.add((*loc, "op"), "operation_context" if kind == "place_assembly" else "unknown_operation",
                     "Operation not available here.", expected=" | ".join(rules))
            return
        if self.transform != TRANSFORM:
            if kind not in {"add", "update", "delete"}:
                self.add((*loc, "op"), "operation_context", "Migrate to game space first.")
                return
            if kind != "delete":
                fields = {"$ref": "#/$defs/legacyFields"}
                if kind == "add":
                    fields = {"allOf": [fields, {"required": ["objectId", "assembly", "at_m"]}]}
                rules = {**rules, kind: {**rules[kind], "properties": {**rules[kind]["properties"], "fields": fields}}}
        begin = len(self.diagnostics)
        self.shape(op, rules[kind], loc)
        if len(self.diagnostics) != begin:
            return
        if isinstance(op.get("fields"), dict) and "fit_ref" in op["fields"] and self.mode == "edit":
            self.add((*loc, "fields", "fit_ref"), "operation_context", "Use fit_ref in compose with a pinned palette.")
            return
        if kind in {"add", "update", "array", "attach", "span"}:
            self.field_parser(op["fields"], (*loc, "fields"), self.transform)
        if kind == "place_relative":
            fields = {key: op[key] for key in ("objectId", "assembly", "zone", "yaw_deg", "rotation_xyzw", "scale")
                      if key in op}
            self.field_parser(fields, loc, self.transform)

    def check(self, item, loc, rules, ids):
        if not isinstance(item, dict):
            self.add(loc, "invalid_value", "Wrong value type.", expected="check object")
            return
        start = len(self.diagnostics)
        key, kind = item.get("id"), item.get("type")
        if isinstance(key, str) and key:
            if key in ids:
                self.add((*loc, "id"), "duplicate_id", "Use a unique check ID.")
            ids.add(key)
        if not isinstance(kind, str) or kind not in rules:
            self.add((*loc, "type"), "unknown_check", "Unknown check type.", expected=" | ".join(rules))
            return
        self.shape(item, rules[kind], loc)
        if len(self.diagnostics) != start:
            return
        try:
            parse_checks([item], self.path)
        except cli.CliError as exc:
            # Local execution check is already isolated; remap its location to the source index.
            suffix = exc.diagnostic["field"].removeprefix("checks[0]").lstrip(".")
            parts = (*loc, suffix) if suffix else loc
            if kind == "gap" and item["anchor"] == item["other"]:
                self.add((*loc, "other"), "duplicate_id", "Choose IDs different from anchor.")
            else:
                self.add(parts, "invalid_value", str(exc))

    def validate(self, request, project):
        """Return independent structure errors in envelope, part, operation and check order."""
        self.shape(request, self.contract, (), shallow=True)
        if not isinstance(request, dict):
            return self.diagnostics
        for key in ("schema", "base_sha256", "palette_sha256"):
            if key in request and key in self.contract["properties"]:
                self.shape(request[key], self.contract["properties"][key], (key,))

        assemblies, bad_assemblies = self.assemblies(request) if self.mode == "compose" else ({}, set())
        operations = request.get("operations", MISSING)
        if operations is MISSING:
            operations = []
        elif not isinstance(operations, list) or len(operations) > MAX_ROWS:
            self.add(("operations",), "invalid_value" if not isinstance(operations, list) else "request_limit",
                     "Expected an operation array.", expected=f"0–{MAX_ROWS} operations")
            operations = []

        from .scatter_layout import MAX_REQUEST_TRIALS, trial_budget

        if trial_budget(operations) > MAX_REQUEST_TRIALS:
            self.add(("operations",), "request_limit", f"Reserve at most {MAX_REQUEST_TRIALS} scatter trials per request.")
        rules = self.operation_rules()
        valid_ops, broken, broken_arrays, broken_copies = [], {}, {}, {}
        generated = slots = 0
        repeats = {}
        broken_repeats = {}
        for index, op in enumerate(operations):
            loc = ("operations", index)
            kind, key = (op.get("op"), op.get("id")) if isinstance(op, dict) else (None, None)
            self.row = {"instance_id": key} if isinstance(key, str) and key else {}
            self.kind = kind if isinstance(kind, str) and kind in rules else None
            before = len(self.diagnostics)
            self.operation(op, loc, rules)
            if len(self.diagnostics) == before:
                if kind == "place_assembly":
                    name = op["assembly"]
                    if name in bad_assemblies:
                        self.add((*loc, "assembly"), "dependent", "Fix the assembly definition first.",
                                 depends_on=pointer(("assemblies", name)))
                    elif name not in assemblies:
                        self.add((*loc, "assembly"), "unknown_assembly", "No assembly with that name.")
                    else:
                        generated += len(assemblies[name])
                elif kind == "repeat":
                    from .repeat_layout import plan
                    relevant = [op["assembly"], *op.get("variants", [])]
                    bad = next((name for name in relevant if name in bad_assemblies), None)
                    if bad is not None:
                        self.add((*loc, "assembly"), "dependent", "Fix the assembly definition first.",
                                 depends_on=pointer(("assemblies", bad)))
                    else:
                        try:
                            names = {name: {part["id"] for part in parts} for name, parts in assemblies.items()
                                     if name not in bad_assemblies}
                            n, rows, profile_part = plan(op, names, budget=MAX_GENERATED_PLACEMENTS - slots)
                            active = {variant for _, variant, *_ in rows}
                            if profile_part is not None and any(
                                    part["id"] == profile_part and "attach" in part
                                    for variant in active for part in assemblies[variant]):
                                self.add((*loc, "profile", "part"), "invalid_value",
                                         "Use offset_z_cm on a part with an explicit local at_cm.")
                            else:
                                slots += n
                                generated += sum(len(assemblies[variant]) for _, variant, *_ in rows)
                                repeats[loc] = rows
                        except ValueError as exc:
                            self.add(loc, "invalid_value", str(exc))
                elif kind == "scatter":
                    from .scatter_layout import spec

                    name = op["assembly"]
                    if name in bad_assemblies:
                        self.add((*loc, "assembly"), "dependent", "Fix the assembly definition first.",
                                 depends_on=pointer(("assemblies", name)))
                    else:
                        try:
                            spec(op, assemblies)
                            generated += op["count"] * len(assemblies[name])
                        except ValueError as exc:
                            self.add(loc, "invalid_value", str(exc))
                elif kind == "array":
                    generated += prod(axis["count"] for axis in op["axes"])
                if generated > MAX_GENERATED_PLACEMENTS and kind in {"array", "place_assembly", "repeat", "scatter"}:
                    self.add((*loc, "axes" if kind == "array" else "assembly"), "request_limit",
                             f"Generate at most {MAX_GENERATED_PLACEMENTS} placements total.")
                    # Charge the diagnostic to the operation crossing the cap. Never enumerate
                    # generated IDs when the total exceeds the cap.
                if len(self.diagnostics) == before:
                    valid_ops.append((loc, op))
                    continue
            if isinstance(kind, str) and isinstance(key, str) and key:
                if kind in SINGLE_PLACEMENTS:
                    broken.setdefault(key, loc)
                elif kind == "array":
                    broken_arrays.setdefault(key, loc)
                elif kind == "place_assembly":
                    broken_copies.setdefault(key, loc)
                elif kind in {"repeat", "scatter"}:
                    broken_repeats.setdefault(key, loc)

        self.row = {}
        self.kind = None
        known = set()
        if isinstance(project, dict) and isinstance(project.get("instances"), list):
            known = {row["id"] for row in project["instances"]
                     if isinstance(row, dict) and isinstance(row.get("id"), str)}
        current = set(known)
        reported_dependencies = set()

        def dependency(key):
            if key in broken:
                return broken[key]
            parent, slash, _part = key.rpartition("/")
            if slash:
                prefix, sep, suffix = parent.rpartition("-")
                if sep and suffix.isascii() and suffix.isdigit() and prefix in broken_repeats:
                    return broken_repeats[prefix]
            if slash and parent in broken_copies:
                return broken_copies[parent]
            # Arrays accept at most three axes and generate zero-based suffixes.
            prefix = key
            for _ in range(3):
                prefix, dash, index = prefix.rpartition("-")
                if not dash or not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})", index):
                    break
                if prefix in broken_arrays:
                    return broken_arrays[prefix]
            return None

        def reference(key, loc, *, report_missing=False):
            if key in current:
                return True
            root = dependency(key)
            if root is not None and loc[0] == "operations" and root[1] >= loc[1]:
                root = None  # A later producer cannot satisfy an earlier reference.
            if root is not None:
                if root not in reported_dependencies:
                    self.add(loc, "dependent", "Fix the referenced operation first.", depends_on=pointer(root))
                    reported_dependencies.add(root)
            elif report_missing and project is not None:
                self.add(loc, "missing_id", "Placement does not exist at this step.")
            else:
                return project is None
            return False

        identities_complete = generated <= MAX_GENERATED_PLACEMENTS
        if identities_complete:
            for loc, op in valid_ops:
                kind = op["op"]
                if kind in IDENTITY_PRESERVING:
                    continue
                if kind not in SINGLE_PLACEMENTS | EXISTING_PLACEMENTS | EXPANDING_PLACEMENTS:
                    # A schema describes fields, not the effects of an operation.
                    # Defer identity checks past this operation to its execution.
                    identities_complete = False
                    break
                key = op["id"]
                self.row = {"instance_id": key}
                if kind in EXISTING_PLACEMENTS:
                    if reference(key, (*loc, "id"), report_missing=True) and kind == "delete":
                        current.discard(key)
                    continue
                resolved = True
                for target, at in _placement_targets(op, loc):
                    self.row = {"instance_id": target}
                    if not reference(target, at, report_missing=True):
                        resolved = False
                self.row = {"instance_id": key}
                if not resolved:
                    broken.setdefault(key, loc)
                    continue
                if kind == "repeat":
                    ids = (f"{key}-{i}/{part['id']}" for i, variant, *_ in repeats[loc]
                           for part in assemblies[variant])
                elif kind == "scatter":
                    ids = (f"{key}-{slot}/{part['id']}" for slot in range(op["count"])
                           for part in assemblies[op["assembly"]])
                elif kind == "place_assembly":
                    ids = (f"{key}/{part['id']}" for part in assemblies[op["assembly"]])
                elif kind == "array":
                    ids = ("-".join((key, *map(str, indices)))
                           for indices in product(*(range(axis["count"]) for axis in op["axes"])))
                else:
                    ids = (key,)
                for new in ids:
                    if new in current or new in known:
                        self.row = {"instance_id": new}
                        self.add((*loc, "id"), "duplicate_id", "Placement ID already used.")
                        break
                    current.add(new)
        self.row = {}

        if self.mode == "compose" and "checks" in request:
            checks = request["checks"]
            if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_ROWS:
                self.add(("checks",), "invalid_value" if not isinstance(checks, list) or not checks else "request_limit",
                         "Expected a nonempty check array.", expected=f"1–{MAX_ROWS} checks")
            else:
                rules = dict(_variants(self.definitions["checks"]["items"], self.definitions, "type"))
                ids = set()
                for index, check in enumerate(checks):
                    loc = ("checks", index)
                    name, kind = (check.get("id"), check.get("type")) if isinstance(check, dict) else (None, None)
                    self.row = {"check_id": name} if isinstance(name, str) and name else {}
                    self.kind = kind if isinstance(kind, str) and kind in rules else None
                    start = len(self.diagnostics)
                    self.check(check, loc, rules, ids)
                    if len(self.diagnostics) != start or not identities_complete:
                        continue
                    for field in ("instance", "anchor", "other", "ids", "exclude_ids", "on"):
                        if field not in check:
                            continue
                        if isinstance(check[field], list):
                            for slot, key in enumerate(check[field]):
                                reference(key, (*loc, field, slot))
                        else:
                            reference(check[field], (*loc, field))
                    if kind == "joint":
                        for field in ("a", "b"):
                            reference(check[field]["id"], (*loc, field, "id"))
        return self.diagnostics


def diagnose(mode, request, *, request_path=None, project=None):
    """Validate parsed authoring input, e.g. a recipe being assembled in memory."""
    transform = transform_key(project) if isinstance(project, dict) else TRANSFORM
    return _Preflight(mode, request_path, transform).validate(request, project)


def read_authoring_request(mode, project_path, request_path, *, preprocess=None):
    """Read once and preflight against exactly the revision that will be executed.

    Returns (request, original project bytes, error response). No geometry, locks or
    candidate files are opened. The caller executes only if error is None.
    """
    request, diagnostics = _read(request_path)
    if diagnostics:
        return None, None, cli.response(diagnostics=diagnostics, exit_code=cli.INVALID)
    original = project = None
    revision = request.get("base_sha256") if isinstance(request, dict) else None
    if isinstance(revision, str) and re.fullmatch(r"[0-9a-fA-F]{64}", revision):
        try:
            original = read_revision(project_path, revision.lower())
        except cli.CliError as exc:
            exc.diagnostic.update(pointer="/base_sha256", path=str(Path(request_path).absolute())
                                  if request_path is not None else None)
            return request, None, cli.from_error(exc)
        try:
            project = json.loads(original)
        except (ValueError, RecursionError):
            # Execution retains its established handling for an invalid base project.
            pass
    if preprocess is not None:
        request = preprocess(request)
    diagnostics = diagnose(mode, request, request_path=request_path, project=project)
    if diagnostics:
        return request, original, cli.response(diagnostics=diagnostics, exit_code=cli.INVALID)
    return request, original, None
