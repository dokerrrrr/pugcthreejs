"""Black-box journal acceptance: native Toolkit CLI on two uncorrected variants."""
from copy import deepcopy
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SceneOverrides(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.call("init", "seed.json", "--name", "Gallery")
        self.call("place", "seed.json", "one", "12005", "--at-cm", "50000", "51000", "1200", "--assembly", "Gallery")
        self.old = self.gallery("n7.json", 7)
        self.new = self.gallery("n11.json", 11)
        self.read_scene()
        self.before = self.read("n11.json")
        self.single = {"id": "i2", "keys": ["gallery/2/right"], "delta_cm": [30, 0, 0]}

    def read(self, name):
        return json.loads((self.home / name).read_bytes())

    def write(self, name, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        (self.home / name).write_bytes(raw)
        return sha256(raw).hexdigest()

    def call(self, *args, expected=0):
        installed = os.getenv("PUGC_TEST_CLI")
        cmd = [installed] if installed else [sys.executable, "-B", "-m", "pugc_toolkit"]
        env = os.environ.copy()
        if installed:
            env.pop("PYTHONPATH", None)
        else:
            env["PYTHONPATH"] = str(ROOT)
        p = subprocess.run(cmd + ["--json", *args], cwd=self.home, env=env, capture_output=True,
                           text=True, timeout=35)
        self.assertEqual(p.returncode, expected, (args, p.stdout, p.stderr))
        doc = json.loads(p.stdout)
        self.assertEqual(doc["exit_code"], expected)
        return doc

    def gallery(self, name, count):
        project = self.read("seed.json")
        seed, = project["instances"]
        project["instances"] = []
        for i in range(count):
            for role, oid, y in (("left", 12005, 51000), ("right", 12005, 51300), ("bench", 13001, 51150)):
                row = deepcopy(seed)
                row.update(id=f"gallery/{i}/{role}", objectId=oid, role=role)
                row["spawnTransform"]["translation"].update(x=50000 + i * 200, y=y)
                project["instances"].append(row)
        return self.write(name, project)

    def read_scene(self):
        self.call("scene-ir", "read", "n11.json", "--out", "scene.json")

    def replay(self, ops, *args, target="n11.json", sha=None, expected=0):
        self.write("journal.json", {"schema": "pugc-overrides/1", "coordinate_space": "game-xyz-cm",
                                    "origin_sha256": self.old, "operations": ops})
        return self.call("scene-ir", "replay", "n7.json", target, "journal.json",
                         "--expect-target-sha256", sha or self.new, "--out", "patch.json", *args, expected=expected)

    def lower(self):
        self.call("scene-ir", "lower", "n11.json", "scene.json", "patch.json", "--out", "out.json")
        return self.read("out.json")

    def test_two_sizes_replay_cancel_and_double_application(self):
        report = self.replay([self.single])["data"]
        self.assertEqual((report["shared_keys"], report["changed_keys"]), (21, 1))
        after = self.lower()
        expected = deepcopy(self.before)
        expected["instances"][7]["spawnTransform"]["translation"]["x"] += 30
        self.assertEqual(after, expected)
        self.call("build", "out.json", "approved.pugc")
        published = {n: (self.home/n).read_bytes() for n in ("approved.pugc", "approved.pugc.json", "patch.json")}
        self.assertEqual(self.replay([self.single])["data"]["patch_sha256"], report["patch_sha256"])
        reject = self.replay([self.single], target="out.json", sha=sha256((self.home/"out.json").read_bytes()).hexdigest(), expected=5)
        self.assertEqual(reject["diagnostics"][0]["code"], "override_field_conflict")
        for n, raw in published.items():
            self.assertEqual((self.home/n).read_bytes(), raw)
        self.replay([self.single], "--skip", "i2")
        self.assertEqual(self.lower(), self.before)
        self.assertEqual((self.home/"out.json").read_bytes(), (self.home/"n11.json").read_bytes())
        self.assertEqual(sha256((self.home/"n7.json").read_bytes()).hexdigest(), self.old)

    def test_tilt_then_fixed_group_translation(self):
        keys = [f"gallery/{i}/bench" for i in range(7)]
        ops = [{"id": "turn", "keys": [keys[1]], "yaw_delta_deg": 17},
               {"id": "shift", "keys": keys, "delta_cm": [70, 0, 0]}]
        self.assertEqual(self.replay(ops)["data"]["changed_keys"], 7)
        after = self.lower()
        expected = deepcopy(self.before)
        for row in expected["instances"]:
            if row["id"] in keys:
                row["spawnTransform"]["translation"]["x"] += 70
            if row["id"] == keys[1]:
                r = math.radians(17) / 2
                row["spawnTransform"]["rotation"].update(z=math.sin(r), w=math.cos(r))
        self.assertEqual(after, expected)
        self.assertEqual(len(after["instances"]), 33)

    def test_order_orphan_source_and_revision_do_not_overwrite(self):
        self.replay([self.single])
        keep = (self.home/"patch.json").read_bytes()
        second = {**self.single, "id": "again"}
        for ops, sha, reason in (([self.single, second], self.new, "overlapping_override"),
                                 ([{**self.single, "keys": ["renamed/2"]}], self.new, "orphan_key"),
                                 ([self.single], "a" * 64, "revision_conflict")):
            with self.subTest(reason=reason):
                self.assertEqual(self.replay(ops, sha=sha, expected=5)["diagnostics"][0]["code"], reason)
                self.assertEqual((self.home/"patch.json").read_bytes(), keep)
        second["after"] = ["i2"]
        self.replay([self.single, second])
        self.assertEqual(self.lower()["instances"][7]["spawnTransform"]["translation"]["x"],
                         self.before["instances"][7]["spawnTransform"]["translation"]["x"] + 60)
        modified = deepcopy(self.before)
        modified["instances"][7]["id"] = modified["instances"][0]["id"]
        digest = self.write("ambiguous.json", modified)
        self.assertEqual(self.replay([self.single], target="ambiguous.json", sha=digest, expected=1)
                         ["diagnostics"][0]["code"], "invalid_project")


if __name__ == "__main__":
    unittest.main()
