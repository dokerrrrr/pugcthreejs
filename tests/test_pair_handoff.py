"""Exercise an exact saved-map handoff with two real native companion revisions."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples/island_review/reference"


class PairHandoffTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        for label in ("before.pugc", "before.pugc.json", "bench-edit.pugc", "bench-edit.pugc.json"):
            shutil.copyfile(REF / label, self.work / label)
        self.before = self.cli("release-status", "before.pugc")["data"]
        self.before_pair = self.before["pair_sha256"]
        self.originals = self.snapshot("before.pugc", "before.pugc.json", "bench-edit.pugc", "bench-edit.pugc.json")
        self.cli("import", "before.pugc", "author.json")
        revision = self.cli("inspect", "author.json", "--id", "bench-n-2")["data"]
        position = revision["placements"][0]["spawnTransform"]["translation"]
        self.write("position.json", {"schema": 1, "checks": [
            {"type": "position", "id": "bench", "instance": "bench-n-2",
             "expected_cm": [position[axis] for axis in "xyz"]}]})
        self.write("role-edit.json", {"schema": 1, "base_sha256": revision["project_sha256"],
                   "operations": [{"op": "update", "id": "bench-n-2", "fields": {"role": "seat"}}]})
        self.cli("edit", "author.json", "role-edit.json", "--dry-run")
        self.cli("edit", "author.json", "role-edit.json")
        self.cli("build", "author.json", "retagged.pugc")
        self.retagged = self.cli("release-status", "retagged.pugc")["data"]
        self.assertEqual(self.before["pugc_sha256"], self.retagged["pugc_sha256"])
        self.assertNotEqual(self.before_pair, self.retagged["pair_sha256"])

    def write(self, name, value):
        (self.work / name).write_text(json.dumps(value), encoding="utf8")

    def snapshot(self, *names):
        return {name: hashlib.sha256((self.work / name).read_bytes()).hexdigest() for name in names}

    def cli(self, *args, code=0, mode="--json"):
        executable = os.getenv("PUGC_TEST_CLI")
        argv = [executable] if executable else [sys.executable, "-B", "-m", "pugc_toolkit"]
        run = subprocess.run([*argv, mode, *map(str, args)], cwd=self.work,
                             env={**os.environ, "PYTHONPATH": "" if executable else str(ROOT)},
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, code, (args, run.stdout, run.stderr))
        result = json.loads(run.stdout)
        self.assertEqual(result["exit_code"], code)
        return result

    def assert_identity(self, result, expected):
        for key in ("pugc_sha256", "receipt_sha256", "pair_sha256"):
            self.assertEqual(result["data"][key], expected[key], key)

    def test_handoff_exact_pair_guard_and_reports(self):
        # Same geometry, ordinary editable metadata change, different intended handoff.
        for map_name, identity, role in (("before.pugc", self.before, "bench"),
                                          ("retagged.pugc", self.retagged, "seat")):
            pin = identity["pair_sha256"]
            self.assert_identity(self.cli("import", map_name, "recipient.json", "--expect-pair-sha256", pin), identity)
            row = self.cli("inspect", "recipient.json", "--id", "bench-n-2")["data"]["placements"][0]
            self.assertEqual(row["role"], role)
            self.assert_identity(self.cli("validate", map_name, "--expect-pair-sha256", pin, mode="--agent"), identity)
            self.assert_identity(self.cli("verify", map_name, "position.json", "--expect-pair-sha256", pin,
                                          mode="--agent"), identity)
            checked = self.cli("verify", map_name, "position.json")
            self.assertEqual(checked["data"]["checks"][0]["status"], "pass")
            self.assert_identity(checked, identity)
        old_project = self.snapshot("recipient.json")
        for command in (("import", "retagged.pugc", "recipient.json"),
                        ("verify", "retagged.pugc", "position.json"),
                        ("validate", "retagged.pugc"),
                        ("import", "bench-edit.pugc", "must-not-exist.json")):
            rejected = self.cli(*command, "--expect-pair-sha256", self.before_pair, code=5)
            detail = rejected["diagnostics"][0]
            self.assertEqual(detail["code"], "pair_revision_conflict")
            self.assertEqual(detail["expected_sha256"], self.before_pair)
            self.assertNotEqual(detail["current_sha256"], self.before_pair)
        self.assertEqual(self.snapshot("recipient.json"), old_project)
        self.assertFalse((self.work / "must-not-exist.json").exists())
        self.assertEqual(self.snapshot(*self.originals), self.originals)

    def test_explicit_relocated_receipt_strict_bytes_and_missing_receipt(self):
        shutil.copyfile(self.work / "before.pugc", self.work / "foreign.pugc")
        missing = self.cli("import", "foreign.pugc", "recipient.json",
                           "--expect-pair-sha256", self.before_pair, code=4)
        self.assertEqual(missing["diagnostics"][0]["code"], "receipt_required")
        self.assertFalse((self.work / "recipient.json").exists())
        for command in (("verify", "foreign.pugc", "position.json"), ("validate", "foreign.pugc")):
            rejected = self.cli(*command, "--expect-pair-sha256", self.before_pair, code=4)
            self.assertEqual(rejected["diagnostics"][0]["code"], "receipt_required")
        no_receipt = self.cli("import", "foreign.pugc", "foreign.json")
        self.assertFalse(no_receipt["data"]["used_receipt"])
        self.assertIsNone(no_receipt["data"]["pair_sha256"])
        self.assertIsNone(no_receipt["data"]["receipt_sha256"])
        self.assertEqual(no_receipt["data"]["pugc_sha256"], self.before["pugc_sha256"])
        self.assert_identity(self.cli("import", "foreign.pugc", "recipient.json",
                                      "--receipt", "before.pugc.json", "--expect-pair-sha256", self.before_pair),
                             self.before)
        self.assert_identity(self.cli("verify", "foreign.pugc", "position.json",
                                      "--receipt", "before.pugc.json", "--expect-pair-sha256", self.before_pair),
                             self.before)
        shutil.copyfile(self.work / "before.pugc.json", self.work / "reformatted.json")
        self.write("reformatted.json", json.loads((self.work / "reformatted.json").read_bytes()))
        refused = self.cli("validate", "foreign.pugc", "--receipt", "reformatted.json",
                           "--expect-pair-sha256", self.before_pair, code=5)
        self.assertEqual(refused["diagnostics"][0]["code"], "pair_revision_conflict")
        for command in (("import", "before.pugc", "never.json", "--ignore-receipt", "--expect-pair-sha256", self.before_pair),
                        ("import", "before.pugc", "never.json", "--expect-pair-sha256", "short"),
                        ("validate", "--project", "author.json", "--expect-pair-sha256", self.before_pair)):
            invalid = self.cli(*command, code=64)
            self.assertEqual(invalid["diagnostics"][0]["code"], "invalid_arguments")
        self.assertFalse((self.work / "never.json").exists())
        self.assertEqual(self.snapshot(*self.originals), self.originals)


if __name__ == "__main__":
    unittest.main()
