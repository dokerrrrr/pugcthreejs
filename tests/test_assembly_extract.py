"""Public CLI coverage for portable exact native assembly extraction."""
from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
import json
from math import sqrt
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.assembly_extract import selection_sha256
from pugc_toolkit.candidate import load_candidate
from pugc_toolkit.ugc_project import raw_with_receipt

ROOT = Path(__file__).resolve().parents[1]


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.revision = self.cmd("init", "base.json", "--name", "Gate")["data"]["project_sha256"]
        self.clean = self.cmd("init", "clean.json", "--name", "Target")["data"]["project_sha256"]
        self.meshes = self.work / "parts.zip"
        write_meshes(self.meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})

    def cmd(self, *args, data=None, code=0):
        p = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", "--agent", *map(str, args)],
                           cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT)}, input=json.dumps(data),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def fixture(self, *, tilted=False, no_receipt=False):
        ids = ["gate-a", "gate-b"] if not tilted else ["north/post-a%2F", "gate-b"]
        operations = []
        for i, (key, x) in enumerate(zip(ids, (50000, 50700), strict=True)):
            fields = {"objectId": 12005, "assembly": "Gate", "at_cm": [x, 51000, 1200], "role": "Post"}
            if tilted and i == 0:
                fields.update(rotation_xyzw=[-sqrt(.5), 0, 0, -sqrt(.5)], scale=[1.2, .7, 1.5])
            operations.append({"op": "add", "id": key, "fields": fields})
        self.cmd("compose", "base.json", "-", "--out", "empty.pugc",
                 data={"schema": 1, "base_sha256": self.revision, "operations": operations})
        options = ["--ignore-receipt"] if no_receipt else []
        imported = self.cmd("import", "empty.pugc", "gate.json", *options)
        return imported["data"]["project_sha256"]

    def template(self, *more, yaw=0, code=0, source="gate.json", output="bay.json"):
        return self.cmd("inspect", source, *more, "--save-assembly", output, "--name", "bay",
                        "--origin-cm", 50350, 51000, 1200, "--yaw-deg", yaw, code=code)

    def copy(self, *, at=(52000, 52000, 1200), yaw=90, base=None):
        return {"schema": 1, "base_sha256": base or self.clean, "operations": [
            {"op": "place_assembly", "id": "north", "assembly": "bay", "at_cm": list(at), "yaw_deg": yaw}]}

    @unittest.skipUnless(find_spec("numpy") and find_spec("PIL"), "Install geometry for mesh-gap verification.")
    def test_imported_gate_yaw_90_and_untouched_original_records(self):
        self.fixture()
        source = self.work / "gate.json"
        project = json.loads(source.read_bytes())
        project["game"]["unknown_mode_data"] = {"opaque": True}
        project["instances"][0]["game_original"]["unknown_original"] = {"untouched": [1, 2, 3]}
        source.write_text(json.dumps(project), encoding="utf-8")
        base = sha256(source.read_bytes()).hexdigest()
        summary = self.template("--assembly", "Gate", "--meshes", self.meshes)["data"]
        self.assertEqual((summary["parts"], summary["bounds_method"], summary["size_cm"]),
                         (2, "mesh_aabb", [800, 100, 200]))
        template = json.loads((self.work / "bay.json").read_bytes())
        self.assertEqual([part["fields"]["at_cm"][0] for part in template["assemblies"]["bay"]], [-350, 350])
        self.assertEqual([part["fields"]["role"] for part in template["assemblies"]["bay"]], ["Post", "Post"])
        for unsupported in ("game_original", "unknown_original", "unknown_mode_data", str(self.work)):
            self.assertNotIn(unsupported, (self.work / "bay.json").read_text())

        source_before = source.read_bytes()
        request = self.copy(base=base)
        request["checks"] = [{"id": "north-gap", "type": "gap", "axis": "+Y", "anchor": "north/gate-a",
                              "other": "north/gate-b", "expected_cm": 600, "tolerance_cm": .000001}]
        result = self.cmd("compose", source, "-", "--include-assembly", "bay.json", "--meshes", self.meshes,
                          "--out", "copies.pugc", data=request)
        self.assertEqual(result["data"]["checks"][0]["gap_cm"], 600)
        manual = {**request, "assemblies": {"bay": [
            {"id": key, "fields": {"objectId": 12005, "at_cm": [x, 0, 0], "role": "Post"}}
            for key, x in (("gate-a", -350), ("gate-b", 350))]}}
        self.cmd("compose", source, "-", "--meshes", self.meshes, "--out", "manual.pugc", data=manual)
        raw, receipt = raw_with_receipt(self.work / "copies.pugc")
        raw_manual, _ = raw_with_receipt(self.work / "manual.pugc")
        self.assertEqual(raw, raw_manual)
        rows = dict(zip((row["id"] for row in receipt["instances"]), raw["objects"], strict=True))
        self.assertEqual(rows["north/gate-a"]["spawnTransform"]["translation"], {"x": 52000, "y": 51650, "z": 1200})
        self.assertEqual(rows["north/gate-b"]["spawnTransform"]["translation"], {"x": 52000, "y": 52350, "z": 1200})
        self.assertEqual(rows["gate-a"]["unknown_original"], {"untouched": [1, 2, 3]})
        self.assertNotIn("unknown_original", rows["north/gate-a"])
        self.assertEqual(raw["unknown_mode_data"], {"opaque": True})
        self.assertEqual(source.read_bytes(), source_before)

    def test_nonzero_frame_tilt_escaped_id_and_transport_without_source(self):
        source_revision = self.fixture(tilted=True)
        source = self.work / "gate.json"
        source_project = json.loads(source.read_bytes())
        old = source_project["instances"]
        # Representative #21 confirmed selection JSON, intentionally reverse the displayed order.
        rows = [{key: row[key] for key in ("id", "objectId", "spawnTransform")} for row in reversed(old)]
        selection = {"schema": 1, "project_sha256": source_revision, "selection_sha256": selection_sha256(rows),
                     "ids": [row["id"] for row in rows], "count": len(rows), "state": rows}
        (self.work / "selection.json").write_text(json.dumps(selection), encoding="utf8")
        self.template("--selection-file", "selection.json", yaw=37)
        template = json.loads((self.work / "bay.json").read_bytes())
        mapping = template["provenance"]["part_ids"]
        self.assertEqual([row["source_id"] for row in mapping], ["north/post-a%2F", "gate-b"])
        self.assertEqual(mapping[0]["part_id"], "north%2Fpost-a%252F")
        source.unlink()
        (self.work / "empty.pugc").unlink()
        (self.work / "empty.pugc.json").unlink()
        request = self.copy(at=(50350, 51000, 1200), yaw=37)
        self.cmd("compose", "clean.json", "-", "--include-assembly", "bay.json", "--save-candidate", "copy",
                 data=request)
        snapshot = load_candidate(self.work / "copy")
        raw, receipt = raw_with_receipt(snapshot.file("map.pugc"))
        for i, (row, new) in enumerate(zip(old, raw["objects"], strict=True)):
            self.assertEqual(receipt["instances"][i]["id"], f"north/{mapping[i]['part_id']}")
            target, result = row["spawnTransform"], new["spawnTransform"]
            for k in "xyz":
                self.assertAlmostEqual(target["translation"][k], result["translation"][k], places=9)
            self.assertEqual(target["scale3D"], result["scale3D"])
            a, b = [[t["rotation"][k] for k in "xyzw"] for t in (target, result)]
            self.assertLess(min(sum((x - sign * y) ** 2 for x, y in zip(a, b, strict=True))
                                for sign in (-1, 1)), 1e-24)
        self.assertEqual(snapshot.manifest["assembly_provenance"]["bay"]["frame"]["yaw_deg"], 37)
        # Child compilation needs neither the original source file nor the included template.
        (self.work / "bay.json").unlink()
        self.cmd("revise", "copy", "-", "--save-candidate", "child", data={"schema": 1, "append": [
            {"op": "update", "id": "north/gate-b", "fields": {"yaw_deg": 15}}]})
        self.assertEqual(load_candidate(self.work / "child").manifest["assembly_provenance"],
                         snapshot.manifest["assembly_provenance"])

    def test_import_without_receipt_protected_and_template_tamper(self):
        self.fixture(no_receipt=True)
        self.template("--list")
        template_path = self.work / "bay.json"
        original = json.loads(template_path.read_bytes())
        self.assertEqual(len(original["provenance"]["part_ids"]), 2)
        self.assertIn("source_pugc_sha256", original["provenance"])
        update = deepcopy(original)
        update["assemblies"]["bay"][0]["fields"]["at_cm"][1] += 1
        template_path.write_text(json.dumps(update), encoding="utf8")
        result = self.cmd("compose", "clean.json", "-", "--include-assembly", template_path, "--out", "none.pugc",
                          data=self.copy(), code=1)
        self.assertEqual(result["diagnostics"][0]["code"], "assembly_definition_changed")
        self.assertFalse((self.work / "none.pugc").exists())
        template_path.write_text(json.dumps(original), encoding="utf8")
        conflict = self.cmd("compose", "clean.json", "-", "--include-assembly", template_path,
                            data={**self.copy(), "assemblies": original["assemblies"]}, code=1)
        self.assertEqual(conflict["diagnostics"][0]["code"], "assembly_name_conflict")
        restricted = self.cmd("compose", "clean.json", "-", "--include-assembly", template_path,
                              "--allowed-ids", 13001, data=self.copy(), code=1)
        self.assertEqual(restricted["diagnostics"][0]["code"], "assembly_model_not_allowed")
        project = json.loads((self.work / "gate.json").read_bytes())
        project["opaque_instances"] = [project["instances"][0]["id"]]
        (self.work / "gate.json").write_text(json.dumps(project), encoding="utf8")
        error = self.template("--list", output="protected.json", code=1)
        self.assertEqual(error["diagnostics"][0]["code"], "protected_assembly_part")
        self.assertFalse((self.work / "protected.json").exists())

    def test_shared_part_preview_local_override_conflict_and_explicit_exception(self):
        self.fixture()
        self.template("--assembly", "Gate")
        request = self.copy()
        request["operations"].append({"op": "place_assembly", "id": "south", "assembly": "bay",
                                      "at_cm": [56000, 55000, 1200], "yaw_deg": 0})
        self.cmd("compose", "clean.json", "-", "--include-assembly", "bay.json",
                 "--save-candidate", "paired", data=request)
        snapshot = self.work / "paired"
        before = {p.name: p.read_bytes() for p in snapshot.iterdir()}
        patch = {"schema": 1, "replace": [{"assembly": "bay", "part": "gate-a", "field": "at_cm",
                                          "expect": [-350.0, 0.0, 0.0], "value": [-350, 0, 100]}]}
        preview = self.cmd("revise", "paired", "-", "--dry-run", data=patch)
        plan = preview["data"]["revision"]
        self.assertEqual([row["id"] for row in plan["placements"]], ["north/gate-a", "south/gate-a"])
        self.assertEqual(plan["definition_impact"][0]["targets"], ["north/gate-a", "south/gate-a"])
        self.assertEqual({p.name: p.read_bytes() for p in snapshot.iterdir()}, before)
        self.assertFalse(preview["artifacts"])
        self.cmd("revise", "paired", "-", "--save-candidate", "shared", data=patch)
        # A normal native per-copy move leaves the other copy and definition alone.
        self.cmd("revise", "shared", "-", "--save-candidate", "local", data={"schema": 1, "append": [
            {"op": "update", "id": "south/gate-a", "fields": {"at_cm": [55700, 55000, 1320]}}]})
        patch["replace"][0].update(expect=[-350, 0, 100], value=[-350, 0, 200])
        conflict = self.cmd("revise", "local", "-", "--dry-run", data=patch, code=5)
        self.assertEqual(conflict["diagnostics"][0]["code"], "definition_override_conflict")
        self.assertEqual(conflict["data"]["definition_impact"][0]["shadowed"], ["south/gate-a"])
        patch["replace"][0]["allow_shadowed"] = True
        accepted = self.cmd("revise", "local", "-", "--save-candidate", "nonlocal", data=patch)
        self.assertEqual([row["id"] for row in accepted["data"]["revision"]["placements"]], ["north/gate-a"])
        patch["replace"][0]["part"] = "no-such-part"
        missing = self.cmd("revise", "local", "-", "--dry-run", data=patch, code=1)
        self.assertEqual(missing["diagnostics"][0]["pointer"], "/replace/0/part")


if __name__ == "__main__":
    unittest.main()
