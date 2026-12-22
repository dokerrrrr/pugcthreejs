"""CLI acceptance for compose candidate capture, integrity, and guarded derive."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.candidate import load_candidate

ROOT = Path(__file__).resolve().parents[1]


def add(key, at=(0, 0, 0)):
    return {"op": "add", "id": key, "fields": {"objectId": 12005, "at_cm": list(at), "assembly": "Gate"}}


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.folder / "base.json"
        self.base_hash = self.cmd("init", self.base, "--name", "Candidate")["data"]["project_sha256"]

    def cmd(self, *args, data=None, code=0, mode="--agent"):
        proc = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", mode, *map(str, args)],
                              input=json.dumps(data), text=True, capture_output=True, timeout=60, cwd=self.folder,
                              env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def recipe(self, *, with_check=True):
        recipe = {"schema": 1, "base_sha256": self.base_hash, "operations": [add("a"), add("b", [200, 0, 0])]}
        if with_check:
            recipe["checks"] = [{"id": "position", "type": "position", "instance": "b",
                                 "expected_cm": [300, 0, 0], "tolerance_cm": 0}]
        return recipe

    def snapshot(self, path, recipe=None, **flags):
        if recipe is None:
            recipe = self.recipe()
        return self.cmd("compose", self.base, "-", "--save-candidate", self.folder / path, data=recipe, **flags)

    def revise(self, source, target, patch, **flags):
        return self.cmd("revise", self.folder / source, "-", "--save-candidate", self.folder / target,
                        data=patch, **flags)

    def test_rejected_parent_saved_revised_by_one_append(self):
        rejected = self.snapshot("a", code=2)
        source = self.folder / "a"
        current = load_candidate(source)
        before = {item.name: item.read_bytes() for item in source.iterdir()}
        self.assertEqual(rejected["data"]["candidate_sha256"], current.manifest["candidate_sha256"])
        self.assertEqual(rejected["data"]["publication"], "rejected")
        self.assertEqual(current.manifest["result"]["exit_code"], 2)
        self.assertEqual(current.report["data"]["checks"][0]["status"], "fail")
        summary = self.cmd("resume", source)["data"]
        self.assertEqual(summary["checks"]["unresolved"], 1)
        selected = self.cmd("resume", source, "--candidate-sha256", current.manifest["candidate_sha256"],
                            "--pugc-sha256", current.manifest["pugc_sha256"], "--record-index", 1)
        self.assertEqual(selected["data"]["selection"]["id"], "b")
        patch = {"schema": 1, "append": [{"op": "update", "id": "b", "fields": {"at_cm": [300, 0, 0]}}],
                 "only": ["b"]}
        revised = self.revise("a", "b", patch)
        child = load_candidate(self.folder / "b")
        self.assertEqual(revised["data"]["revision"]["fixed"], 1)
        self.assertEqual(revised["data"]["revision"]["placements"], [
            {"id": "b", "change": "update", "game_fields": ["spawnTransform"], "metadata_fields": []},
        ])
        self.assertEqual(child.manifest["parent_sha256"], current.manifest["candidate_sha256"])
        self.assertEqual(child.file("checks.json").read_bytes(), current.file("checks.json").read_bytes())
        self.assertEqual({item.name: item.read_bytes() for item in source.iterdir()}, before)
        verified = self.cmd("verify", child.file("map.pugc"), child.file("checks.json"))
        self.assertEqual(verified["data"]["pugc_sha256"], child.manifest["pugc_sha256"])
        self.assertEqual(self.base.read_bytes(), current.file("base.json").read_bytes())
        self.cmd("resume", self.folder / "b", "--candidate-sha256", current.manifest["candidate_sha256"],
                 "--pugc-sha256", current.manifest["pugc_sha256"], "--record-index", 1, code=5)

    def test_metadata_identity_absent_checks_and_guarded_replacement(self):
        raw = self.recipe(with_check=False)
        a = self.snapshot("a", raw)
        same = self.snapshot("same", raw)
        self.assertEqual(a["data"]["candidate_sha256"], same["data"]["candidate_sha256"])
        fixed = self.revise("a", "b", {"schema": 1, "replace": [
            {"pointer": "/operations/1/fields/assembly", "expect": "Gate", "value": "Arcade"}], "only": ["b"]})
        before, after = [load_candidate(self.folder / name) for name in ("a", "b")]
        self.assertEqual(before.manifest["pugc_sha256"], after.manifest["pugc_sha256"])
        self.assertNotEqual(before.manifest["receipt_sha256"], after.manifest["receipt_sha256"])
        self.assertNotEqual(before.manifest["candidate_sha256"], after.manifest["candidate_sha256"])
        self.assertFalse((self.folder / "b" / "checks.json").exists())
        self.assertEqual(after.manifest["result"]["checks_count"], 0)
        self.assertEqual(fixed["data"]["revision"]["placements"][0]["metadata_fields"], ["assembly"])
        conflict = self.revise("a", "conflict", {"schema": 1, "replace": [
            {"pointer": "/operations/1/fields/assembly", "expect": "Wrong", "value": "Arcade"}]}, code=5)
        self.assertEqual(conflict["diagnostics"][0]["pointer"], "/replace/0/expect")
        self.assertFalse((self.folder / "conflict").exists())

    def test_input_shape_scope_and_tamper_fail_without_child(self):
        self.snapshot("original", self.recipe(with_check=False))
        patch_path = self.folder / "patch.json"
        patch_path.write_text(json.dumps({"schema": 1, "append": [
            {"op": "update", "id": "b", "fields": {"yaw_deq": 30}}]}), encoding="utf-8")
        errors = self.cmd("revise", self.folder / "original", patch_path, "--save-candidate", self.folder / "invalid",
                          code=1, mode="--json")
        diag = errors["diagnostics"][0]
        self.assertEqual((diag["path"], diag["pointer"], diag["recipe_pointer"]),
                         (str(patch_path), "/append/0/fields/yaw_deq", "/operations/2/fields/yaw_deq"))
        invalid = self.recipe(with_check=False)
        invalid["operations"][0]["fields"]["at_cm"] = True
        self.snapshot("invalid-recipe", invalid, code=1)
        scope = self.revise("original", "wider", {"schema": 1, "append": [
            {"op": "update", "id": "b", "fields": {"yaw_deg": 30}}], "only": ["a"]}, code=5)
        self.assertEqual(scope["data"]["unexpected_ids"], ["b"])
        for name in ("invalid", "invalid-recipe", "wider"):
            self.assertFalse((self.folder / name).exists())
        self.snapshot("original", self.recipe(with_check=False), code=5)
        receipt = self.folder / "original" / "map.pugc.json"
        receipt.write_bytes(receipt.read_bytes() + b" ")
        corrupted = self.cmd("resume", self.folder / "original", code=5)
        self.assertEqual(corrupted["diagnostics"][0]["code"], "candidate_changed")
        self.snapshot("manifest-integrity", self.recipe(with_check=False))
        manifest = self.folder / "manifest-integrity" / "candidate.json"
        manifest.write_bytes(manifest.read_bytes() + b" ")
        corrupted = self.cmd("resume", manifest.parent, code=5)
        self.assertEqual(corrupted["diagnostics"][0]["code"], "candidate_changed")

    def test_diagnostic_pair_on_unavailable_geometry(self):
        raw = self.recipe(with_check=False)
        raw["checks"] = [{"id": "bounds", "type": "bounds", "ids": ["a"],
                          "expected_cm": [[0, 0, 0], [1, 1, 1]]}]
        output = self.folder / "diagnostic"
        self.cmd("compose", self.base, "-", "--save-candidate", output,
                 "--meshes", self.folder / "missing.zip", data=raw, code=4)
        diagnostic = load_candidate(output)
        self.assertEqual(diagnostic.manifest["result"]["exit_code"], 4)
        self.assertEqual(diagnostic.report["data"]["checks"][0]["status"], "unavailable")
        self.assertIsNone(diagnostic.manifest["resources"]["meshes"]["sha256"])

    @unittest.skipUnless(find_spec("numpy") and find_spec("PIL"), "Install geometry extra for real mesh checks.")
    def test_gate_repair_frozen_geometry_and_dependent_scope(self):
        meshes = self.folder / "parts.zip"
        write_meshes(meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2))})
        gate = self.recipe(with_check=False)
        gate["operations"] = [add("gate-a", [50000, 51000, 1200]), add("gate-b", [50700, 51000, 1200]),
                              add("blocker", [50350, 51000, 1200])]
        gate["checks"] = [
            {"id": "opening", "type": "gap", "anchor": "gate-a", "other": "gate-b",
             "axis": "+X", "expected_cm": 600, "tolerance_cm": 0},
            {"id": "gate-center", "type": "clear_volume", "min_cm": [50300, 50900, 1201],
             "max_cm": [50400, 51100, 1399], "tolerance_cm": 0},
        ]
        a_path = self.folder / "gate-a"
        self.cmd("compose", self.base, "-", "--meshes", meshes, "--save-candidate", a_path, data=gate, code=2)
        a = load_candidate(a_path)
        self.assertEqual([row["status"] for row in a.report["data"]["checks"]], ["pass", "fail"])
        report = self.cmd("report", a.file("report.json"), "--check", "gate-center", "--field", "obstacles")
        obstacle = report["data"]["rows"][0]
        self.assertEqual(obstacle["instance_id"], "blocker")
        ref = obstacle["source_ref"]
        selected = self.cmd("resume", a_path, "--candidate-sha256", a.manifest["candidate_sha256"],
                            "--pugc-sha256", ref["pugc_sha256"], "--record-index", ref["record_index"])
        self.assertEqual(selected["data"]["selection"]["id"], "blocker")
        # A different path is accepted only for the same bytes.
        relocated = meshes.rename(self.folder / "relocated.zip")
        patch = {"schema": 1, "append": [{"op": "update", "id": "blocker",
                                          "fields": {"at_cm": [50350, 51300, 1200]}}]}
        b_path = self.folder / "gate-b"
        resource_error = self.revise("gate-a", "missing", patch, code=4)
        self.assertEqual(resource_error["diagnostics"][0]["code"], "candidate_resource_missing")
        self.cmd("revise", a_path, "-", "--meshes", relocated, "--save-candidate", b_path, data=patch)
        b = load_candidate(b_path)
        self.assertEqual(b.manifest["resources"]["meshes"]["sha256"], a.manifest["resources"]["meshes"]["sha256"])
        verified = self.cmd("verify", b.file("map.pugc"), b.file("checks.json"), "--meshes", relocated)
        self.assertEqual(verified["data"]["pugc_sha256"], b.manifest["pugc_sha256"])
        self.assertEqual([row["status"] for row in verified["data"]["checks"]], ["pass", "pass"])

        # An anchored follower moves during replay even though the source patch only mentions the anchor.
        dependent = self.recipe(with_check=False)
        dependent["operations"] = [add("anchor"), {"op": "place_relative", "id": "follower",
            "anchor_id": "anchor", "objectId": 12005, "assembly": "Gate", "axis": "+X", "gap_cm": 10}]
        c_path = self.folder / "relative"
        self.cmd("compose", self.base, "-", "--meshes", relocated, "--save-candidate", c_path, data=dependent)
        scope = {"schema": 1, "replace": [
            {"pointer": "/operations/0/fields/at_cm", "expect": [0, 0, 0], "value": [100, 0, 0]}],
                 "only": ["anchor"]}
        invalid = self.revise("relative", "untouched", scope, code=5)
        self.assertEqual(invalid["data"]["unexpected_ids"], ["follower"])
        self.assertFalse((self.folder / "untouched").exists())

        relocated.write_bytes(relocated.read_bytes() + b" ")
        modified = self.cmd("revise", a_path, "-", "--meshes", relocated,
                            "--save-candidate", self.folder / "changed", data=patch, code=5)
        self.assertEqual(modified["diagnostics"][0]["code"], "candidate_resource_changed")
        self.assertFalse((self.folder / "changed").exists())


if __name__ == "__main__":
    unittest.main()
