"""Exercise bounded candidate repairs using small native-format synthetic meshes."""
from argparse import Namespace
from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch as mock_patch

from examples.clear_volume.demo import box_triangles, write_meshes

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(find_spec("numpy") and find_spec("PIL"), "Install the geometry extra.")
class RepairsTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.cmd("init", "base.json", "--name", "Local repair")[0]["data"]["project_sha256"]
        self.meshes = self.work / "parts.zip"
        # This open wall is asymmetric, with Y extent -50..25 cm from its pivot.
        quad = [(0, -.5, 0), (0, .25, 0), (0, .25, 2), (0, -.5, 2)]
        write_meshes(self.meshes, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 2)),
                                   12088: [(quad[0], quad[1], quad[2]), (quad[0], quad[2], quad[3])]})

    def cmd(self, *args, request=None, code=0):
        p = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", "--agent", *map(str, args)],
                           input=json.dumps(request, separators=(",", ":")), capture_output=True, text=True,
                           cwd=self.work, env={**os.environ, "PYTHONPATH": str(ROOT)}, timeout=60)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout), p.stdout

    def fixture(self, *, protected=False, assembly=False, asymmetric=False):
        def place(key, x, catalog=12005):
            return {"op": "add", "id": key, "fields": {"objectId": catalog, "assembly": "Gate",
                                                       "at_cm": [x, 51000, 1200]}}
        blocker = 12088 if asymmetric else 12005
        recipe = {"schema": 1, "base_sha256": self.base,
                  "operations": [place("gate-a", 50000), place("gate-b", 50700)],
                  "checks": [
                      {"id": "opening", "type": "gap", "anchor": "gate-a", "other": "gate-b",
                       "axis": "+X", "expected_cm": 600, "tolerance_cm": 0},
                      {"id": "gate-center", "type": "clear_volume", "min_cm": [50300, 50900, 1201],
                       "max_cm": [50400, 51100, 1399], "tolerance_cm": 0},
                  ]}
        if assembly:
            recipe["assemblies"] = {"group": [{"id": "post", "fields": {"objectId": blocker, "at_cm": [0, 0, 0]}}]}
            recipe["operations"].append({"op": "place_assembly", "id": "blocker", "assembly": "group",
                                         "at_cm": [50350, 51000, 1200]})
        else:
            recipe["operations"].append(place("blocker", 50350, blocker))
        if protected:
            recipe["checks"].append({"id": "protected", "type": "clear_volume",
                                     "min_cm": [50300, 51101, 1201], "max_cm": [50400, 51350, 1399]})
        return recipe

    def snapshot(self, candidate="blocked", *, code=2, **options):
        return self.cmd("compose", "base.json", "-", "--meshes", self.meshes, "--save-candidate", candidate,
                        request=self.fixture(**options), code=code)[0]

    def suggest(self, target, *, source="blocked", blocker="blocker", code=0, **options):
        goal = {"schema": 1, "check": "gate-center", "move": [blocker], "axes": ["+Y", "-Y"],
                "max_cm": 200, "step_cm": 10, "limit": 2, **options}
        return self.cmd("revise", source, "-", "--suggest", target, request=goal, code=code)[0]

    def test_symmetric_boundary_guarded_choice_and_unchanged_parent(self):
        self.snapshot()
        before = {p.name: p.read_bytes() for p in (self.work / "blocked").iterdir()}
        existing = self.fixture()
        existing["checks"] = existing["checks"][:1]
        self.cmd("compose", "base.json", "-", "--meshes", self.meshes, "--out", "existing.pugc", request=existing)
        pair = [(self.work / name).read_bytes() for name in ("existing.pugc", "existing.pugc.json")]

        offered = self.suggest("choices")
        self.assertEqual([(x["axis"], x["delta_cm"]) for x in offered["data"]["choices"]],
                         [("+Y", [0, 150, 0]), ("-Y", [0, -150, 0])])
        self.assertEqual(offered["data"]["trials"], 30)
        self.assertEqual(offered["data"]["full_checks"], 2)
        self.assertTrue(offered["data"]["complete"])
        held = self.suggest("too-short", max_cm=149, step_cm=1, code=2)
        self.assertEqual(held["data"]["trials"], 298)
        self.assertEqual(held["data"]["full_checks"], 0)
        self.assertEqual(held["data"]["choices"], [])

        patch = "choices/plus-y.json"
        chosen, _ = self.cmd("revise", "blocked", patch, "--save-candidate", "fixed")
        self.assertEqual(chosen["data"]["revision"]["placements"],
                         [{"id": "blocker", "change": "update", "game_fields": ["spawnTransform"], "metadata_fields": []}])
        state = json.loads((self.work / "fixed/project.json").read_bytes())
        blocker = next(item for item in state["instances"] if item["id"] == "blocker")
        self.assertEqual(blocker["spawnTransform"]["translation"], {"x": 50350, "y": 51150, "z": 1200})
        checked, _ = self.cmd("verify", "fixed/map.pugc", "fixed/checks.json", "--meshes", self.meshes)
        self.assertEqual(checked["data"]["check_status"], {"pass": 2})
        self.assertEqual({p.name: p.read_bytes() for p in (self.work / "blocked").iterdir()}, before)
        self.assertEqual([(self.work / name).read_bytes() for name in ("existing.pugc", "existing.pugc.json")], pair)

        self.snapshot("other-parent", protected=True)
        stale, _ = self.cmd("revise", "other-parent", patch, "--save-candidate", "no-child", code=5)
        self.assertEqual(stale["diagnostics"][0]["code"], "repair_parent_conflict")
        altered = json.loads((self.work / patch).read_bytes())
        altered["append"][0]["fields"]["at_cm"][1] += 1
        rejected, _ = self.cmd("revise", "blocked", "-", "--save-candidate", "unoffered", request=altered, code=5)
        self.assertEqual(rejected["diagnostics"][0]["code"], "repair_choice_changed")
        self.assertFalse((self.work / "no-child").exists())
        self.assertFalse((self.work / "unoffered").exists())

    def test_inherited_protected_volume_and_original_position_rules(self):
        self.snapshot(protected=True)
        offered = self.suggest("choices")
        self.assertEqual([x["axis"] for x in offered["data"]["choices"]], ["-Y"])
        self.assertEqual(offered["data"]["full_checks"], 7)
        record = json.loads((self.work / "choices/report.json").read_bytes())["response"]["data"]
        self.assertTrue(any(row.get("verification", {}).get("exit_code") == 2 for row in record["trials_detail"]))
        direct = {"schema": 1, "append": [{"op": "update", "id": "blocker", "fields": {"at_cm": [50350, 51075, 1200]}}],
                  "only": ["blocker"]}
        self.cmd("revise", "blocked", "-", "--save-candidate", "known-75", request=direct, code=2)
        self.assertTrue((self.work / "known-75/map.pugc").is_file())
        self.assertEqual(next(item for item in json.loads((self.work / "known-75/project.json").read_bytes())["instances"]
                              if item["id"] == "blocker")["spawnTransform"]["translation"]["y"], 51075)

    def test_generated_part_open_asymmetric_mesh_and_budget(self):
        self.snapshot(assembly=True, asymmetric=True)
        offered = self.suggest("choices", blocker="blocker/post", step_cm=5)
        self.assertEqual([(x["axis"], x["delta_cm"]) for x in offered["data"]["choices"]],
                         [("-Y", [0, -125, 0]), ("+Y", [0, 150, 0])])
        self.assertEqual(offered["data"]["full_checks"], 2)
        self.cmd("revise", "blocked", "choices/minus-y.json", "--save-candidate", "fixed-assembly")
        self.assertEqual(self.suggest("invalid", blocker="blocker/post", max_cm=301, step_cm=1, code=1)
                         ["diagnostics"][0]["code"], "repair_grid_limit")
        self.assertFalse((self.work / "invalid").exists())

    def test_approved_road_blocker_cannot_be_offered(self):
        self.cmd("place", "base.json", "blocker", 12005, "--at-cm", 50350, 51000, 1200,
                 "--assembly", "Approved", "--zone", "road")
        self.cmd("approve-road", "base.json")
        self.base = sha256((self.work / "base.json").read_bytes()).hexdigest()
        recipe = self.fixture()
        recipe["operations"].pop()
        self.cmd("compose", "base.json", "-", "--meshes", self.meshes, "--save-candidate", "blocked",
                 request=recipe, code=2)
        denied = self.suggest("choices", code=1)
        self.assertEqual(denied["diagnostics"][0]["code"], "repair_protected_placement")
        self.assertFalse((self.work / "choices").exists())

    def test_full_compile_cap_is_explicit_and_never_claims_a_complete_search(self):
        from pugc_toolkit.bounded_repairs import suggest
        from pugc_toolkit.candidate import load_candidate

        self.snapshot()
        goal = self.work / "moves.json"
        goal.write_text(json.dumps({"schema": 1, "check": "gate-center", "move": ["blocker"],
                                    "axes": ["+Y", "-Y"], "max_cm": 200, "step_cm": 10, "limit": 2}))
        args = Namespace(patch=goal, suggest=self.work / "bounded", meshes=None, base_level=None, profile=None)
        with mock_patch("pugc_toolkit.bounded_repairs.MAX_FULL_TRIALS", 1):
            observed = suggest(args, load_candidate(self.work / "blocked"))["data"]
        self.assertEqual([row["axis"] for row in observed["choices"]], ["+Y"])
        self.assertFalse(observed["complete"])
        self.assertEqual((observed["full_checks"], observed["full_check_limit"]), (1, 1))

    def test_missing_frozen_resource_returns_unavailable_not_no_solution(self):
        self.snapshot()
        self.meshes.unlink()
        unavailable = self.suggest("choices", code=4)
        self.assertEqual(unavailable["diagnostics"][0]["code"], "candidate_resource_missing")
        self.assertFalse((self.work / "choices").exists())
        self.snapshot("partial", code=4)
        unavailable = self.suggest("partial-choices", source="partial", code=4)
        self.assertEqual(unavailable["diagnostics"][0]["code"], "repair_coverage_unavailable")
        self.assertFalse((self.work / "partial-choices").exists())


if __name__ == "__main__":
    unittest.main()
