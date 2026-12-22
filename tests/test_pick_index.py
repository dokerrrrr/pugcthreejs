"""Test failure handling for a PNG and its independently replaceable index."""
import json
import os
from pathlib import Path
import subprocess
import sys
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from pugc_toolkit import cli_protocol as cli
from pugc_toolkit.pick_index import PNG_SIGNATURE, pick, publish_frame
from pugc_toolkit.ugc_storage import atomic_write


def png(color, size=(1, 1)):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", *size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes((0, *(color * size[0]))) * size[1])) + chunk(b"IEND", b""))


class PickPublicationTest(unittest.TestCase):
    def test_interruption_leaves_pair_with_explicit_hash_mismatch(self):
        work = Path(self.enterContext(TemporaryDirectory()))
        frame, index = work / "frame.png", work / "frame.pick"
        manifest = {"pugc_sha256": "0" * 64, "project_sha256": None,
                    "instances": [{"id": "post", "objectId": 12005}]}
        opts = {"resolution": (1, 1), "manifest": manifest}
        color_frame = png((0, 0, 0))
        publish_frame(frame, index, png=color_frame, pixels=zlib.compress(bytes((0, 0, 0))), **opts)
        self.assertEqual(pick(index, frame, 0, 0)["data"]["kind"], "background")
        original_index = index.read_bytes()

        def interrupt(path, data):
            if path == index:
                raise OSError("interrupted after PNG replacement")
            atomic_write(path, data)

        # Identical pixels can show different instances after an edit.
        new_ids = zlib.compress(bytes((3, 0, 0)))
        with patch("pugc_toolkit.pick_index.atomic_write", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "after PNG"):
                publish_frame(frame, index, png=color_frame, pixels=new_ids, **opts)
        self.assertEqual(index.read_bytes(), original_index)
        with self.assertRaises(cli.CliError) as caught:
            pick(index, frame, 0, 0)
        self.assertEqual(caught.exception.diagnostic["code"], "pick_frame_mismatch")
        self.assertNotEqual(caught.exception.diagnostic["expected_sha256"],
                            caught.exception.diagnostic["current_sha256"])
        publish_frame(frame, index, png=color_frame, pixels=new_ids, **opts)
        self.assertEqual(pick(index, frame, 0, 0)["data"]["source_ref"]["record_index"], 0)



class PickObservationTest(unittest.TestCase):
    DIGEST = "1" * 64
    CAMERA = "2" * 64

    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.frame, self.index = self.work / "frame.png", self.work / "frame.pick"
        self.res = (5, 3)
        self.scene = {"pugc_sha256": self.DIGEST, "project_sha256": None,
                      "instances": [{"id": key, "objectId": 12005} for key in ("b", "a", "c", "hidden")]}
        self.codes = [0, 1, 2, 3, 4, 0, 3, 3, 4, 4, 5, 5, 0, 0, 0]
        self.capture(self.frame, self.index)

    def capture(self, frame, index, *, codes=True, scene=None, material="complete"):
        observation = {"camera_sha256": self.CAMERA, "render_profile_sha256": "3" * 64,
                       "render_fingerprint": "4" * 64, "material_coverage": material,
                       "alpha_cutouts": "verified" if material == "complete" else "unverified"}
        if codes is True:
            codes = self.codes
        publish_frame(frame, index, png=png((40, 50, 60), self.res), resolution=self.res,
                      pixels=None if codes is None else zlib.compress(b"".join(
                          code.to_bytes(3, "little") for code in codes)),
                      manifest=scene or self.scene, observation=observation)

    def cli(self, *args, code=0, agent=False, index=None, frame=None):
        entry = os.getenv("PUGC_PICK_TEST_ENTRY")
        launch = [entry] if entry else [sys.executable, "-S", "-B", "-m", "pugc_toolkit"]
        env = {key: val for key, val in os.environ.items() if key != "PYTHONPATH"}
        if not entry:
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        proc = subprocess.run([*launch, "--agent" if agent else "--json", "pick", str(index or self.index),
                               "--frame", str(frame or self.frame), *map(str, args)], env=env, cwd=self.work,
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        data = json.loads(proc.stdout)
        self.assertEqual(data["exit_code"], code)
        return data

    def test_area_accounting_hit_samples_fraction_and_source_ref(self):
        result = self.cli("--rect", 0, 0, 5, 3, "--limit", 2)["data"]
        self.assertEqual([row["instance_id"] for row in result["rows"]], ["a", "b"])
        self.assertEqual((result["total"], result["next_offset"]), (3, 2))
        self.assertEqual(result["placements_px"] + sum(result["surfaces_px"].values()), 15)
        self.assertEqual(result["surfaces_px"], {"background": 5, "terrain": 1, "water": 1})
        for row in [*result["rows"], *self.cli("--rect", 0, 0, 5, 3, "--offset", 2)["data"]["rows"]]:
            pixel = self.cli("--pixel", *row["sample_px"])["data"]
            self.assertEqual(pixel["instance_id"], row["instance_id"])
            self.assertEqual(pixel["source_ref"], row["source_ref"])
        row, = self.cli("--visible", "a", "--within", ".6", "0", "1", ".34")["data"]["rows"]
        self.assertEqual((row["within_px"], row["fraction_of_visible_within"]), (1, .333333))
        self.cli("--rect", 0, 0, 6, 3, code=1)
        denied = self.cli("--rect", 0, 0, 5, 3, "--limit", 1, "--source-ref-out", self.index, code=5)
        self.assertNotIn("source_ref", denied["artifacts"])
        ok = self.cli("--rect", 0, 0, 5, 3, "--limit", 1, "--source-ref-out", "source.json", agent=True)
        self.assertEqual(ok["data"]["rows"][0]["record_index"], 1)
        self.assertEqual(json.loads((self.work / "source.json").read_text())["record_index"], 1)

    def test_zero_unknown_alpha_partial_current_map_and_camera(self):
        zero = self.cli("--visible", "hidden", "--min-visible-px", 1, code=2)["data"]
        row, = zero["rows"]
        self.assertEqual((row["status"], row["visible_px"], zero["condition"]["status"]), ("not_visible", 0, "fail"))
        self.assertNotIn("center_px", row)
        unknown = self.cli("--visible", "other", code=1)["data"]["rows"][0]
        self.assertEqual(unknown, {"instance_id": "other", "status": "unknown_id"})
        self.cli("--visible", "a", "--min-visible-px", 3, "--require-alpha")
        self.cli("--visible", "a", "--expect-camera-sha256", "5" * 64, code=2)
        self.cli("--rect", 0, 0, 5, 3, "--expect-pugc-sha256", "6" * 64, code=2)
        self.capture(self.frame, self.index, material="partial")
        available = self.cli("--visible", "a")["data"]
        self.assertEqual((available["material_coverage"], available["rows"][0]["visible_px"]), ("partial", 3))
        self.assertEqual(self.cli("--visible", "a", "--require-alpha", code=4)["data"]["status"], "unavailable")
        self.capture(self.frame, self.index, codes=None)
        unknown = self.cli("--visible", "a", code=4)["data"]
        self.assertEqual((unknown["kind"], unknown["status"], unknown["coverage"]), ("unknown", "unavailable", "partial"))
        self.assertNotIn("rows", unknown)

    def test_bad_plane_invalid_even_for_a_background_pixel_and_wrong_pairs(self):
        png2, idx2 = self.work / "other.png", self.work / "other.pick"
        self.capture(png2, idx2, scene={**self.scene, "instances": [
            {**row, "id": f"second-{row['id']}"} for row in self.scene["instances"]]})
        self.assertNotEqual(self.frame.read_bytes(), png2.read_bytes())
        self.assertEqual(self.cli("--rect", 0, 0, 5, 3, frame=png2, code=2)["diagnostics"][0]["code"],
                         "pick_frame_mismatch")
        truncated = self.work / "truncated.pick"
        truncated.write_bytes(self.index.read_bytes()[:-1])
        self.assertEqual(self.cli("--rect", 0, 0, 5, 3, index=truncated, code=1)["diagnostics"][0]["code"],
                         "invalid_pick_index")
        self.capture(self.frame, self.index, codes=[*self.codes[:-1], 255])
        self.assertEqual(self.cli("--pixel", 0, 0, code=1)["diagnostics"][0]["code"], "invalid_pick_index")
