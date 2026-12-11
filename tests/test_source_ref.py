"""Map saved observation references back to the original imported record."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes, write_request

ROOT = Path(__file__).resolve().parents[1]


class SourceReferenceTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.cli("init", "draft.json", "--name", "Pick")
        for name, y in (("rear", 50900), ("front", 51100), ("objects[1]", 51300)):
            self.cli("place", "draft.json", name, 12005, "--at-cm", 50000, y, 1200, "--assembly", "Posts")
        self.digest = self.cli("build", "draft.json", "named.pugc")["data"]["pugc_sha256"]
        shutil.copyfile(self.work / "named.pugc", self.work / "bare.pugc")
        self.ref = {"pugc_sha256": self.digest, "record_index": 1}
        write_request(self.work / "ref.json", self.ref)

    def cli(self, *args, request=None, code=0, reason=None, base=True):
        command = [sys.executable, *(["-S"] if base else []), "-B", "-m", "pugc_toolkit", "--json"]
        result = subprocess.run([*command, *map(str, args)], cwd=self.work, input=json.dumps(request),
                                capture_output=True, text=True, timeout=30,
                                env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        reply = json.loads(result.stdout)
        self.assertEqual(reply["exit_code"], code)
        if reason:
            self.assertEqual(reply["diagnostics"][0]["code"], reason)
            self.assertTrue(reply["diagnostics"][0]["action"])
        return reply

    def resolved(self, name, expected_id, ref="ref.json"):
        result = self.cli("inspect", name, "--source-ref", ref)["data"]
        self.assertEqual(result["matches"], 1)
        self.assertEqual(result["project_sha256"], sha256((self.work / name).read_bytes()).hexdigest())
        hit, = result["placements"]
        self.assertEqual(hit["id"], expected_id)
        self.assertEqual(hit["spawnTransform"]["translation"], dict(x=50000, y=51100, z=1200))

    def test_verify_import_and_inspect_with_and_without_receipt(self):
        write_meshes(self.work / "parts.zip", {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
        checks = {"schema": 1, "checks": [{"id": "front", "type": "clear_volume",
                                          "min_cm": [49990, 51090, 1250], "max_cm": [50010, 51110, 1350]}]}
        for map_name, observed_id, editable_id in (("named", "front", "front"),
                                                    ("bare", "objects[1]", "import-0001")):
            with self.subTest(map=map_name):
                source = f"{map_name}.pugc"
                obstacle, = self.cli("verify", source, "-", "--meshes", "parts.zip", request=checks,
                                     code=2, base=False)["data"]["checks"][0]["obstacles"]
                self.assertEqual(obstacle["instance_id"], observed_id)
                self.assertEqual(obstacle["source_ref"], self.ref)
                project = f"{map_name}.json"
                self.cli("import", source, project)
                self.resolved(project, editable_id)
        self.assertEqual(self.cli("inspect", "named.json", "--id", "objects[1]")["data"]["placements"][0]
                         ["spawnTransform"]["translation"]["y"], 51300)

    def test_reordered_and_deleted_records_in_current_and_old_projects(self):
        for filename, expected in (("named.pugc", "front"), ("bare.pugc", "import-0001")):
            self.cli("import", filename, "imported.json")
            imported = json.loads((self.work / "imported.json").read_bytes())
            for legacy in (False, True):
                with self.subTest(filename=filename, legacy=legacy):
                    project = json.loads(json.dumps(imported))
                    if legacy:
                        project["import_source"].pop("pugc_sha256")
                        for row in project["instances"]:
                            row.pop("source_record_index")
                    project["instances"].reverse()
                    write_request(self.work / "reordered.json", project)
                    self.resolved("reordered.json", expected)
                    project["instances"] = [row for row in project["instances"] if row["id"] != expected]
                    write_request(self.work / "deleted.json", project)
                    self.cli("inspect", "deleted.json", "--source-ref", "ref.json",
                             code=2, reason="source_ref_not_found")

    def test_wrong_source_and_unavailable_old_provenance(self):
        self.cli("import", "bare.pugc", "editable.json")
        write_request(self.work / "foreign.json", {**self.ref, "pugc_sha256": "f" * 64})
        self.cli("inspect", "editable.json", "--source-ref", "foreign.json", code=2, reason="source_ref_map_mismatch")
        (self.work / "bare.pugc").unlink()
        self.resolved("editable.json", "import-0001")
        project_path = self.work / "editable.json"
        project = json.loads(project_path.read_bytes())
        project["import_source"].pop("pugc_sha256")
        for row in project["instances"]:
            row.pop("source_record_index")
        write_request(project_path, project)
        self.cli("inspect", "editable.json", "--source-ref", "ref.json", code=4, reason="source_ref_unconfirmed")
