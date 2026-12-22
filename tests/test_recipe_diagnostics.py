"""Agent preflight and the legacy compatibility path, without optional assets."""
from copy import deepcopy
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pugc_toolkit import schema_cli, verify_map
from pugc_toolkit.recipe_diagnostics import MAX_REQUEST_BYTES, _read, diagnose

REVISION = "a" * 64
ROOT = Path(__file__).resolve().parents[1]


def add(index):
    return {"op": "add", "id": f"part-{index}", "fields": {
        "objectId": 12005, "assembly": "Demo", "at_cm": [index * 200, 0, 20], "yaw_deg": 0,
    }}


def recipe(*operations):
    return {"schema": 1, "base_sha256": REVISION, "operations": list(operations)}


class RecipeStructureTest(unittest.TestCase):
    def test_structure_and_dependency_paths(self):
        raw = recipe(
            {"op": "place_assembly", "id": "copy", "assembly": "a/~", "at_cm": [0, 0, 0]},
            {"op": "unknown", "id": "odd", "bogus": {"ignored": True}},
            add(2),
            add(3),
            add(2),
        )
        raw["operations"][2]["fields"]["at_m"] = [0, 0, 0]
        raw["operations"][3]["fields"]["rotation_xyzw"] = [0, 0, 0, 1]
        raw["assemblies"] = {"a/~": [{"id": "leg", "fields": {"objectId": 12005, "at_cm": [1, 2, 3], "yaw_deq": 5}}]}
        raw["checks"] = [
            {"id": f"pos-{i}", "type": "position", "instance": f"copy/leg{i}", "expected_cm": [0, 0, 0]}
            for i in range(10)
        ] + [{"id": "mystery", "type": "invalid", "nested": {"ignored": True}}]
        rows = diagnose("compose", raw)
        self.assertEqual([(row["pointer"], row["code"]) for row in rows], [
            ("/assemblies/a~1~0/0/fields/yaw_deq", "unknown_field"),
            ("/operations/0/assembly", "dependent"),
            ("/operations/1/op", "unknown_operation"),
            ("/operations/2/fields/at_m", "wrong_unit"),
            ("/operations/3/fields/yaw_deg", "conflicting_fields"),
            ("/checks/0/instance", "dependent"),
            ("/checks/10/type", "unknown_check"),
        ])
        self.assertEqual((rows[0]["suggest"], rows[0]["unit"], rows[0]["instance_id"]), ("yaw_deg", "deg", "leg"))
        self.assertEqual(rows[5]["depends_on"], "/operations/0")

    def test_duplicate_ids_context_and_related_check_validation(self):
        raw = recipe(add(1), add(1))
        raw["checks"] = [{"id": "same", "type": "gap", "expected_cm": 1, "anchor": "part-1", "other": "part-1"},
                         {"id": "same", "type": "clear_volume", "min_cm": [0, 0, 0], "max_cm": [1, 1, 1]}]
        self.assertEqual([row["pointer"] for row in diagnose("compose", raw)], [
            "/operations/1/id", "/checks/0/other", "/checks/1/id",
        ])
        edit = recipe({"op": "place_assembly", "id": "copy", "assembly": "a", "at_cm": [0, 0, 0]})
        self.assertEqual([row["code"] for row in diagnose("edit", edit)], ["operation_context"])
        legacy = recipe({"op": "update", "id": "old", "fields": {"at_m": [0, 0, 0]}})
        self.assertEqual(diagnose("edit", legacy, project={"instances": [{"id": "old"}]}), [])
        self.assertEqual(diagnose("edit", legacy)[0]["pointer"], "/operations/0/fields/at_m")

    def test_syntax_duplicate_and_request_limits(self):
        samples = [
            ('{\n "x": 4,\n "y": }', "", "json_syntax"),
            ('{"a/~":[{"id": "x", "id": "y"}]}', "/a~1~0/0/id", "duplicate_key"),
            (' ' * (MAX_REQUEST_BYTES + 1), "", "request_limit"),
            ('[' * 70 + '0' + ']' * 70, "/" + "/".join(["0"] * 65), "request_limit"),
        ]
        for sample, ptr, code in samples:
            with self.subTest(code=code, pointer=ptr), patch("sys.stdin", io.StringIO(sample)):
                _, rows = _read(None)
                self.assertEqual((rows[0]["pointer"], rows[0]["code"]), (ptr, code))
                if code == "json_syntax":
                    self.assertEqual((rows[0]["line"], rows[0]["column"]), (3, 7))
        array = {**add(1), "op": "array", "axes": [{"count": 101, "step_cm": [1, 0, 0]}] * 2}
        with patch("pugc_toolkit.recipe_diagnostics.product", side_effect=AssertionError("expanded too soon")):
            rows = diagnose("compose", recipe(array))
        self.assertEqual((rows[0]["code"], rows[0]["pointer"]), ("request_limit", "/operations/0/axes"))

    def test_one_hundred_keep_all_source_addresses(self):
        raw = recipe(*(add(i) for i in range(100)))
        for row in raw["operations"]:
            row["fields"]["yaw_deq"] = row["fields"].pop("yaw_deg")
        result = diagnose("compose", raw)
        self.assertEqual(len(result), 100)
        self.assertEqual(result[-1]["pointer"], "/operations/99/fields/yaw_deq")

    def test_concise_check_examples_use_execution_parser(self):
        for kind in verify_map.CHECK_FIELDS:
            with self.subTest(kind=kind):
                example = schema_cli.focused("verify", check=kind)["data"]["example"]
                self.assertEqual(verify_map.parse_checks(example["checks"], None), example["checks"])
                self.assertEqual(diagnose("compose", {**recipe(), "checks": example["checks"]}), [])


class RecipeCliTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.work / "base.json"
        self.revision = self.cli("--json", "init", self.base, "--name", "Diagnostics")["data"]["project_sha256"]

    def cli(self, *args, request=None, code=0):
        proc = subprocess.run([sys.executable, "-B", "-S", "-m", "pugc_toolkit", *map(str, args)],
                              input=json.dumps(request), text=True, capture_output=True, timeout=30, cwd=ROOT)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def fixture(self):
        correct = recipe(*(add(i) for i in range(12)))
        correct["base_sha256"] = self.revision
        broken = deepcopy(correct)
        for index, key in zip((1, 6, 11), ("yaw", "postion", "scale3d"), strict=True):
            fields = broken["operations"][index]["fields"]
            fields[key] = fields.pop("yaw_deg")
        return correct, broken

    def test_compose_first_attempt_and_corrected_candidate(self):
        correct, broken = self.fixture()
        published = self.work / "baseline.pugc"
        repaired = self.work / "repaired.pugc"
        base = self.base.read_bytes()
        self.cli("--json", "compose", self.base, "-", "--out", published, request=correct)
        before = set(self.work.iterdir())
        result = self.cli("--agent", "compose", self.base, "-", "--out", repaired,
                          "--meshes", self.work / "missing.zip", request=broken, code=1)
        self.assertEqual([row["pointer"] for row in result["diagnostics"]], [
            "/operations/1/fields/yaw", "/operations/6/fields/postion", "/operations/11/fields/scale3d",
        ])
        self.assertIn("add", result["diagnostics"][1]["expected"])
        self.assertEqual(set(self.work.iterdir()), before)
        original_error = self.cli("--json", "compose", self.base, "-", request=broken, code=1)
        self.assertEqual(len(original_error["diagnostics"]), 1)
        self.assertNotIn("pointer", original_error["diagnostics"][0])
        for index, key in zip((1, 6, 11), ("yaw", "postion", "scale3d"), strict=True):
            fields = broken["operations"][index]["fields"]
            fields["yaw_deg"] = fields.pop(key)
        self.cli("--agent", "compose", self.base, "-", "--out", repaired, request=broken)
        self.assertEqual(published.read_bytes(), repaired.read_bytes())
        self.assertEqual(published.with_suffix(".pugc.json").read_bytes(), repaired.with_suffix(".pugc.json").read_bytes())
        self.assertEqual(self.base.read_bytes(), base)

    def test_edit_dry_run_and_mismatched_revision(self):
        _, broken = self.fixture()
        before = self.base.read_bytes()
        result = self.cli("--agent", "edit", self.base, "-", "--dry-run", request=broken, code=1)
        self.assertEqual(len(result["diagnostics"]), 3)
        broken["base_sha256"] = "0" * 64
        for command, flags in (("edit", ["--dry-run"]), ("compose", [])):
            result = self.cli("--agent", command, self.base, "-", *flags, request=broken, code=5)
            self.assertEqual([(row["code"], row["pointer"]) for row in result["diagnostics"]],
                             [("revision_conflict", "/base_sha256")])
        broken["base_sha256"] = "wrong"
        result = self.cli("--agent", "edit", self.base, "-", "--dry-run", request=broken, code=1)
        self.assertEqual(result["diagnostics"][0]["pointer"], "/base_sha256")
        self.assertEqual(self.base.read_bytes(), before)

    def test_focused_schema_examples_and_report_paging(self):
        for kind in ("add", "array", "place_assembly"):
            with self.subTest(kind=kind):
                example = self.cli("--agent", "schema", "compose", "--op", kind)["data"]["example"]
                example["base_sha256"] = self.revision
                self.cli("--agent", "compose", self.base, "-", request=example)

        broken = recipe(*(add(i) for i in range(100)))
        broken["base_sha256"] = self.revision
        for operation in broken["operations"]:
            operation["fields"]["yaw_deq"] = operation["fields"].pop("yaw_deg")
        full = self.work / "diagnostics.json"
        out = self.work / "bad.pugc"
        result = self.cli("--agent", "--full-report", full, "compose", self.base, "-", "--out", out,
                          request=broken, code=1)
        self.assertEqual(result["data"]["diagnostics_count"], 100)
        self.assertEqual([row["pointer"] for row in result["diagnostics"]],
                         [f"/operations/{i}/fields/yaw_deq" for i in range(3)])
        self.assertFalse(out.exists())
        report = self.cli("--agent", "report", full, "--field", "diagnostics", "--offset", "99", "--limit", "1")
        self.assertEqual(report["data"]["rows"][0]["pointer"], "/operations/99/fields/yaw_deq")
