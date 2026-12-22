"""Public CLI regression for independent, portable and protected variants."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]


class ExploreTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.work = Path(temp)
        self.base = self.work / "base.json"
        self.common = self.work / "common"
        self.options = self.work / "options"
        base = self.cli("init", self.base, "--name", "Fixture")["data"]["project_sha256"]
        operation = lambda key, n: {"op": "add", "id": key, "fields": {
            "objectId": 12005, "assembly": "Fixture", "at_cm": [n, 0, 0]}}
        req = {"schema": 1, "base_sha256": base, "operations": [operation("bench", 0), operation("pier", 40)],
               "checks": [{"id": "needed", "type": "position", "instance": "bench", "expected_cm": [20, 0, 0]}]}
        self.cli("compose", self.base, "-", "--save-candidate", self.common, req=req, code=2)
        entries = []
        for key, position, motif in (("A", 20, 60), ("B", 20, 80), ("C", 0, 120)):
            f = self.work / (key + ".json")
            f.write_text(json.dumps({"schema": 1, "append": [self.move("bench", position), operation("motif", motif)]}))
            entries.append({"id": key, "patch": f.name, "intent": f"Different motif {motif}"})
        entries.append({"id": "D", "patch": "missing.json", "intent": "A broken patch, not a broken map"})
        self.variants = self.work / "variants.json"
        self.variants.write_text(json.dumps({"schema": 1, "variants": entries, "protect": ["pier"],
                                            "cameras": [{"id": "entry", "pose": {
                                                "eye_cm": [0, 0, 10], "target_cm": [1, 0, 0], "fov_deg": 42}}]}))

    @staticmethod
    def move(key, x):
        return {"op": "update", "id": key, "fields": {"at_cm": [x, 0, 0]}}

    def cli(self, *args, req=None, code=0, cwd=None, mode="--json"):
        result = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", mode, *map(str, args)],
                                cwd=cwd or self.work, text=True, input=json.dumps(req), capture_output=True,
                                env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=50)
        self.assertEqual(result.returncode, code, (args, result.stdout, result.stderr))
        response = json.loads(result.stdout)
        self.assertEqual(response["exit_code"], code)
        return response

    def test_diagnostic_parent_siblings_and_portable_selection(self):
        old = (self.common / "candidate.json").read_bytes()
        result = self.cli("explore", self.common, self.variants, "--dir", self.options, mode="--agent")["data"]
        states = [v["state"] for v in result["variants"]]
        self.assertEqual(states, ["accepted", "accepted", "rejected", "invalid"])
        self.assertIsNone(result["winner"])
        self.assertEqual((self.common / "candidate.json").read_bytes(), old)
        table = json.loads((self.options / "comparison.json").read_bytes())
        self.assertEqual(table["client_status"], "unverified")
        self.assertEqual([v["visual_status"] for v in table["variants"]], ["not_checked"] * 4)
        accepted = [json.loads((self.options / v / "candidate.json").read_bytes()) for v in "AB"]
        self.assertEqual({v["parent_sha256"] for v in accepted}, {result["parent_sha256"]})
        self.assertNotEqual(*[v["pugc_sha256"] for v in accepted])
        self.cli("publish", self.options / "C", "--out", self.work / "no.pugc", code=5)
        self.assertFalse((self.options / "no.pugc").exists())

        other = self.work / "move-test"
        other.mkdir()
        chosen = other / "chosen"
        shutil.copytree(self.options / "B", chosen)
        shutil.copyfile(self.base, other / "independent.json")
        # A separate process cannot use an old candidate path, patch or base locator.
        shutil.rmtree(self.options)
        shutil.rmtree(self.common)
        self.base.unlink()
        for key in "ABC":
            (self.work / (key + ".json")).unlink()
        resume = self.cli("resume", chosen, cwd=other, mode="--agent")["data"]
        self.assertEqual((resume["variant"], resume["protected_count"], resume["camera_count"]), ("B", 1, 1))
        self.assertEqual(resume["candidate_sha256"], accepted[1]["candidate_sha256"])
        forbidden = {"schema": 1, "append": [self.move("pier", 41)]}
        guard = self.cli("revise", chosen, "-", "--save-candidate", other / "guarded", req=forbidden, code=5, cwd=other)
        self.assertEqual(guard["diagnostics"][0]["code"], "revision_protected_changed")
        scope = {"schema": 1, "append": [self.move("motif", 83)], "only": ["bench"]}
        scoped = self.cli("revise", chosen, "-", "--save-candidate", other / "guarded", req=scope, code=5, cwd=other)
        self.assertEqual(scoped["diagnostics"][0]["code"], "revision_scope_exceeded")
        self.assertFalse((other / "guarded").exists())
        final = other / "final.pugc"
        release = self.cli("publish", chosen, "--base", other / "independent.json", "--out", final, cwd=other)
        self.assertEqual(release["data"]["pugc_sha256"], accepted[1]["pugc_sha256"])
        self.assertEqual(release["data"]["client_status"], "awaiting_pubg_pc")
        context = chosen / "context.json"
        context.write_bytes(context.read_bytes() + b" ")
        changed = self.cli("resume", chosen, cwd=other, code=5)
        self.assertEqual(changed["diagnostics"][0]["code"], "candidate_changed")

    def test_auto_camera_uses_true_transformed_bounds_and_seals_one_pose(self):
        from examples.clear_volume.demo import box_triangles, write_meshes

        meshes = self.work / "camera.zip"
        write_meshes(meshes, {12005: box_triangles((2, -1, -.5), (3, 0, 1.5))})
        data = json.loads(self.variants.read_bytes())
        data.pop("cameras")
        data["auto_camera"] = True
        self.variants.write_text(json.dumps(data))
        displaced = self.work / "B.json"
        patch = json.loads(displaced.read_bytes())
        patch["append"][1]["fields"].update(at_cm=[5000,0,0], yaw_deg=90, scale=[2,.5,1.2])
        displaced.write_text(json.dumps(patch))
        unknown = self.work / "C.json"
        patch = json.loads(unknown.read_bytes())
        patch["append"].append({"op":"add", "id":"unknown", "fields":{
            "objectId":13001,"assembly":"Fixture","at_cm":[1000000,0,0]}})
        unknown.write_text(json.dumps(patch))
        result = self.cli("explore",self.common,self.variants,"--dir",self.options,"--camera-meshes",meshes)["data"]
        self.assertEqual(result["framing_coverage"], "partial")
        table = json.loads((self.options / "comparison.json").read_bytes())
        self.assertEqual(table["framing"]["coverage"], "partial")
        self.assertEqual(len(table["cameras"]), 1)
        expected = [[200,-100,-60],[5050,600,180]]
        for actual, wanted in zip(sum(table["framing"]["bounds_cm"], []), sum(expected, [])):
            self.assertAlmostEqual(actual, wanted)
        for pair in zip(table["cameras"][0]["pose"]["target_cm"], [2625,250,60]):
            self.assertAlmostEqual(*pair)
        self.assertEqual(table["framing"]["variants"]["C"]["missing"], [{"id":"unknown", "objectId":13001}])
        self.assertEqual(table["framing"]["variants"]["B"]["coverage"], "complete")
        for key in "ABC":
            candidate = self.options / key
            context = json.loads((candidate / "context.json").read_bytes())
            self.assertEqual(context["cameras"], table["cameras"])
            self.assertEqual(context["framing"]["coverage"], "partial")
            self.assertEqual(self.cli("resume", candidate)["data"]["camera_count"], 1)
        self.assertEqual([r["visual_status"] for r in table["variants"]], ["not_checked"]*4)

    def test_auto_camera_does_not_claim_coverage_without_meshes(self):
        data = json.loads(self.variants.read_bytes())
        data.pop("cameras")
        data["auto_camera"] = True
        self.variants.write_text(json.dumps(data))
        response = self.cli("explore",self.common,self.variants,"--dir",self.options,
                            "--render","--chromium",self.work/"no-browser")
        self.assertEqual(response["data"]["framing_coverage"], "unavailable")
        self.assertNotIn("overview", response["artifacts"])
        table = json.loads((self.options / "comparison.json").read_bytes())
        self.assertEqual(table["cameras"], [])
        self.assertIsNone(table["framing"]["bounds_cm"])
        self.assertEqual([r["visual_status"] for r in table["variants"]], ["unavailable"]*4)
        self.assertEqual([r["state"] for r in table["variants"]], ["accepted","accepted","rejected","invalid"])
        self.assertTrue((self.options/"A"/"candidate.json").is_file())

    def test_reject_changed_parent_and_overwrite(self):
        self.cli("explore", self.common, self.variants, "--dir", self.options,
                 "--expect-candidate-sha256", "0" * 64, code=5)
        self.assertFalse(self.options.exists())
        self.options.mkdir()
        marker = self.options / "keep"
        marker.write_text("owned")
        self.cli("explore", self.common, self.variants, "--dir", self.options, code=1)
        self.assertEqual(marker.read_text(), "owned")
