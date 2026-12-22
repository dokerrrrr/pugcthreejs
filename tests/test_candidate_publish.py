"""Selected pair publication always checks the live base, receipt and destination revision."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CandidatePublishTest(unittest.TestCase):
    def setUp(self):
        self.w = Path(self.enterContext(TemporaryDirectory()))
        self.h = self.cli("init", "base.json", "--name", "Local fixture")["data"]["project_sha256"]

    def cli(self, *args, code=0, front="--json"):
        installed = os.getenv("PUGC_TEST_CLI")
        cmd = [installed] if installed else [sys.executable, "-B", "-m", "pugc_toolkit"]
        env = dict(os.environ)
        if installed:
            env.pop("PYTHONPATH", None)
        else:
            env["PYTHONPATH"] = str(ROOT)
        p = subprocess.run([*cmd, front, *args], cwd=self.w, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, code, (args, p.stdout, p.stderr))
        result = json.loads(p.stdout)
        self.assertEqual(result["exit_code"], code, result)
        return result

    def make(self, name, *, assembly="Gallery", expected_y=51300, extra=()):
        req = {"schema": 1, "base_sha256": self.h,
               "operations": [{"op": "add", "id": "bench", "fields": {"objectId": 12005, "assembly": assembly,
                                                                       "at_cm": [50000,51300,1200]}}],
               "checks": [{"id": "target", "type": "position", "instance": "bench",
                           "expected_cm": [50000,expected_y,1200], "tolerance_cm": 0}]}
        (self.w/"r.json").write_text(json.dumps(req))
        return self.cli("compose", "base.json", "r.json", "--save-candidate", name, *extra,
                        code=0 if expected_y == 51300 else 2)

    def pair(self, name="final"):
        return tuple((self.w/(name+ext)).read_bytes() for ext in (".pugc", ".pugc.json"))

    def publish(self, name, *args, code=0):
        return self.cli("publish", name, "--out", "final.pugc", *args, code=code)

    def test_release_requires_both_hashes_metadata_only_change_and_current_pair(self):
        self.make("A"); self.make("B", assembly="Arcade")
        a=json.loads((self.w/"A/candidate.json").read_bytes())
        b=json.loads((self.w/"B/candidate.json").read_bytes())
        self.assertEqual(a["pugc_sha256"], b["pugc_sha256"])
        self.assertNotEqual(a["receipt_sha256"], b["receipt_sha256"])
        self.assertNotEqual(a["candidate_sha256"], b["candidate_sha256"])
        self.assertEqual(self.cli("release-status","final.pugc")["data"]["state"],"absent")
        release = self.publish("A", "--expect-existing-pair-sha256", "absent")["data"]
        self.assertEqual(release["native_status"], "recompiled_and_checked")
        self.assertEqual(release["client_status"], "awaiting_pubg_pc")
        keep = self.pair()
        self.assertEqual(keep, self.pair("A/map"))
        self.assertEqual(self.publish("B", code=5)["diagnostics"][0]["code"], "release_conflict")
        self.assertEqual(self.publish("B", "--expect-existing-pair-sha256", "a"*64, code=5)
                         ["diagnostics"][0]["code"], "release_conflict")
        self.assertEqual(self.pair(), keep)
        state = self.cli("release-status","final.pugc")["data"]
        self.assertEqual(state["client_status"],"unverified")
        self.publish("B", "--expect-candidate-sha256", b["candidate_sha256"],
                     "--expect-existing-pair-sha256", state["pair_sha256"])
        self.assertEqual(self.pair(), self.pair("B/map"))
        self.cli("verify","final.pugc","B/checks.json")

    def test_rejected_stale_tampered_and_relocated(self):
        self.make("good"); self.make("rejected", expected_y=50700)
        self.publish("good"); keep = self.pair()
        self.assertEqual(self.publish("rejected", code=5)["diagnostics"][0]["code"],"candidate_rejected")
        self.assertEqual(self.publish("good","--expect-candidate-sha256","0"*64,code=5)
                         ["diagnostics"][0]["code"],"candidate_changed")
        source = self.w/"base.json"
        shutil.copyfile(source,self.w/"relocated.json")
        source.write_bytes(source.read_bytes()+b" ")
        self.assertEqual(self.publish("good",code=5)["diagnostics"][0]["code"],"revision_conflict")
        self.publish("good","--base","relocated.json")
        self.assertEqual(self.publish("good","--base","good/base.json",code=5)["diagnostics"][0]["code"],"unconfirmed_base")
        holder=self.w/"good/map.pugc.json"; holder.write_bytes(holder.read_bytes()+b" ")
        self.assertEqual(self.publish("good","--base","relocated.json",code=5)["diagnostics"][0]["code"],"candidate_changed")
        self.assertEqual(self.pair(),keep)

    def test_incomplete_mixed_and_source_candidate_protection(self):
        self.make("A")
        self.cli("publish","A","--out","A/other.pugc",code=5)
        self.assertFalse((self.w/"A/other.pugc").exists())
        self.publish("A")
        binary, receipt=self.pair()
        (self.w/"final.pugc.json").write_bytes(b'{}')
        self.assertEqual(self.publish("A",code=5)["diagnostics"][0]["code"],"mixed_pair")
        self.assertEqual(self.pair(),(binary,b'{}'))
        (self.w/"final.pugc.json").unlink()
        self.assertEqual(self.publish("A",code=5)["diagnostics"][0]["code"],"incomplete_pair")
        self.assertEqual((self.w/"final.pugc").read_bytes(),binary)
        self.assertFalse((self.w/"final.pugc.json").exists())


if __name__ == "__main__":
    unittest.main()
