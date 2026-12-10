"""Exercise the agent workflow through its public CLI, including the base install."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from pugc_toolkit.ugc_storage import lock_outputs
from test_catalog_assets import native_mesh

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "blender"


class ComposeTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory(prefix="Сборка ")))
        self.project = self.work / "project.json"
        self.output = self.work / "result.pugc"
        revision = self.cli("init", self.project, "--name", "Маршрут")["data"]["project_sha256"]
        self.assertEqual(revision, sha256(self.project.read_bytes()).hexdigest())
        self.array = {"op": "array", "id": "post", "fields": {
            "at_cm": [500, 700, 10], "objectId": 12005, "assembly": "Frame", "role": "support"},
            "axes": [{"count": 2, "step_cm": [0, 300, 5]}, {"count": 3, "step_cm": [-100, 0, 0]}]}
        self.check = {"id": "last-post", "type": "position", "instance": "post-1-2",
                      "expected_cm": [300, 1000, 15], "tolerance_cm": 0}
        self.recipe = {"schema": 1, "base_sha256": revision, "operations": [self.array], "checks": [self.check]}

    def cli(self, *args, request=None, code=0, base=False):
        proc = subprocess.run([sys.executable, *(["-S"] if base else []), "-B", "-m", "pugc_toolkit", "--json",
                               *map(str, args)], input=json.dumps(request), text=True, capture_output=True,
                              cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=30)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["exit_code"], code)
        return result

    def compile(self, *, publish=False, **kwargs):
        return self.cli("compose", self.project, "-", *(["--out", self.output] if publish else []),
                        request=self.recipe, **kwargs)

    def pair(self):
        return self.output.read_bytes(), self.output.with_suffix(".pugc.json").read_bytes()

    def test_preview_publish_and_explicit_edits_are_equivalent(self):
        self.recipe["operations"].extend([
            {"op": "update", "id": "post-0-1", "fields": {"yaw_deg": 90}},
            {"op": "delete", "id": "post-1-0"}])
        base = self.project.read_bytes()
        original_files = set(self.work.iterdir())
        preview = self.compile(base=True)
        self.assertEqual(preview["artifacts"], {})
        self.assertEqual(set(self.work.iterdir()), original_files)
        for _ in range(2):
            published = self.compile(publish=True, base=True)
            self.assertEqual(preview["data"]["pugc_sha256"], published["data"]["pugc_sha256"])
            self.assertEqual(published["data"]["changes"], {"add": 5, "update": 0, "delete": 0})
            self.assertEqual(published["data"]["checks"][0]["status"], "pass")
            self.assertEqual(published["data"]["pugc_sha256"], sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(self.project.read_bytes(), base)
        self.assertEqual(self.cli("verify", self.output, "-", request={"schema": 1, "checks": [self.check]},
                                  base=True)["data"]["checks"], preview["data"]["checks"])
        explicit = [{"op": "add", "id": f"post-{i}-{j}", "fields": {
            **self.array["fields"], "at_cm": [500 - 100 * j, 700 + 300 * i, 10 + 5 * i]}}
                    for i in range(2) for j in range(3)]
        self.cli("edit", self.project, "-", request={"schema": 1, "base_sha256": self.recipe["base_sha256"],
                 "operations": [*explicit, *self.recipe["operations"][1:]]}, base=True)
        self.cli("build", self.project, "explicit.pugc", base=True)
        self.assertEqual(self.pair(), tuple((self.work / name).read_bytes()
                                           for name in ("explicit.pugc", "explicit.pugc.json")))

    def test_failed_or_unavailable_checks_preserve_previous_pair(self):
        self.compile(publish=True)
        previous = self.pair()
        self.check["expected_cm"][2] = 100
        self.recipe["operations"].append({"op": "update", "id": "post-0-0", "fields": {"at_cm": [0, 0, 0]}})
        rejected = self.compile(publish=True, code=2)
        self.assertEqual(rejected["data"]["publication"], "rejected")
        self.assertEqual(rejected["diagnostics"][0]["code"], "position_mismatch")
        self.assertEqual(rejected["data"]["checks"][0]["position_cm"], [300, 1000, 15])
        self.assertNotEqual(rejected["data"]["pugc_sha256"], sha256(previous[0]).hexdigest())
        self.assertEqual(rejected["artifacts"], {})
        self.assertEqual(self.pair(), previous)
        self.recipe["checks"].append({"id": "width", "type": "gap", "anchor": "post-0-0",
                                     "other": "post-0-1", "expected_cm": 40})
        partial = self.compile(publish=True, code=4, base=True)
        self.assertEqual([row["status"] for row in partial["data"]["checks"]], ["fail", "unavailable"])
        self.assertEqual(partial["diagnostics"][-1]["code"], "geometry_dependencies_missing")
        self.assertEqual(self.pair(), previous)
        self.assertFalse(list(self.work.glob(".ugc-transaction-*")))
        self.recipe["checks"] = [{**self.check, "expected_cm": [300, 1000, 15]}]
        self.assertEqual(self.compile(publish=True)["data"]["publication"], "published")
        self.assertNotEqual(self.pair(), previous)

    def test_native_mesh_checks_run_before_publication(self):
        meshes = self.work / "parts.zip"
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", native_mesh((0, 0, 0), (.5, 1, 2)))
        self.recipe["checks"] += [
            {"id": "aisle", "type": "gap", "anchor": "post-0-1", "other": "post-0-0", "expected_cm": 50},
            {"id": "envelope", "type": "bounds", "ids": ["post-0-0", "post-1-2"],
             "expected_cm": [[300, 700, 10], [550, 1100, 215]]}]
        command = ("compose", self.project, "-", "--meshes", meshes, "--out", self.output)
        built = self.cli(*command, request=self.recipe)
        checked = self.cli("verify", self.output, "-", "--meshes", meshes,
                           request={"schema": 1, "checks": self.recipe["checks"]})
        self.assertEqual(built["data"]["checks"], checked["data"]["checks"])
        self.assertTrue(all(row["status"] == "pass" for row in checked["data"]["checks"]))
        meshes.unlink()
        partial = self.cli(*command, request=self.recipe, code=4)
        self.assertEqual([r["status"] for r in partial["data"]["checks"]], ["pass", "unavailable", "unavailable"])
        self.assertEqual(partial["artifacts"], {})

    def test_array_seats_each_native_mesh_at_its_pivot_offset(self):
        meshes = self.work / "parts.zip"
        with ZipFile(meshes, "w") as archive:
            archive.writestr("bp-mesh/12005.bin.gz", native_mesh((0, 0, -.75), (.5, 1, 2)))
        self.array["support"] = "water"
        self.check["expected_cm"][2] = 75
        result = self.cli("compose", self.project, "-", "--meshes", meshes, "--out", self.output, request=self.recipe)
        self.assertEqual(result["data"]["checks"][0]["position_cm"], [300, 1000, 75])
        from pugc_toolkit.pugc_codec import read_game

        self.assertEqual({row["spawnTransform"]["translation"]["z"] for row in read_game(self.output)["objects"]},
                         {75})

    def test_import_corrects_one_record_and_protects_the_source(self):
        for name in ("wrong-tower.pugc", "wrong-tower.pugc.json"):
            shutil.copyfile(FIXTURES / name, self.work / name)
        source = self.work / "wrong-tower.pugc"
        imported = self.cli("import", source, self.project)["data"]
        target = [100800, 1000, 105.0]
        self.recipe = {"schema": 1, "base_sha256": imported["project_sha256"],
                       "operations": [{"op": "update", "id": "tower", "fields": {"at_cm": target}}],
                       "checks": [{"id": "target", "type": "position", "instance": "tower", "expected_cm": target}]}
        result = self.compile(publish=True)
        self.assertEqual(result["data"]["changes"], {"add": 0, "update": 1, "delete": 0})
        self.assertEqual(self.output.read_bytes(), (FIXTURES / "route.pugc").read_bytes())
        with lock_outputs((self.output,)):
            self.assertEqual(self.compile(publish=True, code=5)["diagnostics"][0]["code"], "file_operation_failed")
        self.cli("compose", self.project, "-", "--out", source, request=self.recipe, code=5)
        self.assertEqual(source.read_bytes(), (FIXTURES / source.name).read_bytes())
        self.recipe["base_sha256"] = "0" * 64
        self.assertEqual(self.compile(publish=True, code=5)["diagnostics"][0]["code"], "revision_conflict")

    def test_arrays_fail_as_one_batch_and_identify_the_bad_field(self):
        original = self.project.read_bytes()
        for axes in ([], [{"count": True, "step_cm": [0, 1, 0]}],
                     [{"count": 101, "step_cm": [0, 1, 0]}] * 2, [{"count": 1, "step_cm": [2]}]):
            recipe = {**self.recipe, "operations": [{**self.array, "axes": axes}]}
            diag = self.cli("compose", self.project, "-", request=recipe, code=1)["diagnostics"][0]
            self.assertTrue(diag["field"].startswith("operations[0].axes"))
        operations = [self.array, self.array]
        request = {"schema": 1, "base_sha256": self.recipe["base_sha256"], "operations": operations}
        result = self.cli("edit", self.project, "-", request=request, code=1)
        self.assertEqual(result["diagnostics"][0]["instance_id"], "post-0-0")
        self.assertEqual(self.project.read_bytes(), original)

    def test_inspect_pages_and_schema_discovery(self):
        edit = {key: value for key, value in self.recipe.items() if key != "checks"}
        self.cli("edit", self.project, "-", request=edit)
        page = self.cli("inspect", self.project, "--list", "--limit", "4")["data"]
        self.assertEqual(page["matches"], 6)
        self.assertEqual(page["next_offset"], 4)
        tail = self.cli("inspect", self.project, "--list", "--offset", page["next_offset"])["data"]
        self.assertIsNone(tail["next_offset"])
        self.assertEqual([p["id"] for p in tail["placements"]], ["post-1-1", "post-1-2"])
        self.assertEqual(tail["placements"][0]["role"], "support")
        self.assertEqual(self.cli("inspect", self.project)["data"]["placements"], [])
        topics = self.cli("capabilities")["data"]["schema_topics"]
        self.assertIn("compose", topics)
        for topic in topics:
            schema = self.cli("schema", topic, base=True)["data"]
            refs = set(re.findall(r'"#/\$defs/([^"]+)"', json.dumps(schema)))
            self.assertEqual(refs, set(schema["$defs"]))
