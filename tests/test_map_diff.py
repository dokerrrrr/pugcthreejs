"""Saved-map and edge-case checks for the read-only change-order gate."""
from copy import deepcopy
from pathlib import Path
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from pugc_toolkit.map_diff import _orders, compare

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples/island_review/reference"


def pair():
    rec = {"objectId": 10, "spawnTransform": {"translation": {"x": 1.2, "y": 0, "z": 42},
                                              "rotation": {"w": 1}}, "opaque/field": True}
    meta = {"assembly": "Public garden", "zone": "near"}
    return ({"objects": [deepcopy(rec), deepcopy(rec)], "gameSettings": {"a": 1}},
            {"instances": [dict(meta, id="a"), dict(meta, id="b")], "notes": ["keep"]}, {})


class MapDiffTest(unittest.TestCase):
    def test_all_non_target_state_is_guarded_including_unknowns(self):
        before = pair()
        after = deepcopy(before)
        after[0]["objects"][0]["spawnTransform"]["translation"]["x"] = 1.3
        wanted = _orders([["a", "0.1", "0", "0"]])
        self.assertTrue(compare(before, after, wanted)["order_passed"])
        for path, value in (([0, "gameSettings", "a"], 1.0), ([1, "notes"], ["lost"]),
                            ([0, "objects", 0, "opaque/field"], 1),
                            ([0, "objects", 1, "opaque/field"], 1),
                            ([0, "objects", 0, "spawnTransform", "rotation", "w"], 0),
                            ([1, "instances", 0, "assembly"], "Other"),
                            ([0, "objects", 0, "spawnTransform", "translation", "y"], 0.00001)):
            with self.subTest(path=path):
                altered = deepcopy(after)
                parent = altered
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = value
                self.assertFalse(compare(before, altered, wanted, offset=5)["order_passed"])

    def test_reorder_add_remove_and_page(self):
        before = pair()
        after = deepcopy(before)
        after[1]["instances"].reverse()
        self.assertTrue(compare(before, after, {})["relative_order_changed"])
        after = deepcopy(before)
        after[1]["instances"][0]["id"] = "c"
        data = compare(before, after, {}, limit=1)
        self.assertEqual((data["next_offset"], data["changes"]), (1, [{"id":"a","kind":"removed"}]))
        self.assertFalse(data["relative_order_changed"])
        data = compare(before, after, {}, offset=1, limit=1)
        self.assertEqual(data["changes"], [{"id":"c","kind":"added"}])
        self.assertIsNone(data["next_offset"])

    def test_multiple_orders(self):
        before = pair()
        after = deepcopy(before)
        for row in after[0]["objects"]:
            row["spawnTransform"]["translation"]["z"] = 41
        self.assertFalse(compare(before, after, _orders([["a", "0", "0", "-1"]]))["order_passed"])
        desired = _orders([["a", "0", "0", "-1"], ["b", "0", "0", "-1"]])
        self.assertTrue(compare(before, after, desired, offset=10)["order_passed"])
        self.assertFalse(compare(before, before, desired)["order_passed"])

    @unittest.skipUnless(shutil.which("openssl"), "Public CLI needs OpenSSL to open author's maps")
    def test_real_map_orders_modes_receipts_and_read_only(self):
        def invoke(*args, status=0):
            cp = subprocess.run([sys.executable, "-B", "-m", "pugc_toolkit", *map(str,args)],
                                cwd=ROOT, text=True, capture_output=True, timeout=30)
            self.assertEqual(cp.returncode, status, cp.stdout+cp.stderr)
            return json.loads(cp.stdout)
        with TemporaryDirectory() as tmp:
            before, after = (Path(tmp)/n for n in ("original.pugc","edit.pugc"))
            for p, name in ((before,"before"),(after,"bench-edit")):
                for suffix in ("",".json"):
                    shutil.copyfile(REF / (name+".pugc"+suffix), str(p)+suffix)
            args = ("map-diff",before,after,"--only-translate","bench-n-2",100,0,0)
            source = Path(str(before)+".json")
            saved = source.read_bytes()
            for mode in [[],["--json"],["--agent"]]:
                result = invoke(*mode,*args)["data"]
                self.assertTrue(result["order_passed"])
                self.assertEqual(result["placements"],dict(changed=1,unchanged=9,removed=0,added=0))
            proper = result["before"]["pair_sha256"]
            self.assertTrue(invoke("--agent",*args,"--expect-before-pair-sha256",proper)["data"]["order_passed"])
            mismatch = invoke("--agent",*args,"--expect-after-pair-sha256",proper,status=5)["diagnostics"][0]
            self.assertEqual((mismatch["code"],mismatch["field"]),("pair_revision_conflict","--expect-after-pair-sha256"))
            result = invoke("--agent","--full-report",source,*args,status=5)
            self.assertEqual(result["diagnostics"][0]["code"],"report_path_conflict")
            self.assertEqual(source.read_bytes(), saved)
            self.assertFalse(invoke("--agent",*args[:-3],-100,0,0,status=2)["data"]["order_passed"])
            self.assertEqual(invoke("--agent",*args[:-3],"NaN",0,0,status=64)["diagnostics"][0]["code"],
                             "invalid_translation_order")
            original_map = before.read_bytes()
            source.unlink()
            result = invoke("--json",*args,status=1)
            self.assertEqual(result["diagnostics"][0]["code"],"receipt_required")
            self.assertEqual(before.read_bytes(), original_map)
