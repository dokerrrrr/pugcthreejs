"""Read-only checks against released sibling schemas; no feature executable is imported."""
from copy import deepcopy
from hashlib import sha1
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pugc_toolkit import agent_report, agent_view, cli_protocol as cli, schema_cli
from pugc_toolkit.recipe_diagnostics import _Preflight, diagnose

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "extension_contracts"
SIBLINGS = {
    "joint": ("PUGC_JOINT_SCHEMA", ("compose", "edit"), {"attachOp", "spanOp", "array", "update", "delete"}),
    "palette": ("PUGC_PALETTE_SCHEMA", ("compose", "paletteBrief"), {"add", "update"}),
}
REVISION = "a" * 64
FIELDS = {"objectId": 12005, "assembly": "Gallery"}


def references(value):
    if isinstance(value, dict):
        if "$ref" in value:
            prefix, name = value["$ref"].rsplit("/", 1)
            assert prefix == "#/$defs", value["$ref"]
            yield name
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def extract(name, source):
    """Keep the published rules verbatim except for excluded check/operation branches."""
    _, roots, retained_ops = SIBLINGS[name]
    defs = source["$defs"]
    result = {}
    pending = list(roots)
    while pending:
        key = pending.pop()
        if key in result:
            continue
        rule = deepcopy(defs[key])
        if key == "compose":
            del rule["properties"]["checks"]
        if key == "operation":
            rule["oneOf"] = [
                branch for branch in rule["oneOf"]
                if branch.get("$ref", "").removeprefix("#/$defs/") in retained_ops
                or branch.get("properties", {}).get("op", {}).get("const") in retained_ops
            ]
        result[key] = rule
        pending.extend(references(rule))
    return {"$schema": source["$schema"], "$defs": result}


def published(name):
    fixture = json.loads((FIXTURES / f"{name}.json").read_bytes())
    schema = fixture["schema"]
    # No Git history or network is needed: default tests always have valid rules
    # from both commits. With an original full document, verify provenance and
    # run the same behavior checks against all the upstream rules instead.
    path_var, _, _ = SIBLINGS[name]
    if supplied := os.getenv(path_var):
        raw = Path(supplied).read_bytes()
        blob = sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
        if blob != fixture["source"]["blob"]:
            raise AssertionError(f"{path_var} is not the pinned original Git blob: {blob}")
        source = json.loads(raw)
        if extract(name, source) != schema:
            raise AssertionError(f"{name} fixture differs from its published schema fragment")
        return source
    return schema


def provider(schema):
    def contract(topic):
        root = schema["$defs"][schema_cli.TOPICS[topic]]
        return {"$schema": schema["$schema"], **root, "$defs": schema["$defs"]}
    return patch("pugc_toolkit.recipe_diagnostics._contract", side_effect=contract)


def recipe(*ops, **kwargs):
    return {"schema": 1, "base_sha256": REVISION, "operations": list(ops), **kwargs}


def scene(*ids):
    return {"schema": 2, "instances": [{"id": key} for key in ids]}


def attach(key, target):
    return {"op": "attach", "id": key, "fields": FIELDS.copy(),
            "to": {"id": target, "face": "+X"}, "from": {"face": "-X"}}


def span(key, first, second):
    return {"op": "span", "id": key, "fields": FIELDS.copy(),
            "to": [{"id": first, "face": "+X"}, {"id": second, "face": "-X"}],
            "from": [{"face": "-X"}, {"face": "+X"}], "stretch": {"axis": "X", "range": [.8, 1.2]}}


def update(key):
    return {"op": "update", "id": key, "fields": {"yaw_deg": 15}}


def tuples(rows):
    return [(row["code"], row["pointer"], row.get("instance_id")) for row in rows]


class PublishedJointContract(unittest.TestCase):
    def setUp(self):
        self.enterContext(provider(published("joint")))

    def test_every_explicitly_created_id_exists_until_deleted(self):
        ops = [attach("joint", "left"), span("beam", "joint", "right"),
               update("joint"), update("beam")]
        for mode in ("edit", "compose"):
            with self.subTest(mode=mode):
                self.assertEqual(diagnose(mode, recipe(*ops), project=scene("left", "right")), [])
        self.assertEqual(tuples(diagnose("compose", recipe(
            *ops, {"op": "delete", "id": "beam"}, update("beam")), project=scene("left", "right"))),
            [("missing_id", "/operations/5/id", "beam")])

    def test_targets_are_exact_ordered_addresses_and_failed_outputs_are_dependencies(self):
        raw = recipe(attach("joint", "left-old"), span("beam", "joint", "right-old"),
                     update("beam"), update("joint"))
        rows = diagnose("compose", raw, project=scene("left", "right"))
        self.assertEqual(tuples(rows), [
            ("missing_id", "/operations/0/to/id", "left-old"),
            ("dependent", "/operations/1/to/0/id", "joint"),
            ("missing_id", "/operations/1/to/1/id", "right-old"),
            ("dependent", "/operations/2/id", "beam"),
        ])
        self.assertEqual([row["depends_on"] for row in rows if "depends_on" in row], [
            "/operations/0", "/operations/1",
        ])
        lost = recipe(attach("first", "later"), attach("later", "left"))
        self.assertEqual(tuples(diagnose("edit", lost, project=scene("left"))),
                         [("missing_id", "/operations/0/to/id", "later")])

    def test_missing_address_and_incompatible_selector_do_not_mint_an_id(self):
        raw = attach("joint", "left")
        raw["to"]["point_cm"] = [0, 0, 0]
        rows = diagnose("compose", recipe(raw, update("joint")), project=scene("left"))
        self.assertEqual(tuples(rows), [("invalid_value", "/operations/0/to", "joint"),
                                        ("dependent", "/operations/1/id", "joint")])
        raw = span("beam", "left", "right")
        raw["to"][1].pop("id")
        rows = diagnose("compose", recipe(raw, update("beam")), project=scene("left", "right"))
        self.assertEqual(tuples(rows), [("missing_field", "/operations/0/to/1/id", "beam"),
                                        ("dependent", "/operations/1/id", "beam")])

    def test_local_attachment_and_generated_assembly_and_array_targets(self):
        parts = [{"id": "foot", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}},
                 {"id": "leg", "fields": {"objectId": 12005},
                  "attach": {"to": {"id": "foot", "face": "+Z"}, "from": {"face": "-Z"}}}]
        ops = ({"op": "place_assembly", "id": "frame", "assembly": "frame", "at_cm": [1, 2, 3]},
               {"op": "array", "id": "row", "fields": {**FIELDS, "at_cm": [0, 0, 0]},
                "axes": [{"count": 2, "step_cm": [200, 0, 0]}]},
               span("beam", "frame/leg", "row-1"), update("beam"))
        raw = recipe(*ops, assemblies={"frame": parts})
        self.assertEqual(diagnose("compose", raw, project=scene()), [])
        parts[1]["attach"]["to"]["id"] = "frame/foot"
        rows = diagnose("compose", raw, project=scene("frame/foot"))
        self.assertTrue(any(row["pointer"] == "/assemblies/frame/1/attach/to/id" for row in rows))


class PublishedPaletteContract(unittest.TestCase):
    def test_brief_and_unresolved_fit_ref_are_schema_checked_without_pinning_io(self):
        doc = published("palette")
        with provider(doc):
            preflight = _Preflight("compose", None)
            preflight.shape({"schema": 1, "roles": [{"id": "deck", "query": "floor"}]},
                            doc["$defs"]["paletteBrief"], ())
            self.assertEqual(preflight.diagnostics, [])
            fit = {"op": "add", "id": "deck-a", "fields": {"fit_ref": "deck/0", "assembly": "Gallery",
                                                         "at_cm": [0, 0, 0]}}
            raw = recipe(fit, update("deck-a"), palette_sha256=REVISION)
            self.assertEqual(diagnose("compose", raw, project=scene()), [])
            fit["fields"]["objectId"] = 12005
            rows = diagnose("compose", raw, project=scene())
            self.assertEqual(tuples(rows), [("invalid_value", "/operations/0/fields", "deck-a"),
                                            ("dependent", "/operations/1/id", "deck-a")])


class ExtensionBoundaries(unittest.TestCase):
    def test_opaque_schema_names_do_not_guess_effect_even_with_an_id(self):
        contract = deepcopy(schema_cli.contract("compose"))
        contract["$defs"]["operation"]["oneOf"].append({
            "type": "object", "required": ["op"], "properties": {"op": {"const": "opaque"},
                                                                  "id": {"type": "string"}},
            "oneOf": [{"required": ["id"]}, {"not": {"required": ["id"]}}],
        })
        payload = recipe(update("missing-before"), {"op": "opaque", "id": "existing"},
                         {"op": "opaque"}, update("maybe-new"), {"op": "update", "id": "bogus"})
        with patch("pugc_toolkit.recipe_diagnostics._contract", return_value=contract):
            rows = diagnose("compose", payload, project=scene("existing"))
        self.assertEqual([row["pointer"] for row in rows], ["/operations/4/fields", "/operations/0/id"])

    def test_malformed_operation_name_remains_a_field_diagnostic(self):
        rows = diagnose("compose", recipe({"op": ["attach"], "id": "joint"}), project=scene())
        self.assertEqual(tuples(rows), [("unknown_operation", "/operations/0/op", "joint")])

    def test_palette_projection_keeps_every_slot_and_keeps_unknown_command_bounded(self):
        roles = [{"id": f"role-{n}", "status": "ready", "slots": [
            [f"role-{n}/{i}", 12005, "A deliberately long candidate name", [500, 100, 250], 1, "mesh", "native"]
            for i in range(3)]} for n in range(8)]
        data = {"palette_sha256": "0" * 64, "mesh_sha256": "1" * 64, "appearance": "not_verified",
                "columns": ["slot", "objectId", "name", "size_cm", "weight", "source", "fit"], "roles": roles}
        result = cli.response(data, artifacts={"palette": "selected.palette.json"})
        projected = agent_view.project(result, "palette")
        self.assertEqual(projected["data"], {"view": agent_view.VIEW, **data})
        self.assertEqual(projected["artifacts"], result["artifacts"])
        self.assertNotIn("roles", agent_view.project(result, "unknown")["data"])

    def test_report_cannot_alias_palette_input_even_before_it_exists(self):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            palette = work / "roles.json"
            args = SimpleNamespace(command="compose", project=work / "project.json", out=None,
                                   palette=palette, full_report=palette)
            with self.assertRaises(cli.CliError) as failure:
                agent_report.target(args)
            self.assertEqual(failure.exception.diagnostic["code"], "report_path_conflict")
            self.assertFalse(palette.exists())
            palette.write_text('{"report_schema":1,"response":{}}', encoding="utf-8")
            alias = work / "same-data.json"
            os.link(palette, alias)
            args.full_report = alias
            with self.assertRaises(cli.CliError) as failure:
                agent_report.target(args)
            self.assertIn("Conflicting input", str(failure.exception))
            self.assertEqual(alias.read_bytes(), b'{"report_schema":1,"response":{}}')
