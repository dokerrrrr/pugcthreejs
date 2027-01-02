"""Black-box tests: use the same portable files and installed console script as a map maker."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
BUNDLE=ROOT/"creator/Map-Creator.zip"

class CreatorFrontDoor(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d=Path(self.tmp.name)
        with ZipFile(BUNDLE) as archive:
            self.assertEqual(archive.namelist(),["START.ru.md","ORIGINAL-MAPS.ru.md","remake.py"])
            archive.extractall(self.d)

    def call(self,*args):
        return subprocess.run([sys.executable,str(self.d/"remake.py"),*map(str,args)],cwd=self.d,
                              env={**os.environ,"PYTHONPATH":""},capture_output=True,text=True)

    def test_kit_exact_and_help(self):
        for name in ("START.ru.md","ORIGINAL-MAPS.ru.md","remake.py"):
            self.assertEqual((self.d/name).read_bytes(),(ROOT/"creator"/name).read_bytes())
        self.assertEqual(self.call("--help").returncode,0)
        self.assertEqual(subprocess.run([sys.executable, str(ROOT/"tools/build_creator_kit.py"),"--check"]).returncode,0)

    def test_obj_requires_known_units_before_any_output(self):
        (self.d/"input.obj").write_text("v 0 0 0\n")
        p=self.call("start","input.obj","work","--origin-cm",0,0,0)
        self.assertNotEqual(p.returncode,0)
        self.assertIn("--unit-cm",p.stderr)
        self.assertFalse((self.d/"work").exists())

    @unittest.skipUnless(shutil.which("pugc") and all(importlib.util.find_spec(n) for n in ("trimesh","numpy","PIL")),
                         "installed pugc geometry dependencies not available")
    def test_actual_wheel_start_reject_stale_and_overwrite(self):
        src=self.d/"source.glb"
        shutil.copyfile(ROOT/"examples/appearance-trials/D/reference.glb",src)
        p=self.call("start",src,"work","--origin-cm",51000,51000,1060)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(json.loads(p.stdout)["stage"],"reference_ready_not_a_map")
        w=self.d/"work"; rows=json.loads((w/"parts.json").read_text())
        self.assertGreater(len(rows),0); self.assertNotIn("vertices_cm",rows[0])
        self.assertEqual(json.loads((w/"recipe.json").read_text())["operations"],[])
        self.assertFalse(list(w.glob("*.pugc")))
        self.assertNotEqual(self.call("start",src,"work","--origin-cm",0,0,0).returncode,0)
        pair=ROOT/"docs/appearance/deliveries/D/Herring-Court.pugc"
        cameras=ROOT/"examples/appearance-trials/D/cameras.json"
        mismatch=self.call("check","work",pair,"--cameras",cameras,"--size",100,100,"--out","wrong-size")
        self.assertNotEqual(mismatch.returncode,0)
        self.assertIn("Frozen cameras require --size",mismatch.stderr)
        self.assertFalse((self.d/"wrong-size").exists())
        shutil.copyfile(ROOT/"examples/appearance-trials/E/reference.glb",src)
        self.assertNotEqual(self.call("rank","work",rows[0]["id"],"--ids",13004).returncode,0)
        self.assertNotEqual(self.call("check","work","not-a-map.pugc","--out","checks").returncode,0)
        self.assertFalse((self.d/"checks").exists())
