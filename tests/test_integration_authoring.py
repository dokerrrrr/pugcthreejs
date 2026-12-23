"""Cross-feature checks against the public static-authoring CLI."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes

ROOT = Path(__file__).resolve().parents[1]


class AuthoringIntegration(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.cli("init", "base.json", "--name", "Integration")["data"]["project_sha256"]
        self.meshes = self.work / "parts.zip"
        write_meshes(self.meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})

    def cli(self, *args, data=None, code=0, mode="--json"):
        response = subprocess.run(
            [sys.executable, "-B", "-m", "pugc_toolkit", mode, *map(str, args)],
            cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT)},
            text=True, input=json.dumps(data), capture_output=True, timeout=60,
        )
        self.assertEqual(response.returncode, code, (args, response.stdout, response.stderr))
        result = json.loads(response.stdout)
        self.assertEqual(result["exit_code"], code)
        return result

    def file(self, name):
        return json.loads((self.work / name).read_bytes())

    def put(self, name, obj):
        (self.work / name).write_text(json.dumps(obj), encoding="utf-8")

    @staticmethod
    def add(key, xyz):
        return {"op": "add", "id": key, "fields": {
            "objectId": 12005, "assembly": "Fixture", "at_cm": xyz}}

    def test_palette_template_gallery_dry_run_and_native_release(self):
        source = self.cli("init", "source.json", "--name", "Template")["data"]["project_sha256"]
        self.cli("edit", "source.json", "-", data={
            "schema": 1, "base_sha256": source, "operations": [self.add("post", [0, 0, 0])]})
        self.cli("inspect", "source.json", "--ids", "post", "--save-selection", "selection.json")
        self.cli("inspect", "source.json", "--selection-file", "selection.json",
                 "--save-assembly", "template.json", "--name", "bay", "--origin-cm", 0, 0, 0, "--yaw-deg", 0)
        self.cli("palette", "-", "--out", "palette.json", "--meshes", self.meshes, data={
            "schema": 1, "roles": [{"id": "post", "query": "column"}]})
        digest = sha256((self.work / "palette.json").read_bytes()).hexdigest()
        invalid = self.cli("compose", "base.json", "-", "--palette", "palette.json", "--meshes", "absent.zip",
                           "--out", "must-not-exist.pugc", code=1, data={
                               "schema": 1, "base_sha256": self.base, "palette_sha256": digest,
                               "operations": [{"op": "add", "id": "bad", "fields": {
                                   "fit_ref": "post/0", "assembly": "Fixture", "at_cm": "not coordinates"}}]})
        self.assertEqual((invalid["diagnostics"][0]["code"], invalid["diagnostics"][0]["pointer"]),
                         ("invalid_value", "/operations/0/fields/at_cm"))
        self.assertFalse((self.work / "must-not-exist.pugc").exists())
        self.cli("compose", "base.json", "-", "--include-assembly", "template.json", "--palette", "palette.json",
                 "--meshes", self.meshes, "--save-candidate", "candidate", mode="--agent", data={
                     "schema": 1, "base_sha256": self.base, "palette_sha256": digest, "operations": [
                         {"op": "place_assembly", "id": "north", "assembly": "bay", "at_cm": [1000, 0, 0]},
                         {"op": "add", "id": "chosen", "fields": {
                             "fit_ref": "post/0", "assembly": "Fixture", "at_cm": [0, 0, 0]}},
                         {"op": "transform_set", "select": {"ids": ["chosen"]}, "expect_count": 1,
                          "translate_cm": [100, 0, 0]},
                     ]})
        manifest = self.file("candidate/candidate.json")
        self.assertIn("bay", manifest["assembly_provenance"])
        recipe = self.file("candidate/recipe.json")
        self.assertNotIn("palette_sha256", recipe)
        self.assertNotIn("fit_ref", recipe["operations"][1]["fields"])
        report = self.file("candidate/report.json")["response"]["data"]
        self.assertEqual(report["palette"]["palette_sha256"], digest)
        self.assertEqual(report["selections"][0]["matched"], 1)
        for file in ("source.json", "template.json", "palette.json"):
            (self.work / file).unlink()
        for key, position in (("A", 300), ("B", 400)):
            self.put(key + ".json", {"schema": 1, "append": [self.add("motif", [position, 0, 0])]})
        self.put("options.json", {"schema": 1, "auto_camera": True, "protect": ["north/post"], "variants": [
            {"id": key, "patch": key+".json", "intent": "Static copy "+key} for key in ("A", "B")]})
        result = self.cli("explore", "candidate", "options.json", "--dir", "gallery",
                          "--camera-meshes", self.meshes)["data"]
        self.assertEqual([row["state"] for row in result["variants"]], ["accepted", "accepted"])
        self.assertEqual(result["framing_coverage"], "complete")
        selected = self.file("gallery/A/candidate.json")
        self.assertEqual(selected["assembly_provenance"], manifest["assembly_provenance"])
        context = self.cli("resume", "gallery/A")["data"]
        self.assertEqual((context["variant"], context["protected_count"], context["camera_count"]), ("A", 1, 1))
        patch = {"schema": 1, "replace": [{
            "assembly": "bay", "part": "post", "field": "at_cm",
            "expect": [0.0, 0.0, 0.0], "value": [0, 0, 10]}]}
        forbidden = self.cli("revise", "gallery/A", "-", "--dry-run", data=patch, code=5)
        self.assertEqual(forbidden["diagnostics"][0]["code"], "revision_protected_changed")
        release = self.cli("publish", "gallery/A", "--out", "final.pugc")["data"]
        self.assertEqual(release["client_status"], "awaiting_pubg_pc")
        for name in ("map.pugc", "map.pugc.json"):
            self.assertEqual((self.work / name.replace("map", "final", 1)).read_bytes(),
                             (self.work / "gallery/A" / name).read_bytes())

    def test_local_attachment_without_checks_keeps_native_mesh_dependency(self):
        recipe = {"schema": 1, "base_sha256": self.base, "assemblies": {"kit": [
            {"id": "post", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}},
            {"id": "cap", "fields": {"objectId": 12005, "scale": [1, 1, .25]},
             "attach": {"to": {"id": "post", "face": "+Z"}, "from": {"face": "-Z"}}},
        ]}, "operations": [
            {"op": "place_assembly", "id": "pair", "assembly": "kit", "at_cm": [1000, 0, 0]}]}
        saved = self.cli("compose", "base.json", "-", "--meshes", self.meshes, "--save-candidate", "candidate",
                         data=recipe)["data"]
        self.assertEqual(self.file("candidate/candidate.json")["resources"]["meshes"]["sha256"],
                         sha256(self.meshes.read_bytes()).hexdigest())
        release = self.cli("publish", "candidate", "--out", "joint.pugc")["data"]
        self.assertEqual(release["pugc_sha256"], saved["pugc_sha256"])
        self.assertEqual((self.work / "joint.pugc.json").read_bytes(),
                         (self.work / "candidate/map.pugc.json").read_bytes())

    def test_named_definition_on_repeated_variants_reports_correct_slots(self):
        parts = [{"id": "post", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}}]
        repeat = {"op": "repeat", "id": "row", "assembly": "a", "variants": ["a", "b"], "skip": [2],
                  "path": {"points_cm": [[0, 0, 0], [2400, 0, 0]], "step_cm": 600}}
        recipe = {"schema": 1, "base_sha256": self.base, "operations": [repeat],
                  "assemblies": {"a": parts, "b": parts}}
        self.cli("compose", "base.json", "-", "--save-candidate", "repeated", data=recipe)
        patch = {"schema": 1, "replace": [{"assembly": "a", "part": "post", "field": "at_cm",
                                          "expect": [0, 0, 0], "value": [0, 0, 20]}]}
        preview = self.cli("revise", "repeated", "-", "--dry-run", data=patch)["data"]["revision"]
        self.assertEqual(preview["definition_impact"][0]["targets"], ["row-0/post", "row-4/post"])
        self.assertEqual([p["id"] for p in preview["placements"]], ["row-0/post", "row-4/post"])
        self.cli("revise", "repeated", "-", "--save-candidate", "local", data={"schema": 1, "append": [
            {"op": "update", "id": "row-4/post", "fields": {"at_cm": [2400, 0, 30]}}]})
        conflict = self.cli("revise", "local", "-", "--dry-run", data=patch, code=5)
        self.assertEqual(conflict["data"]["definition_impact"][0]["shadowed"], ["row-4/post"])

    def test_revision_can_pin_new_dependency_but_never_swap_existing_pin(self):
        self.cli("compose", "base.json", "-", "--save-candidate", "parent", data={
            "schema": 1, "base_sha256": self.base, "operations": [self.add("pillar", [1000, 0, 0])]})
        simple = {"schema": 1, "append": [self.add("second", [2000, 0, 0])]}
        unused = self.cli("revise", "parent", "-", "--meshes", self.meshes, "--save-candidate", "unused",
                          code=64, data=simple)
        self.assertEqual(unused["diagnostics"][0]["code"], "unused_candidate_resource")
        self.assertFalse((self.work / "unused").exists())
        patch = {"schema": 1, "append": [{
            "op": "attach", "id": "cap", "to": {"id": "pillar", "face": "+Z"}, "from": {"face": "-Z"},
            "fields": {"objectId": 12005, "assembly": "Fixture", "scale": [1, 1, .25]}},
        ]}
        self.cli("revise", "parent", "-", "--meshes", self.meshes, "--dry-run", data=patch)
        result = self.cli("revise", "parent", "-", "--meshes", self.meshes, "--save-candidate", "child",
                          data=patch)["data"]
        self.assertEqual(self.file("child/candidate.json")["resources"]["meshes"]["sha256"],
                         sha256(self.meshes.read_bytes()).hexdigest())
        self.assertIsNone(self.file("parent/candidate.json")["resources"]["meshes"])
        wrong = self.work / "wrong.zip"
        write_meshes(wrong, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 3))})
        detached = self.cli("revise", "child", "-", "--meshes", wrong, "--save-candidate", "wrong",
                            code=5, data=simple)
        self.assertEqual(detached["diagnostics"][0]["code"], "candidate_resource_changed")
        self.assertFalse((self.work / "wrong").exists())
        release = self.cli("publish", "child", "--out", "child.pugc")["data"]
        self.assertEqual(release["pugc_sha256"], result["pugc_sha256"])


if __name__ == "__main__":
    unittest.main()
