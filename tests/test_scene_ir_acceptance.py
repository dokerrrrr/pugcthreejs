"""Public-CLI black-box acceptance tests for the scene-IR contract."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SceneIRAcceptance(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.cli("init", "base.json", "--name", "Gallery")
        self.cli("place", "base.json", "gallery/2/right", 12005, "--at-cm", 12000, 13000, 1400,
                 "--assembly", "Gallery")

    def cli(self, *args, code=0):
        command = [sys.executable, "-B", "-m", "pugc_toolkit", "--json", *map(str, args)]
        p = subprocess.run(command, cwd=self.work, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(p.returncode, code, (args, p.stdout, p.stderr))
        data = json.loads(p.stdout)
        self.assertEqual(data["exit_code"], code, data)
        return data

    def read_scene(self, base="base.json", scene="scene.json"):
        self.cli("scene-ir", "read", base, "--out", scene)
        return json.loads((self.work / scene).read_bytes())

    def lower(self, scene, changes, base="base.json", scene_file="scene.json", out="result.json", patchfile="patch.json", code=0):
        patch = {"schema": "pugc-scene-patch/1", "base_sha256": scene["project_sha256"],
                 "coordinate_space": "game-xyz-cm", "changes": changes}
        (self.work / patchfile).write_text(json.dumps(patch), encoding="utf-8")
        return self.cli("scene-ir", "lower", base, scene_file, patchfile, "--out", out, code=code)

    def project_value(self, path, value):
        path.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")

    def test_noop_is_byte_equal_and_single_coordinate_preserves_nested_unknowns(self):
        base = self.work / "base.json"
        project = json.loads(base.read_bytes())
        nested = {"unknown": {"list": [1, {"deep": ["a", True, None]}]}}
        project["game"]["unknown_game"] = [{str(i): copy.deepcopy(nested)} for i in range(44)]
        row = project["instances"][0]
        row["spawnTransform"]["translation"]["mystery"] = copy.deepcopy(nested)
        row["spawnTransform"]["rotation"]["opaqueRotation"] = copy.deepcopy(nested)
        row["spawnTransform"]["scale3D"]["opaqueScale"] = copy.deepcopy(nested)
        self.project_value(base, project)
        scene = self.read_scene()
        self.assertEqual(scene["schema"], "pugc-scene/1")
        self.assertEqual(scene["coordinate_space"], "game-xyz-cm")
        self.assertIsNone(scene["placements"][0]["source_ref"])
        self.lower(scene, [])
        self.assertEqual((self.work / "result.json").read_bytes(), base.read_bytes())
        before = json.loads(base.read_bytes())
        pos = scene["placements"][0]["at_cm"]
        newpos = [pos[0] + 25, pos[1], pos[2]]
        self.lower(scene, [{"key": scene["placements"][0]["key"], "set": {"at_cm": newpos}}])
        self.cli("game-json", "result.json", "raw.json")
        after = json.loads((self.work / "raw.json").read_bytes())
        self.cli("game-json", "base.json", "before.json")
        expected = json.loads((self.work / "before.json").read_bytes())
        expected["objects"][0]["spawnTransform"]["translation"]["x"] = newpos[0]
        self.assertEqual(after, expected)
        before["instances"][0]["spawnTransform"]["translation"]["x"] = newpos[0]
        self.assertEqual(before, json.loads((self.work / "result.json").read_bytes()))

    def test_duplicate_patch_targets_and_unknown_key_rejected(self):
        scene = self.read_scene()
        item = scene["placements"][0]
        change = {"key": item["key"], "set": {"at_cm": item["at_cm"]}}
        self.lower(scene, [change, change], code=1)
        self.lower(scene, [{"key": "missing", "set": {"at_cm": [1, 2, 3]}}], code=1)

    def test_stale_base_units_and_modified_snapshot_rejected(self):
        scene = self.read_scene()
        bad = copy.deepcopy(scene)
        bad["project_sha256"] = "0" * 64
        (self.work / "scene.json").write_text(json.dumps(bad))
        self.lower(scene, [], code=5)
        # Recreate exact snapshot then mutate its coordinate unit.
        self.read_scene()
        bad = json.loads((self.work / "scene.json").read_bytes())
        bad["coordinate_space"] = "meters"
        (self.work / "scene.json").write_text(json.dumps(bad))
        self.lower(scene, [], code=1)
        self.read_scene()
        self.lower({**scene, "project_sha256": "f" * 64}, [], code=5)

    def test_imported_same_id_rows_require_matching_source_reference(self):
        self.cli("place", "base.json", "gallery/2/left", 12005, "--at-cm", 12000, 13000, 1400,
                 "--assembly", "Gallery")
        self.cli("build", "base.json", "gallery.pugc")
        self.cli("import", "gallery.pugc", "imported.json", "--ignore-receipt")
        scene = self.read_scene("imported.json", "imported-scene.json")
        item = scene["placements"][0]
        self.assertEqual(item["key"], "import-0000")
        self.assertEqual(item["asset_ref"], scene["placements"][1]["asset_ref"])
        self.assertNotEqual(item["source_ref"], scene["placements"][1]["source_ref"])
        change = {"key": item["key"], "set": {"at_cm": item["at_cm"]}}
        # Imported change must include the exact source_ref, not just the reusable ID.
        self.lower(scene, [change], base="imported.json", scene_file="imported-scene.json", out="bad.json", patchfile="bad-patch.json", code=5)
        change["source_ref"] = {**item["source_ref"], "record_index": item["source_ref"]["record_index"] + 1}
        self.lower(scene, [change], base="imported.json", scene_file="imported-scene.json", out="bad.json", patchfile="bad-patch.json", code=5)
        change["source_ref"] = item["source_ref"]
        self.lower(scene, [change], base="imported.json", scene_file="imported-scene.json", out="good.json", patchfile="good-patch.json")

    def test_protected_placement_is_read_only(self):
        path = self.work / "base.json"
        project = json.loads(path.read_bytes())
        project["opaque_instances"] = [project["instances"][0]["id"]]
        self.project_value(path, project)
        scene = self.read_scene()
        item = scene["placements"][0]
        self.assertIsNotNone(item["readonly_reason"])
        self.lower(scene, [{"key": item["key"], "set": {"at_cm": [1, 2, 3]}}], code=1)

    def test_profile_budget_is_rechecked_after_lowering(self):
        path = self.work / "base.json"
        project = json.loads(path.read_bytes())
        source = project["instances"][0]
        # Keep each row a valid profile-weight-1 static Prop, while exceeding
        # the default profile's 3000-entry cap by one.
        rows = []
        for i in range(3001):
            row = copy.deepcopy(source)
            row["id"] = f"budget-{i}"
            row["spawnTransform"]["translation"]["x"] += i * 100
            rows.append(row)
        project["instances"] = rows
        self.project_value(path, project)
        scene = self.read_scene()
        self.lower(scene, [], code=1)


if __name__ == "__main__":
    unittest.main()
