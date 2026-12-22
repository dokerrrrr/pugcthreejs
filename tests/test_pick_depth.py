"""Depth format and math checks with no geometry renderer."""
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

from pugc_toolkit.pick_depth import reconstruct
from pugc_toolkit.pick_index import DEPTH_INDEX_SCHEMA, pick, publish_frame, read_pair
from test_pick_index import png


class DepthPlaneTest(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(TemporaryDirectory()))
        self.frame, self.index = work / "frame.png", work / "frame.pick"
        self.scene = {"pugc_sha256": "1" * 64, "project_sha256": None}

    def cli(self, *args, code=0):
        proc = subprocess.run([sys.executable, "-S", "-B", "-m", "pugc_toolkit", "--json",
                               "pick", str(self.index), "--frame", str(self.frame), *map(str, args)],
                              cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout)

    def capture_registered(self, values):
        camera = {"type": "orthographic", "clip_m": [1, 101],
                  "projection": [1,0,0,0, 0,1,0,0, 0,0,-.02,0, 0,0,-1.02,1],
                  "inverse_projection": [1,0,0,0, 0,1,0,0, 0,0,-50,0, 0,0,-51,1],
                  "camera_world": [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]}
        scene = {**self.scene, "instances": [
            {"id": "surface", "objectId": 12005, "matrix": [[2,0,0,1], [0,3,0,0], [0,0,4,-50], [0,0,0,1]]}
        ]}
        publish_frame(self.frame, self.index, png=png((0, 0, 0), (1, 1)), resolution=(1, 1),
                      pixels=zlib.compress(b"\x03\x00\x00"), manifest=scene, depth={
                          "plane": zlib.compress(struct.pack("<f", values)), "camera": camera})
        return read_pair(self.index, self.frame, want_depth=True)

    def test_registered_point_and_local_axes(self):
        header, planes = self.capture_registered(.5)
        self.assertEqual(header["schema"], DEPTH_INDEX_SCHEMA)
        self.assertEqual(header["depth"]["sampling"], "top-left-pixel-center")
        self.assertEqual(pick(self.index, self.frame, 0, 0)["data"]["instance_id"], "surface")
        point = reconstruct(header, planes, (0, 0))
        self.assertEqual(point["point_cm"], [0, -5100, 0])
        self.assertEqual(point["local_point_cm"], [-50, -25, 0])
        self.assertEqual(point["normal_status"], "not_measured")

    def test_registered_out_of_range_or_nonfinite_depth_fails_only_point(self):
        for invalid in (float("nan"), -0.1, 1.1):
            with self.subTest(invalid=invalid):
                self.capture_registered(invalid)
                self.cli("--pixel", 0, 0)
                response = self.cli("--pixel", 0, 0, "--point", code=1)
                self.assertEqual(response["diagnostics"][0]["code"], "invalid_pick_index")
