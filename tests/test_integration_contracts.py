"""Exercise combined authoring contracts through the public CLI."""
from copy import deepcopy
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from examples.clear_volume.demo import box_triangles, write_meshes
from pugc_toolkit.ugc_project import raw_with_receipt

ROOT = Path(__file__).resolve().parents[1]
GEOMETRY = all(find_spec(name) for name in ("numpy", "shapely", "PIL"))


class ContractIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.cli("init", "base.json", "--name", "Integration contracts")["data"]["project_sha256"]

    def cli(self, *args, data=None, code=0):
        executable = os.environ.get("PUGC_INTEGRATION_CLI")
        command = [executable] if executable else [sys.executable, "-B", "-m", "pugc_toolkit"]
        env = os.environ.copy()
        if not executable:
            env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT), env.get("PYTHONPATH"))))
        result = subprocess.run([*command, "--agent", *map(str, args)], input=json.dumps(data),
                                cwd=self.work, encoding="utf8", capture_output=True, env=env, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def recipe(self, *ops, assemblies=None, checks=None):
        result = {"schema": 1, "base_sha256": self.base, "operations": list(ops)}
        if assemblies is not None:
            result["assemblies"] = assemblies
        if checks is not None:
            result["checks"] = checks
        return result

    def test_discovery_preserves_topics_operations_checks_and_examples(self):
        ops = set(self.cli("schema", "compose")["data"]["choices"])
        self.assertEqual(ops, {"add", "array", "update", "delete", "seat", "place_relative", "place_assembly",
                               "attach", "span", "transform_set", "repeat", "scatter"})
        for name in ops:
            sample = self.cli("schema", "compose", "--op", name)["data"]["example"]
            self.assertEqual(sample["operations"][0]["op"], name)
        edit = set(self.cli("schema", "edit")["data"]["choices"])
        self.assertEqual(edit, ops - {"place_assembly", "repeat", "scatter"})
        checks = set(self.cli("schema", "verify")["data"]["choices"])
        self.assertEqual(checks, {"position", "bounds", "gap", "clear_volume", "walkable_route",
                                  "footprint_support", "rests_on", "overhead", "joint"})
        for check in checks:
            self.assertEqual(self.cli("schema", "verify", "--check", check)["data"]["example"]["checks"][0]["type"],
                             check)
        for topic in ("scene-ir", "scene-ir-patch", "palette", "explore"):
            self.assertEqual(self.cli("schema", topic)["data"]["topic"], topic)

    def test_expansion_transform_and_attached_producer_keep_identity_chain(self):
        parts = {"pair": [{"id": "foot", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}}]}
        repeat = {"op": "repeat", "id": "arc", "assembly": "pair",
                  "ring": {"center_cm": [38500, 49700, 200], "radius_cm": 400, "count": 2}}
        translate = {"op": "transform_set", "select": {"ids": ["arc-0/foot"]},
                     "expect_count": 1, "translate_cm": [0, 0, 19]}
        attach = {"op": "attach", "id": "joint", "fields": {"objectId": 12005, "assembly": "pair"},
                  "to": {"id": "arc-0/foot", "face": "+X"}, "from": {"face": "-X"}}
        span = {"op": "span", "id": "column", "fields": {"objectId": 12005, "assembly": "pair"},
                "to": [{"id": "joint", "face": "+Z"}, {"id": "arc-0/foot", "face": "-Z"}],
                "from": [{"face": "-Z"}, {"face": "+Z"}], "stretch": {"axis": "Z", "range": [.1, 8]}}
        bad = self.recipe(repeat, translate, attach, span, assemblies=parts)
        response = self.cli("compose", "base.json", "-", data=bad, code=1)
        self.assertIn(("/operations/3/yaw_deg", "missing_field"),
                      {(row["pointer"], row["code"]) for row in response["diagnostics"]})
        bad["operations"][3]["yaw_deg"] = 0
        bad["operations"].append({"op": "update", "id": "missing", "fields": {"yaw_deg": 0}})
        response = self.cli("compose", "base.json", "-", data=bad, code=1)
        self.assertEqual([(row["pointer"], row["code"]) for row in response["diagnostics"]],
                         [("/operations/4/id", "missing_id")])
        bad["operations"].pop()
        bad["operations"][2]["to"]["id"] = "column"
        response = self.cli("compose", "base.json", "-", data=bad, code=1)
        rows = response["diagnostics"]
        self.assertEqual((rows[0]["pointer"], rows[0]["code"]), ("/operations/2/to/id", "missing_id"))
        self.assertEqual((rows[1]["pointer"], rows[1]["depends_on"]), ("/operations/3/to/0/id", "/operations/2"))

    def test_repeat_profile_rejects_offset_of_an_attachment_at_source(self):
        pair = self.attached_pair()
        repeat = {"op": "repeat", "id": "arc", "assembly": "pair",
                  "ring": {"center_cm": [38500, 49700, 200], "radius_cm": 400, "count": 2},
                  "profile": {"part": "end", "field": "offset_z_cm", "keys": [[0, 15], [1, 15]]}}
        response = self.cli("compose", "base.json", "-", "--out", "rejected.pugc",
                            data=self.recipe(repeat, assemblies=pair), code=1)
        self.assertEqual(response["diagnostics"][0]["pointer"], "/operations/0/profile/part")
        self.assertFalse((self.work / "rejected.pugc").exists())
        self.assertFalse((self.work / "rejected.pugc.json").exists())

    @staticmethod
    def attached_pair():
        return {"pair": [
            {"id": "foot", "fields": {"objectId": 12005, "at_cm": [0, 0, 0]}},
            {"id": "end", "fields": {"objectId": 12005},
             "attach": {"to": {"id": "foot", "face": "+X"}, "from": {"face": "-X"}, "gap_cm": 40}},
        ]}

    @unittest.skipUnless(GEOMETRY, "Install the scatter extra.")
    def test_scatter_uses_real_attachment_offsets_before_footprint_admission(self):
        mesh = self.work / "parts.zip"
        write_meshes(mesh, {12005: box_triangles((-.5, -.5, 0), (.5, .5, 1.2))})
        scatter = {"op": "scatter", "id": "row", "assembly": "pair",
                   "polygon_cm": [[38500, 49700], [39000, 49700], [39000, 50200], [38500, 50200]],
                   "count": 1, "seed": 37, "min_distance_cm": 0, "support": "water", "max_attempts": 256}
        joint = {"id": "links", "type": "joint", "expected_gap_cm": 40, "tolerance_cm": .01,
                 "a": {"id": "row-0/foot", "face": "+X"}, "b": {"id": "row-0/end", "face": "-X"}}
        job = self.recipe(scatter, assemblies=self.attached_pair(), checks=[joint])
        self.cli("compose", "base.json", "-", "--meshes", mesh, "--out", "wide.pugc", data=job)
        game, receipt = raw_with_receipt(self.work / "wide.pugc")
        poses = {row["id"]: record["spawnTransform"]["translation"]
                 for row, record in zip(receipt["instances"], game["objects"], strict=True)}
        self.assertAlmostEqual(poses["row-0/end"]["x"] - poses["row-0/foot"]["x"], 140)
        self.assertEqual(poses["row-0/end"]["z"], poses["row-0/foot"]["z"])
        for pose in poses.values():
            self.assertTrue(38550 <= pose["x"] <= 38950 and 49750 <= pose["y"] <= 50150)
        narrow = deepcopy(job)
        narrow["operations"][0]["polygon_cm"] = [[38500, 49700], [38650, 49700],
                                                 [38650, 50200], [38500, 50200]]
        # One 100 cm box fits; the authored attached pair spans 240 cm.
        self.cli("compose", "base.json", "-", "--meshes", mesh, "--out", "narrow.pugc", data=narrow, code=2)
        self.assertFalse((self.work / "narrow.pugc").exists())
        self.assertFalse((self.work / "narrow.pugc.json").exists())
